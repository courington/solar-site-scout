# Implementation Plan: site scout V1

Source spec: [`SPEC.md`](../SPEC.md) (approved 2026-12-09)
Task list: [`tasks/todo.md`](todo.md), with acceptance criteria, verification and files for every task.
Status: draft, waiting for review.

## Overview

`sitescout` answers plain-English questions about where in Colorado utility-scale solar might fit. It does this with a Pydantic AI agent calling typed tools over a small local store extracted once from four Major TOM datasets. The build follows the spec's module order (`extract` → `store` → `tools` → `agent` → `evals` → `api` → `web`). Within `extract`/`store`/`tools`, each data layer (terrain, development, vegetation, similarity) is built as its own vertical slice: extraction step, store query and agent tool together, tested on its own. A risk-first probe comes before everything else, and the agent stays private until the eval suite scores 22 of 24.

## Architecture Decisions

These are the plan's own decisions. The spec's Decisions 1–9 are taken as approved and not repeated here.

1. **The probe goes first and gates the plan.** Task 1 answers Open Questions 1–6 before any project code exists. Checkpoint 1 is a real stop: if cell ids don't join, Colorado's rows can't be found without bulk downloads, or the licenses rule out a public store, the plan is revised before Task 2.
2. **CI never depends on dataset files.** The 20-cell fixture store in `api/tests/fixtures/` is synthetic: plausible values written by a builder script, not copied from Major TOM. Tests that read the recorded real patches from Task 1 skip when those files are missing. That keeps CI green whatever Open Question 3 decides, and avoids publishing derived data before the license is settled.
3. **Slices share four files, so they run one at a time.** Every data slice (Tasks 7–13) adds to `store.py`, `tools.py`, `models.py` and `thresholds.py`. Two slices in parallel would conflict on those files, so they run in sequence. Task 4's pure math modules (`terrain.py`, `geo.py`) don't touch them.
4. **Extraction is resumable, one dataset per module.** Each `api/extract/<dataset>.py` writes its own intermediate Parquet under `data/work/`. A failed or rate-limited run restarts from the cells it hasn't done. Task 14 joins the pieces into the final store and checks that a rerun is byte-identical.
5. **The contract is fixed before the web work starts.** `models.py` (Task 3, extended through Task 13) and `ScoutResponse` (Task 19) are the frontend's contract. Web tasks build against mocked responses shaped from those models, so they can begin once Task 19 is done, even while deployment (Task 21) is in progress.
6. **Anything that spends money or goes public is an ask-first step at execution time.** Live eval runs (Tasks 17–18), Modal and Railway deploys (Tasks 21, 26), creating Supabase tables (Task 20) and publishing a store release all need the owner's go-ahead when they're reached, not just approval of this plan.

## Dependency Graph

```
T1 probe ──► Checkpoint 1 (go / revise)
  │
  ▼
T2 scaffold + CI ──► T3 models + thresholds ──► T4 geo + terrain math (pure)
                              │                        │
                              ▼                        │
                    T5 cells + regions extract         │
                              │                        │
                              ▼                        │
                    T6 store + resolve_area ◄──────────┘
                              │
     ┌──────────────┬─────────┴───────┬──────────────────┐
     ▼              ▼                 ▼                  ▼
 T7 terrain    T8 VIIRS extract   T10 vegetation    T11 embeddings + find_similar
   slice           │                 slice               │
                   ▼                                     ▼
              T9 development                        T12 reference sites
                 tools
     └──────────────┴─────────┬───────┴──────────────────┘
                              ▼
                    T13 ranking + describe_cells
                              ▼
                    T14 full store build + manifest
                              ▼
          T15 agent offline ──► T16 validator ──► T17 eval suite ──► T18 model choice + live CI
                                                                            ▼
                                                  T19 API ──► T20 limits ──► T21 Modal deploy
                                                   │
                                                   ▼
                              T22 web scaffold ──► T23 map + question ──► T24 results panel
                                                                       ──► T25 steps, usage, caveats
                                                                                ▼
                                                                  T26 e2e + Railway deploy
                                                                                ▼
                                                                  T27 README, diagram, demo
```

The data slices (T7, T8–T9, T10, T11–T12) are independent in data, but Decision 3 above keeps them sequential.

## Task List

### Phase 1: Risk probe
- [x] Task 1: Probe the four Major TOM datasets and answer Open Questions 1–6

### Checkpoint 1: Probe review (stop)
- [x] Open Questions 1–6 answered in `SPEC.md` with sources
- [x] Plan kept; four spec changes accepted; Decision 3 confirmed (2026-12-09)
- [ ] Open Question 3: fixtures stay git-ignored; owner is asking the Major TOM maintainers on 2026-12-10; answer needed by Checkpoint 4

### Phase 2: Foundation
- [x] Task 2: Repository scaffold, Makefile and offline CI
- [x] Task 3: Core Pydantic models and thresholds module
- [x] Task 4: Pure geo and terrain math with synthetic tests

### Checkpoint 2: Foundation
- [ ] `make test` and `make lint` pass locally and in CI

### Phase 3: Data slices
- [x] Task 5: Extract Colorado's cells and build `regions.json`
- [x] Task 6: Store skeleton, fixture store and the `resolve_area` tool
- [x] Task 7: Terrain slice: DEM extraction and `filter_terrain`

### Checkpoint 3: First slice end to end
- [x] Terrain statistics extracted for every Colorado cell
- [x] `resolve_area` → `filter_terrain` works on the real store from a Python shell
- [x] Three cells spot-checked against USGS topo (owner approved 2026-12-10)

