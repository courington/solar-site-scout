# Tasks: site scout V1

Source: [`SPEC.md`](../SPEC.md) · Plan: [`tasks/plan.md`](plan.md)

Each task must also meet the standing bar: `make test` passes, no new lint errors, the spec is updated first if a decision changes, and nothing in the spec's "Never" list is broken. Tasks marked **ask first** need the owner's go-ahead when they're reached.

---

## Phase 1: Risk probe

## Task 1: Probe the four Major TOM datasets

**Description:** Write `api/scripts/probe_major_tom.py`. It lists Colorado's cells from the VIIRS `INDEX.parquet`, then for one Colorado cell reads the DEM patch, the S2L2A patch's B04, B08 and `cloud_mask`, the 2024 VIIRS patch and that cell's SigLIP rows. Each read uses column projection and range reads only. The probe prints what it finds, saves one recorded patch per dataset to `api/tests/fixtures/recorded/` (git-ignored for now), and the answers to Open Questions 1–6 are written into `SPEC.md` with their sources. Only a minimal `api/pyproject.toml` with the `extract` dependency group is created here; the full scaffold is Task 2.

**Acceptance criteria:**
- [x] Open Questions 1–6 each have an answer in `SPEC.md`, citing the file, column or row it came from
- [x] Bytes downloaded per dataset are recorded, with an estimate for all of Colorado (decides Decision 3)
- [x] The normalized `cell_id` form is confirmed, and the `CellId` pattern in the spec is corrected if needed

**Verification:**
- [x] Probe runs: `cd api && uv run python -m scripts.probe_major_tom`
- [x] Manual check: the recorded DEM patch opens in rasterio and its elevations look right for the cell's location

**Dependencies:** None

**Files likely touched:**
- `api/pyproject.toml`
- `api/scripts/__init__.py`
- `api/scripts/probe_major_tom.py`
- `SPEC.md`
- `.gitignore`

**Estimated scope:** Medium

