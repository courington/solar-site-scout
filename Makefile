# sitescout: commands from SPEC.md. Targets for later tasks are added by those tasks.
.DEFAULT_GOAL := help
.PHONY: help install test test-backend lint format probe extract evals gate dev

UV := cd api && uv

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-14s %s\n", $$1, $$2}'

install: ## Install backend dependencies, including the extract group
	$(UV) sync --all-groups

test: test-backend ## Run every offline test suite

test-backend: ## Backend tests (pytest)
	$(UV) run pytest

lint: ## Lint and check formatting
	$(UV) run ruff check . ../evals
	$(UV) run ruff format --check . ../evals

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

dev: ## Backend on :8000 against data/ (or SITESCOUT_DATA_DIR); reads .env; spend control only if Supabase is set
	cd api && set -a && if [ -f ../.env ]; then . ../.env; fi && set +a && \
		uv run uvicorn sitescout.api:dev --factory --reload --port 8000 --no-access-log

gate: ## Offline eval gate against origin/main, as CI runs it: [MODEL=<id>] [THINKING=<level>]
	@base=$$(mktemp -d) && git fetch -q origin main && git archive origin/main api/sitescout evals | tar -x -C "$$base" && \
		cd api && PYTHONPATH=.. uv run python -m evals.gate --base "$$base" \
		$(if $(MODEL),--model "$(MODEL)") $(if $(THINKING),--thinking "$(THINKING)")
