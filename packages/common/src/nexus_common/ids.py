"""Identifier helpers. All ids are opaque strings safe to log."""

from __future__ import annotations

import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def new_request_id() -> str:
    return new_id("req")


def new_trace_id() -> str:
    return new_id("trc")


def new_attempt_id() -> str:
    return new_id("att")


def new_session_id() -> str:
    return new_id("ses")


def new_correlation_id() -> str:
    return new_id("cor")
