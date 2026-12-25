"""Prompt registry admin API: immutable versions, one production alias, atomic promotion.

Rules (D-024, D-044):

- A version row is never updated. Editing a prompt means adding a version.
- Promotion and rollback are one transaction: the alias row is locked, the production
  pointer moves, `previous_version_id` keeps the old pointer, and
  `prompts.cache_namespace_version` is bumped. The bump is what stops the cache from
  serving answers produced under the old prompt.
- Every mutation writes an audit row in the same transaction.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import ConflictError, InvalidRequestError, NotFoundError
from nexus_common.prompt_template import extract_variables, validate_template
from nexus_contracts.admin import (
    PromptCreate,
    PromptDetail,
    PromptList,
    PromptPromote,
    PromptSummary,
    PromptVersionCreate,
    PromptVersionOut,
)
from nexus_control_plane.audit import record_audit
from nexus_control_plane.auth import AdminPrincipal
from nexus_control_plane.deps import (
    client_ip,
    get_session_factory,
    require_role,
)
from nexus_database.models import Prompt, PromptAlias, PromptVersion

router = APIRouter(prefix="/api/admin/prompts", tags=["admin-prompts"])


def _version_out(version: PromptVersion) -> PromptVersionOut:
    return PromptVersionOut(
        id=version.id,
        version=version.version,
        template=version.template,
        system_template=version.system_template,
        variables=dict(version.variables or {}),
        changelog=version.changelog,
        created_at=version.created_at,
    )


def _summary(
    prompt: Prompt, alias: PromptAlias | None, numbers: dict[uuid.UUID, int]
) -> PromptSummary:
    production = (
        numbers.get(alias.production_version_id)
        if alias is not None and alias.production_version_id is not None
        else None
    )
    previous = (
        numbers.get(alias.previous_version_id)
        if alias is not None and alias.previous_version_id is not None
        else None
    )
    return PromptSummary(
        id=prompt.id,
        name=prompt.name,
        description=prompt.description,
        cache_namespace_version=prompt.cache_namespace_version,
        production_version=production,
        previous_version=previous,
    )


async def _load_detail(session: AsyncSession, prompt: Prompt) -> PromptDetail:
    versions = (
        await session.scalars(
            select(PromptVersion)
            .where(PromptVersion.prompt_id == prompt.id)
            .order_by(PromptVersion.version.desc())
        )
    ).all()
    alias = await session.get(PromptAlias, prompt.id)
    numbers = {version.id: version.version for version in versions}
    return PromptDetail(
        prompt=_summary(prompt, alias, numbers),
        versions=[_version_out(version) for version in versions],
    )


async def _locked_prompt(session: AsyncSession, name: str) -> Prompt:
    prompt = await session.scalar(select(Prompt).where(Prompt.name == name).with_for_update())
    if prompt is None:
        raise NotFoundError(f"Prompt not found: {name}", code="prompt_not_found")
    return prompt


async def _move_alias(
    session: AsyncSession,
    *,
    prompt: Prompt,
    target: PromptVersion,
    actor: AdminPrincipal,
) -> None:
    alias = await session.get(PromptAlias, prompt.id)
    if alias is None:
        alias = PromptAlias(prompt_id=prompt.id, production_version_id=None)
        session.add(alias)
    alias.previous_version_id = alias.production_version_id
    alias.production_version_id = target.id
    alias.updated_by = actor.id
    prompt.cache_namespace_version = prompt.cache_namespace_version + 1
    await session.flush()


@router.get("", response_model=PromptList)
async def list_prompts(
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> PromptList:
    async with session_factory() as session:
        prompts = (await session.scalars(select(Prompt).order_by(Prompt.name))).all()
        aliases = {
            alias.prompt_id: alias for alias in (await session.scalars(select(PromptAlias))).all()
        }
        rows = (
            await session.execute(
                select(PromptVersion.id, PromptVersion.version, PromptVersion.prompt_id)
            )
        ).all()
        numbers = {row[0]: row[1] for row in rows}
        return PromptList(
            prompts=[_summary(prompt, aliases.get(prompt.id), numbers) for prompt in prompts]
        )


@router.post("", response_model=PromptDetail, status_code=201)
async def create_prompt(
    payload: PromptCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> PromptDetail:
    async with session_factory() as session:
        async with session.begin():
            existing = await session.scalar(select(Prompt).where(Prompt.name == payload.name))
            if existing is not None:
                raise ConflictError(f"Prompt already exists: {payload.name}", code="prompt_exists")
            prompt = Prompt(name=payload.name, description=payload.description)
            session.add(prompt)
            await session.flush()
            await record_audit(
                session,
                actor_id=principal.id,
                action="prompt.create",
                target_type="prompt",
                target_id=prompt.id,
                meta={"name": prompt.name},
                ip=client_ip(request),
            )
            detail = await _load_detail(session, prompt)
    return detail


@router.get("/{name}", response_model=PromptDetail)
async def get_prompt(
    name: str,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> PromptDetail:
    async with session_factory() as session:
        prompt = await session.scalar(select(Prompt).where(Prompt.name == name))
        if prompt is None:
            raise NotFoundError(f"Prompt not found: {name}", code="prompt_not_found")
        return await _load_detail(session, prompt)


@router.post("/{name}/versions", response_model=PromptDetail, status_code=201)
async def add_version(
    name: str,
    payload: PromptVersionCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> PromptDetail:
    validate_template(payload.template, payload.system_template)
    needed = extract_variables(payload.template, payload.system_template)
    declared = payload.variables or {}
    if declared:
        unknown = sorted(set(declared) - needed)
        undeclared = sorted(needed - set(declared))
        if undeclared:
            raise InvalidRequestError(
                f"Template uses undeclared variables: {', '.join(undeclared)}",
                param="variables",
            )
        if unknown:
            raise InvalidRequestError(
                f"Declared variables are not used: {', '.join(unknown)}", param="variables"
            )
    else:
        declared = {field: {"type": "string"} for field in sorted(needed)}

    async with session_factory() as session:
        async with session.begin():
            prompt = await _locked_prompt(session, name)
            latest = await session.scalar(
                select(func.coalesce(func.max(PromptVersion.version), 0)).where(
                    PromptVersion.prompt_id == prompt.id
                )
            )
            version = PromptVersion(
                prompt_id=prompt.id,
                version=int(latest or 0) + 1,
                template=payload.template,
                system_template=payload.system_template,
                variables=declared,
                changelog=payload.changelog,
                created_by=principal.id,
            )
            session.add(version)
            await session.flush()
            await record_audit(
                session,
                actor_id=principal.id,
                action="prompt.version.create",
                target_type="prompt_version",
                target_id=version.id,
                meta={"name": name, "version": version.version},
                ip=client_ip(request),
            )
            detail = await _load_detail(session, prompt)
    return detail


@router.post("/{name}/promote", response_model=PromptDetail)
async def promote_version(
    name: str,
    payload: PromptPromote,
    request: Request,
    principal: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> PromptDetail:
    async with session_factory() as session:
        async with session.begin():
            prompt = await _locked_prompt(session, name)
            target = await session.scalar(
                select(PromptVersion).where(
                    PromptVersion.prompt_id == prompt.id,
                    PromptVersion.version == payload.version,
                )
            )
            if target is None:
                raise NotFoundError(
                    f"Prompt version not found: {name} v{payload.version}",
                    code="prompt_version_not_found",
                )
            await _move_alias(session, prompt=prompt, target=target, actor=principal)
            await record_audit(
                session,
                actor_id=principal.id,
                action="prompt.promote",
                target_type="prompt",
                target_id=prompt.id,
                meta={
                    "name": name,
                    "version": target.version,
                    "cache_namespace_version": prompt.cache_namespace_version,
                },
                ip=client_ip(request),
            )
            detail = await _load_detail(session, prompt)
    return detail


@router.post("/{name}/rollback", response_model=PromptDetail)
async def rollback_prompt(
    name: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> PromptDetail:
    async with session_factory() as session:
        async with session.begin():
            prompt = await _locked_prompt(session, name)
            alias = await session.get(PromptAlias, prompt.id)
            if alias is None or alias.previous_version_id is None:
                raise ConflictError(
                    f"Prompt has no previous version to roll back to: {name}",
                    code="no_previous_version",
                )
            target = await session.get(PromptVersion, alias.previous_version_id)
            if target is None:
                raise ConflictError(
                    f"Previous version no longer exists: {name}", code="no_previous_version"
                )
            await _move_alias(session, prompt=prompt, target=target, actor=principal)
            await record_audit(
                session,
                actor_id=principal.id,
                action="prompt.rollback",
                target_type="prompt",
                target_id=prompt.id,
                meta={
                    "name": name,
                    "version": target.version,
                    "cache_namespace_version": prompt.cache_namespace_version,
                },
                ip=client_ip(request),
            )
            detail = await _load_detail(session, prompt)
    return detail