## Checkpoint 1: Probe review (stop for the owner)
- [x] Open Questions 1–6 answered with sources (Open Question 3 stays open: the cards don't settle it)
- [x] Plan confirmed: id join, row lookup and sizes all workable; four spec changes accepted (2026-12-09)
- [x] Decision 3 kept (11 GB, resumable); no vegetation fallback
- [ ] Open Question 3: recorded fixtures stay git-ignored; owner is asking the Major TOM maintainers on 2026-12-10; answer needed by Checkpoint 4

---

## Phase 2: Foundation

## Task 2: Repository scaffold, Makefile and offline CI

**Description:** Set up the backend package and the commands in the spec: `make install`, `make test-backend`, `make test`, `make lint`. Configure uv groups (runtime, `dev`, `extract`), ruff and pytest. Add the offline CI workflow, which runs lint and tests on every push without a provider key. Add `.env.example` with the variable names from the spec, and no values.

**Acceptance criteria:**
- [x] `make install && make test` works from a fresh clone
- [x] CI runs on push and passes (run 48480476007, 2026-12-10)
- [x] `.env.example` lists every backend variable in the spec, all empty

**Verification:**
- [x] Tests pass: `make test`
- [x] Lint passes: `make lint`
- [x] Manual check: the CI run on the pushed branch is green

**Dependencies:** Checkpoint 1

**Files likely touched:**
- `Makefile`
- `api/pyproject.toml`
- `api/sitescout/__init__.py`
- `.github/workflows/ci.yml`
- `.env.example`

**Estimated scope:** Medium

## Task 3: Core Pydantic models and thresholds module

**Description:** Put the spec's models in `api/sitescout/models.py` exactly as specified (with any `CellId` correction from Task 1). Create `thresholds.py` with `FLAT_MAX_DEG`, `DENSE_VEG_NDVI`, a placeholder `LIT_MIN_RADIANCE` marked as uncalibrated, and the per-query caps, each with a comment citing its source.

**Acceptance criteria:**
- [x] Every model in the spec's Agent and Tools section exists with the same fields and limits, including `viirs_year` and `Season` from Checkpoint 1
- [x] Validators reject: two references or none, a distance with no target, all-zero rank weights, coordinates outside Colorado
- [x] Every threshold has a source comment; uncalibrated ones say so

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_models.py`

**Dependencies:** Task 2

**Files likely touched:**
- `api/sitescout/models.py`
- `api/sitescout/thresholds.py`
- `api/tests/test_models.py`

**Estimated scope:** Small

## Task 4: Pure geo and terrain math with synthetic tests

**Description:** Write `terrain.py` (Horn's 3 × 3 slope and aspect, the per-cell statistics in Definitions, nodata handling) and `geo.py` (haversine, bbox helpers, point-in-region). Both are pure: no I/O, no dataset knowledge. Tests use synthetic planes and cones.

**Acceptance criteria:**
- [x] A plane tilted 10° gives `slope_mean_deg` 10 ± 0.2 and aspect within 1° of its facing; a flat plane gives `flat_fraction` 1.0
- [x] Nodata (−32767) pixels are excluded and lower `valid_fraction`; Horn matches a hand-computed 3 × 3 example
- [x] Denver to Colorado Springs city-center haversine is 101.7 ± 0.5 km

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_terrain.py tests/test_geo.py`

**Dependencies:** Task 2 (can run alongside Task 3)

**Files likely touched:**
- `api/sitescout/terrain.py`
- `api/sitescout/geo.py`
- `api/tests/terrain_synthetic.py`
- `api/tests/test_terrain.py`
- `api/tests/test_geo.py`

**Estimated scope:** Medium

## Checkpoint 2: Foundation
- [ ] `make test` and `make lint` pass locally and in CI

---

## Phase 3: Data slices

## Task 5: Extract Colorado's cells and build `regions.json`

**Description:** Write extraction step 1. Read the VIIRS index at the pinned revision, keep the 2,676 cells with `admin:state = 'Colorado'`, and normalize ids by removing `MT10_`. Write `data/work/cells.parquet` (id, center, footprint, county). Take `county` from `admin:district`, except the 6 border cells labeled with Wyoming counties, which get their Colorado county from US Census outlines by point-in-polygon. Build `data/regions.json` from the 63 counties plus the presets "eastern Colorado", "San Luis Valley" and "Western Slope". Each preset records the rule that built it.

**Acceptance criteria:**
- [x] Exactly 2,676 cells, matching the probe
- [x] 63 counties in `regions.json` (no Broomfield); every cell belongs to exactly one Colorado county, and the 6 Wyoming-labeled cells are reassigned
- [x] Census outlines are fetched at extraction time with their source URL and date in `manifest.json`, not committed (recorded in `data/work/cells.source.json` for now; Task 14's `build.py` carries it into `manifest.json`)

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_extract_cells.py` (on a small saved index sample)
- [x] Manual check: plot cell centers over a Colorado outline; no gaps or strays

**Dependencies:** Tasks 3, 4

**Files likely touched:**
- `api/extract/__init__.py`
- `api/extract/cells.py`
- `api/extract/regions.py`
- `api/tests/test_extract_cells.py`

**Estimated scope:** Medium

## Task 6: Store skeleton, fixture store and the `resolve_area` tool

**Description:** The first vertical slice. `store.py` opens DuckDB over the Parquet files and keeps a cell-set registry per run (sets by reference, with `parent_id`). `tools.py` creates the `FunctionToolset` with `resolve_area`. A builder script writes the synthetic 20-cell fixture store that every later tool test uses (plan Architecture Decision 2).

**Acceptance criteria:**
- [x] `resolve_area` handles region, county, bbox and "colorado", and returns a `CellSetSummary`
- [x] An unknown region or `cell_set_id` returns an error message the model can read, not a stack trace
- [x] The fixture store is built by a script, contains no Major TOM data, and is small enough to commit

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_tools.py`

**Dependencies:** Task 5

**Files likely touched:**
- `api/sitescout/store.py`
- `api/sitescout/tools.py`
- `api/tests/fixtures/build_fixture_store.py`
- `api/tests/test_tools.py`

**Estimated scope:** Medium

## Task 7: Terrain slice: DEM extraction and `filter_terrain`

**Description:** Extraction step 2. Read each cell's DEM GeoTIFF, compute the terrain statistics with `terrain.py`, and write `data/work/terrain.parquet`. The extraction resumes from where it stopped. Add `store.filter_terrain` and the `filter_terrain` tool. Check that the "flat" default (5°, 0.6) keeps the Eastern Plains and drops the Front Range, and record the result in `thresholds.py`.

**Acceptance criteria:**
- [x] Every Colorado cell has terrain statistics or a recorded reason it doesn't (for example, low `valid_fraction`)
- [x] `filter_terrain` on the fixture store keeps exactly the expected ids and chains through `parent_id`
- [x] The "flat" default check is written into `thresholds.py` with the cells used

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_tools.py tests/test_extract_dem.py`
- [x] Recorded-patch test (skips without fixtures): DEM within 30 m of a USGS spot height in the cell
- [x] Manual check: Checkpoint 3's spot-check

**Dependencies:** Task 6

**Files likely touched:**
- `api/extract/dem.py`
- `api/sitescout/store.py`
- `api/sitescout/tools.py`
- `api/sitescout/thresholds.py`
- `api/tests/test_extract_dem.py`

**Estimated scope:** Medium

## Checkpoint 3: First slice end to end
- [x] Terrain statistics extracted for every Colorado cell (2,676 of 2,676, no notes)
- [x] `resolve_area` → `filter_terrain` works on the real store from a Python shell (Colorado 974 of 2,676 flat; eastern Colorado 817 of 996)
- [x] Three cells (one plains, one foothills, one mountain) spot-checked against USGS topo (435U_897L Lincoln, 441U_903L Jefferson, 441U_908L Clear Creek; owner approved 2026-12-10)
- [x] Owner reviews before the other slices (approved 2026-12-10)

## Task 8: Extract VIIRS lit blocks and calibrate `LIT_MIN_RADIANCE`

**Description:** Extraction step 3. Read each cell's VIIRS composite (its one year, 2016–2023, or the later of two) with one range read, average it to 1 km blocks, record `viirs_year`, and write the radiance statistics and `data/work/lit_blocks.parquet`. Calibrate `LIT_MIN_RADIANCE` so that Colorado's incorporated towns over about 1,000 people show as lit and open rangeland doesn't. Record the value and its evidence (the towns and rangeland cells checked) in `thresholds.py`. Answers Open Question 7 for lighting.

**Acceptance criteria:**
- [x] At least 20 towns over 1,000 people and 20 rangeland points checked, spread across composite years; the chosen value gets the stated share right, and the misses are listed
- [x] Block averaging is tested on a synthetic patch with a known answer
- [x] `lit_blocks.parquet` row count is in the spec's "tens of thousands" range, or the spec is corrected

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_extract_viirs.py`
- [x] Manual check: lit blocks over Mapbox satellite for Weld County line up with towns and well pads (owner checked 2026-12-10)

**Dependencies:** Task 7

**Files likely touched:**
- `api/extract/viirs.py`
- `api/sitescout/thresholds.py`
- `api/tests/test_extract_viirs.py`
- `SPEC.md`

**Estimated scope:** Medium

## Task 9: Development tools: `filter_development` and `measure_distance`

**Description:** Compute `dev_distance_km` per cell (nearest lit block center, own-cell blocks included, never zero by default). Add `filter_development` and `measure_distance` to the store and toolset.

**Acceptance criteria:**
- [x] A cell containing a lit block gets the distance to its nearest block, not 0
- [x] `filter_development` honors max and optional min distance on the fixture store
- [x] `measure_distance` matches `geo.haversine` for cell-to-cell and cell-to-point

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_tools.py`

**Dependencies:** Task 8

**Files likely touched:**
- `api/sitescout/store.py`
- `api/sitescout/tools.py`
- `api/tests/fixtures/build_fixture_store.py`
- `api/tests/test_tools.py`

**Estimated scope:** Small

## Task 10: Vegetation slice: NDVI, `DENSE_VEG_NDVI` and `filter_vegetation`

**Description:** Extraction step 4. Choose each cell's product from metadata (lowest `nodata`, then lowest `cloud_cover`); empty products give null vegetation without a read. Read B04, B08 and `cloud_mask`, convert DN with the per-baseline offset rule from Task 1, compute NDVI over clear pixels, and write the statistics with `imagery_date`, `imagery_season` and `clear_fraction`. About 11 GB: resumable, run on Modal or locally overnight. Calibrate `DENSE_VEG_NDVI` on known forest, irrigated-field and rangeland cells. Add `filter_vegetation`, which drops null-NDVI cells into `dropped_no_data` and reports `winter_imagery_cells` in `stats`.

**Acceptance criteria:**
- [x] The offset rule is unit-tested per baseline, and NDVI stays in −1..1 on every cell; cells under 0.5 `clear_fraction` or with empty products have null vegetation
- [x] `DENSE_VEG_NDVI` is calibrated and recorded with evidence in `thresholds.py`
- [x] `imagery_season` is set on every cell, and winter cells are listed for Manual check 1
  - 649 winter cells are listed in `data/work/vegetation.source.json`. Proposed for Manual check 1: `452U_885L` (Weld, plains, 2018-12-18) and `424U_940L` (Hinsdale, 3,487 m, 2020-02-26), plus `434U_933L` (Delta, 3,088 m, 2021-04-01) for mountain spring snow risk.
- [x] Owner approved `DENSE_VEG_NDVI` = 0.4 and the `snow_risk` flag (2026-12-10)

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_extract_s2.py tests/test_tools.py`

**Dependencies:** Task 9

**Files likely touched:**
- `api/extract/s2.py`
- `api/sitescout/store.py`
- `api/sitescout/tools.py`
- `api/sitescout/thresholds.py`
- `api/tests/test_extract_s2.py`

**Estimated scope:** Medium

## Task 11: Embeddings slice: SigLIP extraction, cosine top-k and `find_similar`

**Description:** Extraction step 5. Copy Colorado's SigLIP rows, L2-normalized, into `data/work/embeddings.parquet`. Write `similarity.py` (pure cosine top-k over a numpy matrix, Decision 4). Add `find_similar`, which takes a cell or point reference (site references come with Task 12). It returns a new cell set and each cell's best fragment as evidence.

**Acceptance criteria:**
- [x] A fragment's own cell ranks first against itself; top-k respects the input cell set
- [x] The matrix's memory size is recorded and under the spec's 150 MB estimate, or the spec is corrected
  - 101.9 MB (22,111 × 1,152 float32), recorded in `embeddings.source.json` and SPEC.md. 213 cells have no usable embeddings: duplicate, ambiguous and shared-vector fragments are dropped (Probe Results).
- [x] `find_similar` returns a `SimilarityResult` whose `cell_set_id` `rank_cells` can use later

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_similarity.py tests/test_tools.py`

**Dependencies:** Task 10

**Files likely touched:**
- `api/extract/siglip.py`
- `api/sitescout/similarity.py`
- `api/sitescout/tools.py`
- `api/tests/test_similarity.py`

**Estimated scope:** Medium

## Task 12: Reference solar sites

**Description:** Extraction step 6. Find a public source of Colorado utility-scale solar plant coordinates and in-service years (EIA-860 likely), and check its license and format. Build `reference_sites.json` with about 10 plants, each with its containing fragment and whether the fragment imagery postdates the plant. Wire `reference_site` into `find_similar`. Answers Open Question 8.

**Acceptance criteria:**
- [x] Source, license and access date recorded in the spec
- [x] Every kept reference's fragment imagery postdates its in-service year; failures are dropped and listed
  - 4 kept, 14 dropped with reasons in `data/work/reference_sites.source.json` and SPEC.md Open Question 8. Similarity from the 4 kept sites finds landscapes like their surroundings, not other plants (0 of 36 top matches).
- [x] `find_similar` with a site name works on the fixture store

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_tools.py`
- [x] Manual check: each kept fragment's thumbnail visibly shows panels (feeds Manual check 3)
  - First pass by Claude on the true-color contact sheet, recorded in `VISUAL_CHECK`; the owner confirmed the 4 picks on 2026-12-10. Manual check 3 still checks the top 5 matches per site.

**Dependencies:** Task 11 (the research part can start any time after Task 1)

**Files likely touched:**
- `api/extract/reference_sites.py`
- `data/reference_sites.json` (release artifact, git-ignored like the rest of `data/`)
- `api/sitescout/store.py`
- `SPEC.md`

**Estimated scope:** Small

## Task 13: Ranking and `describe_cells`

**Description:** Write `ranking.py` (pure: 0–1 term normalization across the ranked set, weighted sum, ties on `cell_id`). Add `rank_cells` (at most 10, with full evidence and terms) and `describe_cells`. Enforce the rule that `similarity` needs a set that came from `find_similar`.

**Acceptance criteria:**
- [x] Weighting only `flatness` orders cells by flat fraction; ties break on `cell_id`; every term is 0–1
- [x] `similarity` weight on a set not from `find_similar` returns a readable error
- [x] `describe_cells` rejects more than 10 ids and unknown ids clearly
  - Evidence fields for terrain and development are nullable: the fixture store has a cell missing each (the real store has none). A missing value scores 0 on its term.

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_ranking.py tests/test_tools.py`

**Dependencies:** Task 12

**Files likely touched:**
- `api/sitescout/ranking.py`
- `api/sitescout/store.py`
- `api/sitescout/tools.py`
- `api/tests/test_ranking.py`
- `api/tests/test_tools.py`

**Estimated scope:** Medium

## Task 14: Full store build, manifest and determinism check

**Description:** Extraction step 7. `make extract` runs every step in order, then `build.py` joins the work files into the final store layout, sorted by `cell_id`. It creates `sitescout.duckdb` views and writes `manifest.json` (revisions, years, counts, run date). A rerun must produce byte-identical Parquet.

**Acceptance criteria:**
- [x] The store matches the spec's layout table; total size is recorded
  - 97.5 MB: cells 2,676, lit blocks 21,733, fragments 22,111, regions 66, reference sites 4.
- [x] Two consecutive runs on the same revisions give identical Parquet checksums (Success criterion 2)
  - Also: every work file regenerated identically, and one DEM, VIIRS and S2 part each re-read from Hugging Face came back identical.
- [x] `manifest.json` names every source revision

**Verification:**
- [x] Command: `make extract` twice, then `shasum data/*.parquet` compared
- [x] Manual check: Manual check 1 (store sanity, 10 cells) done and recorded in the spec
  - First pass by Claude (`api/scripts/spot_check.py`); the owner confirmed it on 2026-12-10.

**Dependencies:** Task 13

**Files likely touched:**
- `api/extract/build.py`
- `Makefile`
- `SPEC.md`

**Estimated scope:** Small

## Checkpoint 4: Store complete
- [x] Success criterion 2 met
- [x] Manual check 1 recorded
- [x] Every tool tested on the fixture store
- [x] Owner reviews (PR 16 merged, 2026-12-10)
- [ ] Open Question 3 status checked before any release of `data/`

---

## Phase 4: Agent and evals

## Task 15: Agent with offline tests and Logfire tracing

**Description:** `agent.py`: the system prompt (screening-only framing, Colorado bounds, no math in the model, the cell-set workflow), `ScoutDeps`, toolset registration, `UsageLimits` and the wall-time timeout, model from `SITESCOUT_MODEL`. Instrument with Logfire. Offline tests script full runs with `FunctionModel`.

**Acceptance criteria:**
- [x] A scripted run (area → terrain → development → rank → answer) yields a valid `SiteScoutAnswer` with steps and usage collected
  - Steps come from a `StepRecorder` toolset wrapper (name, input, result count, ms, retry message); `Step` and `Usage` are in the spec's models.
- [x] `UsageLimits` stops a scripted runaway loop at 10 requests
  - Token, cost and wall-time caps too; each raises `BudgetExceeded` with its reason.
- [x] Logfire spans for the run and each tool appear locally (console exporter) with the attributes in Observability
  - Checked with `capfire` in the tests and by eye with `observability.configure(console=True)`.

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_agent_offline.py`

**Dependencies:** Checkpoint 4

**Files likely touched:**
- `api/sitescout/agent.py`
- `api/sitescout/observability.py`
- `api/tests/test_agent_offline.py`

**Estimated scope:** Medium

## Task 16: Output validator

**Description:** The Pydantic AI output validator in the spec. It checks ids came from this run, re-reads evidence from DuckDB, checks constraints from `interpretation`, matches numbers in `reasoning` to evidence, and requires the caveat. The first failure raises `ModelRetry`; the second trims the failing candidates and adds a caveat.

**Acceptance criteria:**
- [x] Each of the five failure kinds triggers `ModelRetry` with a specific reason
  - Kinds: unknown_id, evidence (including a changed score), constraint, reasoning (numbers and dates), caveat.
- [x] A second failure returns the trimmed answer with an explaining caveat, marked in the trace
- [x] A correct answer passes untouched

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_validator.py`

**Dependencies:** Task 15

**Files likely touched:**
- `api/sitescout/validator.py`
- `api/sitescout/agent.py`
- `api/tests/test_validator.py`

**Estimated scope:** Small

## Task 17: Eval suite

**Description:** Write the 24 cases in `evals/cases.yaml` by the spec's categories, using `pydantic_evals`. Every property is checked in code against the store. Add the shared checks, recall@10 by running the same filter in DuckDB, and the results file. Add `make evals MODEL=…`. Runs are tagged `eval` in Logfire. **Ask first** before the first live run, since it spends money.

**Acceptance criteria:**
- [x] 24 cases with the spec's category counts; no hand-typed expected cell ids
- [x] The scorer is tested offline against scripted good and bad answers
- [x] A live run writes `evals/results/<model>-<date>.json` with the score, cost, latencies and recall@10

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_evaluators.py`
- [x] Live (ask first): `make evals MODEL=<id>` on one candidate

**Dependencies:** Task 16

**Files likely touched:**
- `evals/cases.yaml`
- `evals/evaluators.py`
- `evals/run.py`
- `api/tests/test_evaluators.py`
- `Makefile`

**Estimated scope:** Medium

## Task 18: Model comparison, default model and the eval gate

**Description:** Check each provider's current small models, run the suite on each candidate (**ask first**; the total cost is estimated before running), record prices with the date, and propose the default (Decision 7). Add `evals.yml`: path-filtered PRs and every push to `main`, checking the committed results file offline and failing below 22 of 24 or more than 2 cases below `main`'s result. Record the token split from Logfire. *Changed 2026-12-11 (owner): no provider key or store in GitHub, so live runs stay local and CI gates their committed results (SPEC.md, Evals, CI).*

**Acceptance criteria:**
- [x] ~~At least three candidates scored~~ Haiku 5.5 scored at three thinking levels; the comparison and prices (with date) are in the spec. *Changed 2026-12-11 (owner): Claude only, so as not to fund the Gemini and OpenAI platforms for a personal project.*
- [x] The gate passes on the branch with a fresh results file for the chosen model, and is shown failing on a stale or missing one (PR 22: failed on `ec10e0d` with no results file, passed on `2b8a8fd` at 24 of 24)
- [x] Success criteria 4 and 5 met: 24 of 24, committed and gated; median $0.0018 a question, p95 14.1 s (round 7)

**Verification:**
- [x] Live: `make evals MODEL=anthropic:claude-haiku-5-5` at default, low and off thinking (Evals, Task 18 rounds 1–7)
- [x] Manual check: Manual check 2 (flagship question) recorded (2026-12-11: $0.0025, 11.8 s; the top 5 make sense, with a winter-imagery weakness noted)

**Dependencies:** Task 17

**Files likely touched:**
- `.github/workflows/evals.yml`
- `evals/results/*.json`
- `SPEC.md`
- `.env.example`

**Estimated scope:** Medium

## Checkpoint 5: Agent earns exposure
- [x] ≥ 22 of 24 on the chosen model, results committed (subject to the Open Question 3 decision on per-cell values): 24 of 24, scores only
- [x] Median cost ≤ $0.01, p95 latency ≤ 20 s: $0.0018 and 14.1 s
- [x] Owner confirms the default model (Decision 7): Claude Haiku 5.5 with thinking off (2026-12-11)

---

## Phase 5: API and deployment

## Task 19: FastAPI endpoints and `ScoutResponse`

**Description:** `api.py` with `/scout`, `/cells/{id}`, `/cells.geojson`, `/examples` and `/health`. Add `ScoutResponse` (answer, steps, usage, data, cached, trace_id), the status codes in the spec, and a 502 after one provider retry. Freeze the response contract for the web tasks.

**Acceptance criteria:**
- [x] A 9-character question gets 422; an unknown cell gets 404
- [x] `/examples` and `/cells/{id}` never call the model (the test provider fails if called)
- [x] The response for a scripted run matches the spec's example shape (checked against the JSON block in SPEC.md)

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_api.py`
- [x] Manual check: `make dev` and one live question with a local key (2026-12-11; recorded in SPEC.md, API Contract)

**Dependencies:** Checkpoint 5

**Files likely touched:**
- `api/sitescout/api.py`
- `api/sitescout/models.py`
- `api/tests/test_api.py`

**Estimated scope:** Small

## Task 20: Rate limits, access keys and the daily spend cap

**Description:** `limits.py` talks to Supabase through httpx. It enforces 5 an hour per hashed IP, 50 an hour with a valid hashed key, and the daily cap (including the key holders' separate cap), and logs every run to `scout_runs`. Add the migration. **Ask first** before creating the tables on the real Supabase project.

**Acceptance criteria:**
- [x] The 6th question in an hour from one IP gets 429 with `Retry-After`; a valid key gets through
- [x] Reaching the daily cap returns 503 `daily_cap_reached`, and the examples still work
- [x] Raw IPs and keys never reach logs or the database (tested on the stored rows and the exported spans)

**Verification:**
- [x] Tests pass: `cd api && uv run pytest tests/test_limits.py` (against a faked Supabase)
- [ ] The migration applied to the real Supabase project (ask first)

**Dependencies:** Task 19

**Files likely touched:**
- `api/sitescout/limits.py`
- `api/sitescout/api.py`
- `supabase/migrations/<timestamp>_scout_runs.sql`
- `api/tests/test_limits.py`

**Estimated scope:** Medium

## Task 21: Modal deployment and cached examples

**Description:** `deploy/modal_app.py` sets up the ASGI app (`sitescout.api:serve`), the read-only Volume holding `data/` and the one secret (which now also holds `IP_HASH_SECRET`). Check which address Modal gives the app (the socket or `X-Forwarded-For`) and set `Limits.forwarded_hops` to match, or every visitor shares one hourly limit. `make examples` regenerates the cached example answers; `make deploy` deploys. Measure cold- and warm-start latency. **Ask first** before the first deploy and the Volume upload.

**Acceptance criteria:**
- [x] Deployed `/health` reports the manifest and model
- [x] `/examples` serves stored answers with `cached: true` and no model spend (no model span in its trace)
- [x] Cold and warm latencies recorded in the spec

**Verification:**
- [x] Command: `make deploy`, then `curl` `/health` and `/examples` (2026-12-11)
- [x] Manual check: Checkpoint 6's live limit tests

**Dependencies:** Task 20

**Files likely touched:**
- `api/deploy/modal_app.py`
- `api/scripts/make_examples.py`
- `Makefile`
- `SPEC.md`

**Estimated scope:** Medium

## Checkpoint 6: Backend live
- [x] The flagship question answered by the deployed backend (2026-12-11; SPEC.md, Deployment and Spend Control)
- [x] Per-IP limit, daily cap and access key each tested live once (part of Success criterion 7)

---

## Phase 6: Web

## Task 22: Web scaffold, API client, Pinia store and formatting

**Description:** Vite + Vue 3 + TypeScript in `web/`, with ESLint and Vitest. Write `lib/api.ts` (typed from `ScoutResponse`, sends `X-Access-Key`), `lib/format.ts` (units and rounding, all metric) and `useScoutStore`. Add `make test-unit`.

**Acceptance criteria:**
- [x] The store sends `X-Access-Key` only when one is set
- [x] Formatting covers km, m, degrees, percentages, cost and seconds, with tests
- [x] `npm run lint` and `make test-unit` pass in CI

**Verification:**
- [x] Tests pass: `make test-unit`

**Dependencies:** Task 19 (can run alongside Tasks 20–21)

**Files likely touched:**
- `web/package.json`
- `web/src/lib/api.ts`
- `web/src/lib/format.ts`
- `web/src/stores/scout.ts`
- `web/src/__tests__/format.spec.ts`

**Estimated scope:** Medium

## Task 23: Map and question flow

**Description:** `HomeView` with the full-height Mapbox map (Outdoors with a satellite toggle), the faint cell grid from `/cells.geojson`, and the question box with example buttons. Running state shows the spinner with elapsed seconds. Without a Mapbox token, the map shows its "unavailable" note.

**Acceptance criteria:**
- [x] Clicking an example loads the stored answer instantly, labeled "Example answer (cached)"
- [x] A live question shows the spinner and elapsed time, then results
- [x] The page works without a Mapbox token, minus the map

**Verification:**
- [x] Tests pass: `make test-unit` (`HomeView.spec.ts`)
- [x] Manual check: `make dev` against the local backend

**Dependencies:** Task 22

**Files likely touched:**
- `web/src/views/HomeView.vue`
- `web/src/components/ScoutMap.vue`
- `web/src/components/QuestionBox.vue`
- `web/src/__tests__/HomeView.spec.ts`

**Estimated scope:** Medium

## Task 24: Interpretation, candidate list and evidence card

**Description:** The interpretation block comes above the results. Candidates are filled on the map in one sequential hue with rank numbers, and the list links both ways with the map on hover. The evidence card shows every field, term bars and "no data" for null vegetation. There is no red/amber/green and no "suitable".

**Acceptance criteria:**
- [x] The evidence card renders every `CellEvidence` field and the score terms
- [x] Hover on a list row highlights its cell and the reverse
- [x] No banned wording or traffic-light colors in these components

**Verification:**
- [x] Tests pass: `make test-unit` (`EvidenceCard.spec.ts`)

**Dependencies:** Task 23

**Files likely touched:**
- `web/src/components/Interpretation.vue`
- `web/src/components/CandidateList.vue`
- `web/src/components/EvidenceCard.vue`
- `web/src/components/ScoutMap.vue`
- `web/src/__tests__/EvidenceCard.spec.ts`

**Estimated scope:** Medium

## Task 25: Steps list, usage line, caveat, attributions and access key

**Description:** The collapsible steps list (tool, inputs, cells kept), the usage line ("$0.006 · 6.4 s · Haiku 5.5"), the always-visible caveat and attributions with license links, the "Have an access key?" field (stored in `sessionStorage`) and the owner-only trace link.

**Acceptance criteria:**
- [x] The caveat and attributions are visible on every results state, including cached examples and errors
- [x] The access key persists for the tab session only
- [x] A 429 shows the rate-limit message, and the examples stay usable

**Verification:**
- [x] Tests pass: `make test-unit` (`scoutStore.spec.ts`)

**Dependencies:** Task 24

**Files likely touched:**
- `web/src/components/StepList.vue`
- `web/src/components/Attribution.vue`
- `web/src/views/HomeView.vue`
- `web/src/__tests__/scoutStore.spec.ts`

**Estimated scope:** Small

## Task 26: End-to-end tests and Railway deployment

**Description:** Playwright tests against mocked `/examples` and `/scout`: an example loads, a question runs, a 429 is handled. Add `make test-e2e` and the CI step. Deploy the static build to Railway with `VITE_API_URL` and the URL-restricted Mapbox token, and allow the Railway origin in the backend's CORS settings (it has none yet; Task 21). **Ask first** before the first Railway deploy.

**Acceptance criteria:**
- [x] The three e2e flows in the spec pass in CI without a Mapbox token
- [x] The deployed site talks to the Modal backend; the Mapbox token works only on the deployed domain
- [x] Success criterion 8 checked on the deployed site

**Verification:**
- [x] Tests pass: `make test-e2e`
- [x] Manual check: flagship question on the deployed site

**Dependencies:** Tasks 21, 25

**Files likely touched:**
- `web/e2e/scout.spec.ts`
- `web/playwright.config.ts`
- `.github/workflows/ci.yml`
- `Makefile`

**Estimated scope:** Small

## Checkpoint 7: Product complete
- [x] Success criteria 7 and 8 met on the deployed site (2026-12-11; 7 from Checkpoint 6's live tests, 8 rechecked on the flagship example, no live question; SPEC.md, Deployment and Spend Control)
- [x] `make test` and the eval workflow pass on `main` (2026-12-11, at `6bc5963`: CI green; evals last ran on `623b234` and the gated files haven't changed since, so `make gate` passes)

---

## Phase 7: Docs and demo

## Task 27: README, architecture diagram, demo GIF and manual check 3

**Description:** The README sections in the spec: architecture diagram, 60-second demo (mp4 and GIF) recorded on the deployed site, model and cost table from `evals/results/`, evals, data and licenses, and the Limitations word for word. Do Manual check 3 (similarity) and record it.

**Acceptance criteria:**
- [x] Every README section in the spec is present; Limitations matches the spec exactly (`api/tests/test_readme.py`)
- [x] The cost table is generated from the committed results files, not typed by hand (`make readme-table`)
- [x] Manual check 3 recorded in the spec (2026-12-11, confirmed by the owner)
- [x] Demo recorded by `make demo` (the `record-demo` skill): `docs/demo.mp4`, `.gif`, `.vtt` and `demo-transcript.md` (2026-12-11)

**Verification:**
- [x] Manual check: README renders on GitHub with the diagram and GIF; all links resolve (2026-12-11, on the `claude/demo-video` branch: both images load, 17 external links answer 200, every relative link exists)

**Dependencies:** Checkpoint 7

**Files likely touched:**
- `README.md`
- `docs/architecture.svg`
- `evals/readme_table.py`, `api/tests/test_readme.py`
- `docs/demo.mp4`, `docs/demo.gif`, `docs/demo.vtt`, `docs/demo-transcript.md`
- `web/demo/record.ts`, `.claude/skills/record-demo/SKILL.md`
- `SPEC.md`

**Estimated scope:** Small

## Checkpoint 8: V1 done
- [ ] Success criteria 1–11 all met and recorded in the spec
