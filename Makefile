# Tomato Nexus — common developer commands (run from repo root, Git Bash or Linux/macOS).

SHELL := /bin/bash
COMPOSE ?= docker compose
ALEMBIC := uv run alembic -c packages/database/alembic.ini

.PHONY: help install dev-up up down logs migrate seed lint format typecheck test test-int check \
        web-install web-dev web-build docker-build psql redis-cli

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## Create the uv venv (Python 3.12) and install the workspace
	uv sync --all-packages

dev-up: ## Start Postgres + Redis only (local development)
	$(COMPOSE) up -d postgres redis

up: ## Build and start the whole stack (http://localhost:8090)
	$(COMPOSE) up --build -d

down: ## Stop the stack, keep volumes
	$(COMPOSE) down

logs: ## Follow logs of all services
	$(COMPOSE) logs -f --tail=100

migrate: ## Apply Alembic migrations
	$(ALEMBIC) upgrade head

seed: ## Seed base catalog and bootstrap admin (idempotent)
	uv run python scripts/seed.py

psql: ## Open psql in the Postgres container
	$(COMPOSE) exec postgres psql -U nexus -d nexus

redis-cli: ## Open redis-cli in the Redis container
	$(COMPOSE) exec redis redis-cli

lint: ## Ruff lint + format check + mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

format: ## Auto-format Python
	uv run ruff check . --fix
	uv run ruff format .

typecheck: ## mypy over packages, services, tests
	uv run mypy

test: ## Unit and contract tests (no external services needed)
	uv run pytest tests/unit tests/contract -q

test-int: ## Integration tests (needs Postgres and Redis)
	uv run pytest tests/integration -q -m integration

check: lint test ## Everything CI runs for the backend

web-install: ## Install admin-web dependencies
	cd apps/admin-web && npm ci

web-dev: ## Run admin-web dev server
	cd apps/admin-web && npm run dev

web-build: ## Lint, typecheck and build admin-web
	cd apps/admin-web && npm run lint && npm run typecheck && npm run build

docker-build: ## Build all compose images
	$(COMPOSE) build

ps: ## Show compose status
	$(COMPOSE) ps
