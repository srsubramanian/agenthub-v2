.PHONY: install dev-db api worker listen event event-story incident-story mcp-pins test lint fmt web web-test types migrate \
	runner runner-skills runner-ask runner-ask-v1

install:            ## Python workspace + web deps
	uv sync --all-packages --all-extras
	cd web && npm install

dev-db:             ## Local Postgres + OpenSearch
	docker compose up -d

api:                ## API service on :8000
	uv run uvicorn teamhub_api.main:app --reload --port 8000

worker:             ## Agent worker (runs one briefing locally)
	uv run python -m teamhub_agents.worker --agent briefing --team payments-core

listen:             ## Agent worker in ambient mode: wakes agents on events (docs/event-layer.md)
	uv run python -m teamhub_agents.worker --listen --post-to http://localhost:8000

E ?= build-failed
event:              ## Fire one sample event: make event E=build-failed|build-passed|tests-failed|...
	uv run python -m teamhub_shared.sample_events $(E)

event-story:        ## Fire a short release day, one event every few seconds
	uv run python -m teamhub_shared.sample_events story

incident-story:     ## Fire a deploy, an alert on the same service, then its resolve
	uv run python -m teamhub_shared.sample_events incident-story

mcp-pins:           ## What each MCP server offers now against the pins in the tool catalog
	uv run python -m teamhub_shared.mcp_source

test:
	uv run pytest

lint:
	uv run ruff check . && uv run ruff format --check . && python3 tools/check_guardrails.py

guardrails:         ## Design guardrails from docs/team-hub-brief.md that code can check
	python3 tools/check_guardrails.py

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

# --- Hub runner local example (docs/hub-runner.md) ---------------------------------------------
HUB ?= http://localhost:8000
ME ?= priya.n
REPO ?= .

runner:             ## Start your runner: connects OUT to the API and waits (Ctrl+C stops it)
	uv run teamhub-runner --hub $(HUB) --owner $(ME) --repo agenthub-v2=$(REPO)

runner-skills:      ## Skill versions the hub knows: digest, default, allowed
	@curl -s $(HUB)/v1/runner/skills | python3 -m json.tool

runner-ask:         ## Ask your runner for repo-status at the default version
	@curl -s -X POST $(HUB)/v1/runner/requests -H 'Content-Type: application/json' \
	  -H 'X-Teamhub-User: $(ME)' \
	  -d '{"team":"payments-core","skill":"repo-status","inputs":{"repo":"agenthub-v2"}}' \
	  | python3 -m json.tool

runner-ask-v1:      ## Same, pinned to the older version 1.0.0
	@curl -s -X POST $(HUB)/v1/runner/requests -H 'Content-Type: application/json' \
	  -H 'X-Teamhub-User: $(ME)' \
	  -d '{"team":"payments-core","skill":"repo-status","version":"1.0.0","inputs":{"repo":"agenthub-v2"}}' \
	  | python3 -m json.tool
