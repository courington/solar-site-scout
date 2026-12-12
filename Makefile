# sitescout: commands from SPEC.md. Targets for later tasks are added by those tasks.
.DEFAULT_GOAL := help
.PHONY: help install test test-backend test-unit test-e2e demo readme-table lint format probe extract evals gate dev dev-api dev-web examples upload-data modal-secret deploy

UV := cd api && uv

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-14s %s\n", $$1, $$2}'

WEB := cd web && npm

install: ## Install backend dependencies (with the extract group) and frontend dependencies
	$(UV) sync --all-groups
	$(WEB) ci

test: test-backend test-unit ## Run every offline test suite

test-backend: ## Backend tests (pytest)
	$(UV) run pytest

test-unit: ## Frontend unit tests (Vitest)
	$(WEB) test

test-e2e: ## End-to-end tests (Playwright) on the production build, backend mocked. First run: cd web && npx playwright install --only-shell chromium
	$(WEB) run test:e2e

demo: ## Record the README demo on the deployed site: docs/demo.mp4, .gif, .vtt and transcript (one live question, ~$0.003: ask first; needs ffmpeg)
	$(WEB) run demo

lint: ## Lint and check formatting (ruff), then lint and type-check the frontend (eslint, vue-tsc)
	$(UV) run ruff check . ../evals
	$(UV) run ruff format --check . ../evals
	$(WEB) run lint
	$(WEB) run typecheck

format: ## Apply formatting and safe lint fixes
	$(UV) run ruff format . ../evals
	$(UV) run ruff check --fix . ../evals

probe: ## Task 1 probe of the Major TOM datasets (network; reads ~1.4 GB)
	$(UV) run python -m scripts.probe_major_tom

extract: ## Build data/ from the pinned datasets (network; hours on a first run, then resumes from data/work/)
	$(UV) run python -m extract.cells
	$(UV) run python -m extract.regions
	$(UV) run python -m extract.dem
	$(UV) run python -m extract.viirs
	$(UV) run python -m extract.viirs finalize
	$(UV) run python -m extract.s2
	$(UV) run python -m extract.s2 finalize
	$(UV) run python -m extract.siglip
	$(UV) run python -m extract.reference_sites
	$(UV) run python -m extract.build
	shasum -a 256 data/*.parquet

evals: ## Live evals: MODEL=<pydantic-ai model id> [THINKING=<level>] [ARGS="--only <case ids>"]; reads .env (spends money: ask first)
	@test -n "$(MODEL)" || (echo "Give a model: make evals MODEL=<pydantic-ai model id>"; exit 2)
	cd api && set -a && if [ -f ../.env ]; then . ../.env; fi && set +a && \
		PYTHONPATH=.. uv run python -m evals.run --model "$(MODEL)" $(if $(THINKING),--thinking "$(THINKING)") $(ARGS)

dev: ## Backend on :8000 and frontend on :5173 together (Ctrl-C stops both)
	@$(MAKE) --no-print-directory -j2 dev-api dev-web

dev-web: ## Frontend on :5173; Vite passes the API paths to :8000. Reads web/.env.local for VITE_MAPBOX_TOKEN
	$(WEB) run dev

dev-api: ## Backend on :8000 against data/ (or SITESCOUT_DATA_DIR); reads .env; spend control only if Supabase is set
	cd api && set -a && if [ -f ../.env ]; then . ../.env; fi && set +a && \
		uv run uvicorn sitescout.api:dev --factory --reload --port 8000 --no-access-log

readme-table: ## Regenerate README.md's model and cost table from evals/results/ (offline)
	cd api && PYTHONPATH=.. uv run python -m evals.readme_table

gate: ## Offline eval gate against origin/main, as CI runs it: [MODEL=<id>] [THINKING=<level>]
	@base=$$(mktemp -d) && git fetch -q origin main && git archive origin/main api/sitescout evals | tar -x -C "$$base" && \
		cd api && PYTHONPATH=.. uv run python -m evals.gate --base "$$base" \
		$(if $(MODEL),--model "$(MODEL)") $(if $(THINKING),--thinking "$(THINKING)")

# Modal: each of these spends money or changes something remote, so ask the owner first.

examples: ## Regenerate data/examples.json, one live run per example question; reads .env (spends money: ask first)
	cd api && set -a && if [ -f ../.env ]; then . ../.env; fi && set +a && \
		SITESCOUT_MODEL=$${SITESCOUT_MODEL:-anthropic:claude-haiku-5-5} SITESCOUT_THINKING=$${SITESCOUT_THINKING:-off} \
		uv run python -m scripts.make_examples

upload-data: ## Copy the store's files, and examples.json if present, to the Modal Volume (ask first)
	cd api && { uv run modal volume create sitescout-data 2>/dev/null || true; } && \
		for f in $$(uv run python -c "from sitescout.store import STORE_FILES; print(*STORE_FILES)") \
			$$(test -f ../data/examples.json && echo examples.json); do \
			uv run modal volume put --force sitescout-data "../data/$$f" "/$$f" || exit 1; done && \
		uv run modal volume ls sitescout-data /

modal-secret: ## Create or replace the Modal secret `sitescout` from .env, without printing a value (ask first)
	cd api && uv run python -m scripts.modal_secret ../.env

deploy: ## Deploy the backend to Modal (ask first)
	cd api && uv run modal deploy deploy/modal_app.py
