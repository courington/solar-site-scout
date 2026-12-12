# Agents

Quick routing guide for AI agents working in this repo. Start here, then open the smallest relevant section of the spec. Don't load all of it.

**What this is:** `sitescout`, a Pydantic AI agent that does first-pass desk screening for utility-scale solar in Colorado. It answers plain-English questions with ranked ~10 km grid cells, using typed tools over a local store extracted once from four Major TOM datasets. It's a portfolio project: the engineering (typed tools, evals, tracing, enforced budgets) matters as much as the map.

**Source of truth:** [`SPEC.md`](SPEC.md) (approved). Plan: [`tasks/plan.md`](tasks/plan.md). Task list: [`tasks/todo.md`](tasks/todo.md).

**Status:** Tasks 1–21 are merged: the agent, evals, the HTTP API, spend control, and the backend live on Modal (Checkpoint 6 passed). Phase 6, the web app, is done: `web/` has the API client, formatting, the Pinia store (Task 22), the map, question box, examples and caveat (Task 23), the interpretation, candidate list, map fills and evidence card (Task 24), and the steps list, usage line, error notices, access key and trace link (Task 25). Task 26 added the end-to-end tests, CORS and the Railway image, and the site is live at https://solar-site-scout-production.up.railway.app. Checkpoint 7 passed. Task 27 is done: the demo video (`make demo`), the architecture diagram, the README with its cost table generated from `evals/results/`, and Manual check 3. Checkpoint 8 (V1 done) is next.

## How work happens here

- **Pick up the next unchecked task** in `tasks/todo.md`. Each task lists its acceptance criteria, verification command and the files it should touch. Stay inside them.
- **Stop at checkpoints.** A `## Checkpoint` in `tasks/todo.md` is a human review. Report and wait; don't roll on into the next phase.
- **Spec first.** If a decision changes (a threshold, a model field, a file layout, a data assumption), update `SPEC.md` in the same change, before or with the code. New ideas go under the spec's "Out of Scope (Deferred)" list, not into the current task.
- **Changing the agent or the evals:** a PR that touches the gated files (`GATED_FILES` in `evals/run.py`) needs a fresh `make evals` results file from that exact code, or CI's eval gate fails. That run spends money, so ask the owner first. `make gate` checks it locally. A new results file also changes the README's cost table: run `make readme-table`, or `make test` fails.
- **Branches and PRs:** work on a branch, open a PR into `main`. **Never merge a PR or turn on auto-merge** without explicit permission from the owner.
- **The repo is SHA-1.** It was briefly created as SHA-256 and recreated. If `git fetch` says `mismatched algorithms`, the local clone is a stale SHA-256 one: clone again rather than working around it.

## Hard rules

These come from the spec's [Boundaries](SPEC.md#boundaries). Breaking one is a bug, whatever the task says.

**Never:**
- Let the model produce a number, cell id or data source. Every number comes from a tool, and the output validator re-checks evidence against the store.
- Call Hugging Face or download dataset files at request time. Only `api/extract/` touches the datasets.
- Describe a cell as buildable, permitted, connectable, engineering-grade, or "suitable" without "candidate". Present nighttime light as grid capacity or load.
- Expose a provider key, the Supabase secret key or raw access keys to the browser or to logs.
- Commit or publish anything derived from the datasets (`data/`, recorded fixtures, per-cell values in eval results) until spec Open Question 3 (share-alike licensing) is settled. CI uses a synthetic fixture store for this reason. The only exception is the demo video (`docs/demo.*`), which the owner approved on 2026-12-11.

**Always:**
- Run `make test` before committing.
- Keep `terrain.py`, `geo.py`, `similarity.py` and `ranking.py` free of I/O.
- Show the screening-only caveat and the dataset attributions wherever results appear.
- Record source dataset revisions in `manifest.json` and in every response.

**Ask the owner first:**
- Adding a dependency beyond the spec's [Tech Stack](SPEC.md#tech-stack).
- Changing a threshold in `thresholds.py`, a per-query cap or the daily spend cap.
- Adding a dataset or a tool, turning on text search, or extending beyond Colorado.
- Changing the eval pass bar (22 of 24) or removing an eval case.
- Anything that spends money or goes public: live eval runs, Modal or Railway deploys, creating Supabase tables, publishing a store release.

## Tech stack

- **Backend (`api/`):** Python 3.12, uv, FastAPI, Pydantic v2, Pydantic AI, pydantic-evals, DuckDB, pyarrow, numpy, Logfire.
- **Extraction:** a separate `extract` dependency group (huggingface_hub, fsspec, rasterio). It never ships in the runtime image.
- **Frontend (`web/`):** Vue 3, TypeScript, Pinia, mapbox-gl, Vite. npm.
- **Hosting:** Modal (backend and extraction), Railway (static frontend), Supabase Postgres (usage and access keys only, never cell data).
- **Tests:** pytest, Vitest, Playwright. **CI:** GitHub Actions.