- [x] Task 8: Extract VIIRS lit blocks and calibrate `LIT_MIN_RADIANCE`
- [ ] Task 9: Development tools: `filter_development` and `measure_distance`
- [ ] Task 10: Vegetation slice: NDVI extraction, `DENSE_VEG_NDVI` and `filter_vegetation`
- [ ] Task 11: Embeddings slice: SigLIP extraction, cosine top-k and `find_similar`
- [ ] Task 12: Reference solar sites
- [ ] Task 13: Ranking and `describe_cells`
- [ ] Task 14: Full store build, manifest and determinism check

### Checkpoint 4: Store complete
- [ ] `make extract` builds the whole store; a rerun is byte-identical (Success criterion 2)
- [ ] Manual check 1 (store sanity, 10 cells) recorded in `SPEC.md`
- [ ] Every tool tested on the fixture store

### Phase 4: Agent and evals
- [ ] Task 15: Agent with offline tests and Logfire tracing
- [ ] Task 16: Output validator
- [ ] Task 17: Eval suite (24 cases, scorer, recall@10)
- [ ] Task 18: Model comparison, default model and the live eval workflow

### Checkpoint 5: Agent earns exposure
- [ ] Suite ≥ 22 of 24 on the chosen model, results committed (Success criterion 4)
- [ ] Median cost ≤ $0.01 and p95 latency ≤ 20 s (Success criterion 5)
- [ ] Manual check 2 (flagship question) recorded; owner confirms Decision 7

### Phase 5: API and deployment
- [ ] Task 19: FastAPI endpoints and `ScoutResponse`
- [ ] Task 20: Rate limits, access keys and the daily spend cap
- [ ] Task 21: Modal deployment and cached examples

### Checkpoint 6: Backend live
- [ ] Deployed `/scout` answers the flagship question; `/examples` makes no model call
- [ ] Per-IP limit, daily cap and access key each tested live once

### Phase 6: Web
- [ ] Task 22: Web scaffold, API client, Pinia store and formatting
- [ ] Task 23: Map and question flow
- [ ] Task 24: Interpretation, candidate list and evidence card
- [ ] Task 25: Steps list, usage line, caveat, attributions and access key
- [ ] Task 26: End-to-end tests and Railway deployment

### Checkpoint 7: Product complete
- [ ] Success criterion 8 on the deployed site; `make test` and the eval workflow pass on `main`

### Phase 7: Docs and demo
- [ ] Task 27: README, architecture diagram, demo GIF and manual check 3

### Checkpoint 8: V1 done
- [ ] Success criteria 1–11 all met and recorded

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Cell ids don't join across datasets (Open Question 1) | Retired | Task 1: all 2,676 cells join on the stripped id. |
| No way to find Colorado's rows without scanning shards (Open Question 2) | Retired | Task 1: metadata files and the VIIRS index locate every row; SigLIP needs two whole files (2 GB). |
| S2L2A read is 11 GB for Colorado (measured in Task 1) | Low | Resumable extraction on Modal or overnight; product chosen from metadata; empty products skipped without a read. |
| Share-alike or "all rights reserved" terms rule out a public store or demo (Open Question 3) | High | Nothing derived is committed or served until settled; CI uses a synthetic store. Ask the Major TOM maintainers if the cards don't settle it. Worst case: publish the code only, and the demo serves statistics under CC BY-SA with attribution. |
| Hugging Face rate limits or flaky range reads during extraction | Med | Resumable per-dataset extraction (Architecture Decision 4), pinned revisions, retries with backoff. |
| Small models call tools unreliably or drift from the evidence | Med | Deterministic ranking and the output validator limit the damage; Task 18 compares several models and can pick a larger one if the cost target allows. |
| Live evals in CI overspend | Med | $1 cap per run through the same spend guard as the API, path-filtered triggers, offline tests on every push. |
| Modal cold start with DuckDB and a 200 MB Volume blows the latency budget | Low | Open the store once per container; measure cold and warm latency in Task 21; keep one warm container if p95 needs it (cost noted). |
| Winter imagery (24% of cells) skews NDVI and similarity | Med | Season carried in evidence and summaries; at least two winter cells in Manual check 1. |
| Mixed nighttime-light years (2016–2023) blur "lit" across cells | Med | `viirs_year` in evidence; `LIT_MIN_RADIANCE` calibrated across years; a single 2024 layer stays deferred. |
| A reference site's imagery predates the plant | Low | Task 12 records the imagery date against the in-service year and drops references that fail. |

## Parallelization

- **Safe alongside the sequence:** Task 4 (pure math) after Task 3; Task 12 (reference sites research) any time after Task 1, as long as it only writes `reference_sites.json`; web Tasks 22–25 after Task 19, against mocks.
- **Must stay sequential:** Tasks 6–13 (shared `store.py`, `tools.py`, `models.py`, `thresholds.py`); Tasks 15–18 (each builds on the last); anything after Checkpoint 1.
- **Contract first:** freeze `ScoutResponse` in Task 19 before parallel web work.

## Open Questions

- **Plan-level:** none blocking. Spec Open Questions 1–6 are Task 1's job; 7 is answered in Tasks 7, 8 and 10; 8 in Task 12; 10 at Task 18.
- **Owner decisions coming up:** fixture commit policy (Checkpoint 1), default model (Checkpoint 5, Decision 7), project name before the demo is deployed (Decision 9).
