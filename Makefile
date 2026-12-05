.PHONY: install dev-db api worker test lint fmt web web-test types migrate

install:            ## Python workspace + web deps
	uv sync
	cd web && npm install

dev-db:             ## Local Postgres + OpenSearch
	docker compose up -d

api:                ## API service on :8000
	uv run uvicorn teamhub_api.main:app --reload --port 8000

worker:             ## Agent worker (runs one briefing locally)
	uv run python -m teamhub_agents.worker --agent briefing --team payments-core

test:
	uv run pytest

lint:
	uv run ruff check . && uv run ruff format --check .

fmt:
	uv run ruff check --fix . && uv run ruff format .

web:
	cd web && npm run dev

web-test:
	cd web && npm test

migrate:            ## Apply migrations/ to TEAMHUB_DATABASE_URL
	uv run python -m teamhub_api.migrate

types:              ## Regenerate web/src/api/generated from the FastAPI OpenAPI schema
	uv run python -m teamhub_api.export_openapi > web/openapi.json
	cd web && npm run gen:types