## Project layout (planned)

```text
api/
  sitescout/      models.py · thresholds.py · store.py (all DuckDB I/O) · tools.py (FunctionToolset)
                  agent.py · validator.py · api.py · limits.py (Supabase I/O)
                  terrain.py · geo.py · similarity.py · ranking.py   ← pure, no I/O
  extract/        one module per dataset (cells, dem, viirs, s2, siglip) + build.py
  scripts/        one-off scripts, e.g. probe_major_tom.py (not agent tools)
  deploy/         modal_app.py
  tests/          fixtures/ holds the synthetic 20-cell store
evals/            cases.yaml (24 cases) · evaluators.py · run.py · gate.py · results/
web/src/          lib/ (api.ts, format.ts) · stores/scout.ts · components/ · views/
data/             the extracted store: git-ignored, built by `make extract`
tasks/            plan.md · todo.md
```

`tools.py` defines the tools as a `FunctionToolset` and never imports `agent.py`. `agent.py` imports the toolset.

## Where to look

| Working on… | Open in `SPEC.md` |
|---|---|
| Dataset columns, sizes, ids, licenses | [Data Sources](SPEC.md#data-sources), then [Open Questions](SPEC.md#open-questions) 1–6 for what Task 1 found |
| Extraction steps and store files | [Extraction and the Local Store](SPEC.md#extraction-and-the-local-store) |
| What "flat", "lit block", "unforested", rank score mean | [Definitions](SPEC.md#definitions) |
| Tools, Pydantic models, cell sets, validator | [Agent and Tools](SPEC.md#agent-and-tools) |
| Model choice and per-query budget | [Model and Cost](SPEC.md#model-and-cost) |
| Endpoints, request/response shape, status codes | [API Contract](SPEC.md#api-contract) |
| UI behavior and wording | [Frontend Behavior](SPEC.md#frontend-behavior) |
| Eval cases, scoring, CI gating | [Evals](SPEC.md#evals) |
| Tracing and what never goes in a span | [Observability](SPEC.md#observability) |
| Rate limits, access keys, spend cap, Supabase schema | [Deployment and Spend Control](SPEC.md#deployment-and-spend-control) |
| Test expectations per module | [Testing Strategy](SPEC.md#testing-strategy) |
| User-facing caveats | [Limitations](SPEC.md#limitations) |
| Why a default was chosen | [Decisions](SPEC.md#decisions-proposed-defaults-for-approval) and [`tasks/plan.md`](tasks/plan.md) |

## Vocabulary

- **Cell:** one Major TOM grid point and its patch, about 10 km across. It's the unit the agent ranks and the map draws. Colorado has about 2,700.
- **Fragment:** one 384 × 384 px SigLIP window inside a cell (about 9 per cell). Similarity scores fragments and reports each cell's best one.
- **Block:** a 1 km square used only in extraction, to find lit areas.
- **Cell set:** a server-side set of cells identified by a `cell_set_id`. Tools pass set ids and summaries, never cell lists. Only `rank_cells` and `describe_cells` return cell details, at most 10.
- **`cell_id`:** the normalized grid id, for example `990D_37L`. The VIIRS index prefixes it with `MT10_`.

## Key conventions

- Units in names: `slope_p90_deg`, `dev_distance_km`, `elevation_mean_m`. Metric everywhere.
- Pydantic models at every tool boundary and the API; the functions under them take plain types.
- Tool docstrings are the model's documentation: one sentence of what, then the units of each limit.
- Tools never raise on an empty result: they return `count: 0`, and the agent explains why.
- Ranking is deterministic, with ties broken on `cell_id`. A score is shown with its terms, never as a probability.
- Every threshold lives in `api/sitescout/thresholds.py` with a comment citing its source.
- Extraction is resumable per dataset, and a rerun on the same revisions must give byte-identical Parquet.

## Common commands (planned)

```bash
make install                              # backend and frontend dependencies
make test                                 # all offline tests, no keys needed
make lint                                 # ruff, then eslint and vue-tsc
make dev                                  # backend :8000, frontend :5173
cd api && uv run python -m scripts.probe_major_tom   # Task 1 probe
make extract                              # build data/ (one-time, needs the extract group)
make evals MODEL=<model id>               # live evals: spends money, ask first
make gate                                 # offline: is the committed results file fresh and good enough?
make deploy                               # Modal: ask first
make readme-table                         # regenerate README.md's cost table from evals/results/ (offline)
make demo                                 # record docs/demo.* on the live site: spends ~$0.003, ask first (record-demo skill)
```

Offline tests use Pydantic AI's `TestModel` and `FunctionModel` and need no provider key. Tests that read real recorded patches skip when the fixtures are missing.
