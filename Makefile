# One command:  make run
# Uses .venv automatically; every target works on macOS and Linux.
SHELL := /bin/bash
VENV  := .venv
PY    := $(VENV)/bin/python
PIP   := $(VENV)/bin/pip
STAMP := $(VENV)/.requirements.stamp

.DEFAULT_GOAL := help
.PHONY: help dev run setup env redis versions test ingest sync-nas release tags check up down clean prod-init prod-check prod-up prod-ingest prod-logs prod-down

help: ## list commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

dev: setup env redis versions check test ## DEVELOPMENT, all in one go: set up, check, test, index, run everything
	@$(PY) scripts/ingest.py --local >/dev/null && echo "index rebuilt"
	@source $(VENV)/bin/activate && ./scripts/run_local.sh

run: setup env redis versions ## set up (first time) and run Redis, MCP, API and UI
	@source $(VENV)/bin/activate && ./scripts/run_local.sh

setup: $(STAMP) ## create .venv and install dependencies (only when requirements.txt changes)

$(VENV)/bin/python:
	@command -v python3 >/dev/null || { echo "python3 not found (needs 3.11+)"; exit 1; }
	python3 -m venv $(VENV)

$(STAMP): requirements.txt | $(VENV)/bin/python
	$(PIP) install -q --upgrade pip
	$(PIP) install -q -r requirements.txt
	@touch $(STAMP)

env: ## create an offline .env if none exists (never overwrites yours)
	@[ -f .env ] || { printf 'LLM_PROVIDER=fake\nVECTOR_BACKEND=local\nEMBEDDING_PROVIDER=local\nLANGSMITH_TRACING=false\n' > .env; echo "created offline .env (add API keys to use real models)"; }

redis: ## install Redis with Homebrew if missing (optional; local S3 needs nothing extra)
	@command -v redis-server >/dev/null || { command -v brew >/dev/null && brew install redis || echo "redis not installed - using in-memory stores"; }

versions: setup ## refresh the module version table in README.md
	@$(PY) scripts/module_versions.py readme

test: setup ## run the test suite
	@$(PY) -m pytest -q

ingest: setup ## build the index (local + Pinecone when configured)
	@$(PY) scripts/ingest.py

sync-nas: setup ## sync documents from the configured NAS and re-index
	@$(PY) scripts/sync_nas.py

ci: setup ## run exactly what GitHub CI runs: versions, tests, evaluation, security scan
	@$(PY) scripts/module_versions.py compat && $(PY) scripts/module_versions.py readme --check
	@$(PY) -m pytest -q
	@LLM_PROVIDER=fake VECTOR_BACKEND=local EMBEDDING_PROVIDER=local LANGSMITH_TRACING=false SQLITE_PATH=$$(mktemp -d)/a.db $(PY) scripts/evaluate.py > /dev/null; rc=$$?; git checkout -q -- docs/EVALUATION.md eval/results/latest.json 2>/dev/null; [ $$rc -eq 0 ] && echo "evaluation: all gates passed" || { echo "evaluation FAILED"; exit 1; }
	@$(PY) -m bandit -q -r app -ll -x app/security/sandbox_worker.py && echo "security scan: clean"

eval: setup ## run the evaluation set through the real agent graph (quality + safety gates)
	@LLM_PROVIDER=$${LLM_PROVIDER:-fake} $(PY) scripts/evaluate.py $(if $(online),--online,) $(if $(langsmith),--langsmith,)

cloud-check: setup ## prove Pinecone + LangSmith work with your keys (index, hybrid query, rerank, traced evaluation)
	@$(PY) scripts/verify_cloud.py

check: setup ## module version, compatibility and README checks (same as CI)
	@$(PY) scripts/module_versions.py compat && $(PY) scripts/module_versions.py readme --check

release: setup ## release one module: make release m=retrieval v=1.2.0
	@[ -n "$(m)" ] && [ -n "$(v)" ] || { echo "usage: make release m=<module> v=<X.Y.Z>"; exit 1; }
	@source $(VENV)/bin/activate && ./scripts/release_module.sh $(m) $(v)

tags: ## recreate release tags from release commits and push them
	@./scripts/tag_releases.sh --push

up: ## run with Docker Compose (needs MCP_SERVICE_TOKEN and REDIS_PASSWORD in .env)
	docker compose up --build

down: ## stop Docker Compose
	docker compose down

clean: ## remove caches and the local index (keeps .venv and .env)
	rm -rf .pytest_cache logs data/index data/*.db
	find . -name __pycache__ -type d -prune -exec rm -rf {} +

# ---------------------------------------------------------------- production
PROD := docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production

prod-init: ## PRODUCTION: create .env.production with strong random secrets (never overwrites)
	@python3 scripts/prod_env.py init

prod-check: setup ## PRODUCTION: validate .env.production (same rules the API enforces)
	@$(PY) scripts/prod_env.py check

prod-up: prod-check ## PRODUCTION: build and start behind HTTPS (Caddy); only ports 80/443 exposed
	$(PROD) up -d --build
	@$(PROD) ps

prod-ingest: ## PRODUCTION: load documents into Pinecone inside the running API container
	$(PROD) exec api python scripts/ingest.py

prod-logs: ## PRODUCTION: follow logs
	$(PROD) logs -f --tail=100

prod-down: ## PRODUCTION: stop (volumes and data are kept)
	$(PROD) down
