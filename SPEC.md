# Spec: site scout (an agent that screens Colorado land for utility-scale solar) — V1

Status: approved (2026-12-09). The proposed defaults in Decisions are accepted; Decision 9 stays open as noted there; Decision 7 was confirmed on 2026-12-11.
Working name: `sitescout`. Suggested name: **Plainsight** (the Eastern Plains are where most candidates will be, and the agent's job is to put its evidence in plain sight). Name availability is not checked.
Plan: `tasks/plan.md` · Tasks: `tasks/todo.md`

## Objective

Early-stage solar siting starts with desk screening: which land is flat, not covered in dense vegetation, and close enough to existing development that roads, load and power lines are likely nearby. Doing that by hand means pulling a DEM, a nighttime-light layer and imagery into a GIS and running the same filters each time. `sitescout` lets a person ask the question in plain English and get back a ranked list of candidate grid cells on a map, each with the numbers that put it there and a short explanation.

A Pydantic AI agent reads the question, turns it into explicit constraints, calls typed tools over a Colorado extract of ESA Φ-lab's Major TOM datasets, and returns a structured answer. Every number in the answer comes from a tool, never from the model.

`sitescout` is a screening aid. It never says a site is buildable, permitted or connectable, and every view says so.

**User:** someone doing first-pass desk screening for utility-scale solar in Colorado (an analyst, a student, a curious reader of the public demo), initially Chase.

**User stories**

1. As a user, I type a question such as "Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit utility-scale solar" and get up to 10 ranked candidate cells on a map.
2. As a user, I see how the agent read my question: the area, the slope limit, the distance to development and anything it couldn't evaluate, before I read the results.
3. As a user, I click a candidate and see its evidence: slope statistics, vegetation, nighttime-light distance, similarity to a known solar farm (when used), the imagery date, and the agent's reasoning in two or three sentences.
4. As a user, I see which tools the agent called, in order, with how many cells each one kept, so I can check the path from question to answer.
5. As a user, when I ask for something V1 can't do (interconnection capacity, land ownership, another state), I'm told so plainly, and the parts it can do still run.
6. As a demo visitor, I can run a few questions for free, see cached answers to the example questions without spending anything, and use an access key for more.

**What the project is built to show.** The engineering is the point as much as the map: typed tool use with Pydantic models at every boundary, embeddings and retrieval over precomputed vectors, an eval suite that is scored and gated in CI, Logfire tracing of every tool call and LLM span, and a per-query cost and latency budget that is enforced, not just measured. It is also a full-stack build, from a one-time data extraction to a deployed backend and a map UI. Terrain is familiar ground: Saka Wilderness computes slope and aspect from DEM tiles, and hike-met computes terrain effort.

**Cell, fragment and block (important):**

- **Cell:** one Major TOM grid point and the patch around it. The grid is spaced 10 km by default, and each Core-DEM patch is 356 × 356 pixels at 30 m (about 10.7 km on a side). A cell is the unit the agent ranks and the map draws.
- **Fragment:** one 384 × 384 pixel window (about 3.8 km at 10 m) inside a cell, the unit Core-S2RGB-SigLIP embeds. Similarity search scores fragments and reports the best fragment per cell.
- **Block:** a 1 km square used only inside the extraction, to locate lit areas more finely than a whole cell (see Definitions).

A cell is far larger than a solar farm. A good cell means "part of this 100 km² area is worth a closer look," and the UI says so.

## Modules

| Module id | Responsibility | Depends on |
|---|---|---|
| `extract` | One-time, offline: find Colorado's cells, download only the needed columns of the Major TOM datasets, compute per-cell statistics, and write the local store | — |
| `store` | Read-only access to the local store (DuckDB over Parquet): cell lookups, filters, distances, vector search | `extract` (its output files) |
| `tools` | Typed agent tools: area, terrain, vegetation, development, similarity, distance, ranking. Pure functions over `store`, with Pydantic input and output models | `store` |
| `agent` | The Pydantic AI agent: system prompt, tool registration, usage limits, the output validator, and the final answer model | `tools` |
| `evals` | 24 questions with checkable properties, a scorer, and the CI job | `agent`, `store` |
| `api` | FastAPI on Modal: `/scout`, `/cells/{id}`, `/examples`, rate limits, access keys, spend cap | `agent` |
| `web` | Vue 3 + Mapbox GL map: question box, ranked cells, evidence card, tool steps, caveats, attributions | `api` |

Build order: `extract` → `store` → `tools` → `agent` → `evals` → `api` → `web`. `evals` goes before `api` on purpose: the agent isn't exposed until it scores.

## Data Sources

Major TOM is a framework for standardizing Earth observation datasets on one grid of points, with metadata for merging datasets, not a single dataset ([org page](https://huggingface.co/Major-TOM)). V1 uses four of its datasets.

| Dataset | Used for | Size (whole dataset) | License tag on the card | Attribution required |
|---|---|---|---|---|
| [Core-DEM](https://huggingface.co/datasets/Major-TOM/Core-DEM) | Slope, aspect and elevation per cell | 973 GB, 1.84M patches | `cc-by-sa-4.0` | "Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH, provided under COPERNICUS by the European Union and ESA; all rights reserved" (from the card) |
| [Core-VIIRS-Nighttime-Light](https://huggingface.co/datasets/Major-TOM/Core-VIIRS-Nighttime-Light) | Development proxy (lit areas) | ~400 GB, 2.11M patches | `cc-by-4.0` | Earth Observation Group, Colorado School of Mines (credited on the card); exact wording to confirm |
| [Core-S2L2A](https://huggingface.co/datasets/Major-TOM/Core-S2L2A) | Vegetation (NDVI from bands B04 and B08, with `cloud_mask`) | ~23 TB, 2.25M patches | `cc-by-sa-4.0` | Copernicus Sentinel-2; exact wording to confirm |
| [Core-S2RGB-SigLIP](https://huggingface.co/datasets/Major-TOM/Core-S2RGB-SigLIP) | Similarity search ("land that looks like the area around this solar farm") | 41.3 GB on the org page, 48.8 GB on the card; 20.2M or 20.3M embeddings (the two pages differ) | `cc-by-sa-4.0` | Major TOM; exact wording to confirm |

The repository with the grid code, [ESA-PhiLab/Major-TOM](https://github.com/ESA-PhiLab/Major-TOM), is Apache-2.0.

**Other public sources, used in extraction only.** The [USGS U.S. Large-Scale Solar Photovoltaic Database](https://energy.usgs.gov/uspvdb/) (USPVDB, public domain; API accessed 2026-12-10) supplies the reference solar plants: name, center, in-service year, capacity and area for the 4 kept in `reference_sites.json` (Task 12). Census places (Task 8) and USGS NLCD 2021 land cover (Task 10) were calibration evidence only; nothing from them is in the store.

**Confirmed on the dataset pages (read 2026-12-09; nothing downloaded yet):**

- **Core-DEM** ([card](https://huggingface.co/datasets/Major-TOM/Core-DEM)):
  - Parquet shards under `images/` (for example `images/part_00390.parquet`), about 500 rows per row group, with a `metadata` subset beside the default one.
  - Columns: `grid_cell` (string, e.g. `990D_37L`), `DEM` (the original data, read as GeoTIFF bytes in the card's example), `compressed` (PNG of the data) and `thumbnail` (hillshade).
  - 356 × 356 pixels at 30 m, reprojected from EPSG:4326 to the UTM zone of each cell, resampled with bilinear interpolation. Missing pixels are −32767.
  - The source is Copernicus DEM 30, which the card lists as a **Digital Surface Model**: it includes trees and buildings (see Limitations).
  - The card's only access example reads a known shard and row group. It shows no lat/lon or bounding-box filter.
- **Core-VIIRS-Nighttime-Light** ([card](https://huggingface.co/datasets/Major-TOM/Core-VIIRS-Nighttime-Light)):
  - Annual radiance composites from the VIIRS Day/Night Band: Annual VNL V2.1 for 2016–2021 and V2.2 for 2022–2024. The variable is `median`, median annual radiance in nW/cm²/sr.
  - Patches are 1056 × 1056 pixels at 10 m on the Major TOM grid.
  - An `INDEX.parquet` with one row per patch, including `id` (e.g. `MT10_696D_231L`), `geometry`, `bbox`, `year`, `shard`, `offset`, `size`, and `admin:country`, `admin:state`, `admin:district`. The card says the index can be filtered "by bbox, country, year, etc."
- **Core-S2L2A** ([card](https://huggingface.co/datasets/Major-TOM/Core-S2L2A)):
  - Parquet shards under `images/`, about 500 rows each. One band per column: B02, B03, B04 and B08 at 10 m, the rest at 20 or 60 m, plus `cloud_mask` (10 m), `thumbnail`, `product_id` and `product_datetime`.
  - 1068 × 1068 pixels at 10 m. **Monotemporal:** one acquisition per cell, so each cell's imagery has its own date.
- **Core-S2RGB-SigLIP** ([card](https://huggingface.co/datasets/Major-TOM/Core-S2RGB-SigLIP)):
  - Columns: `unique_id`, `embedding`, `grid_cell`, `grid_row_u`, `grid_col_r`, `product_id`, `timestamp`, `centre_lat`, `centre_lon`, `geometry` (WGS84 polygon), `utm_footprint`, `utm_crs`, `pixel_bbox`.
  - The image encoder of `timm/ViT-SO400M-14-SigLIP-384` ("SigLIP-SO400M-384"). Input is Sentinel-2 L2A RGB reflectance × 2.5, clipped to 0–1, at 384 × 384 pixels with a 10% target overlap.
  - The card says the embeddings can be analyzed "together with the output of the text encoder," but shows no text-search code.
- **Grid** ([repository](https://github.com/ESA-PhiLab/Major-TOM)): the default spacing is 10 km, and a `Grid(dist)` class builds grids at other spacings.

**Inferred, not stated (checked in Task 1; see Probe Results for what held):**

- SigLIP has about 9 fragments per cell: the example `pixel_bbox` offsets are 0, 342 and 684 (a 3 × 3 layout), and 20.3M rows over 2.25M cells is about 9.
- Colorado is about 2,700 cells (about 270,000 km² over 10 km spacing). From the whole-dataset sizes, its slices are roughly 1.4 GB of DEM, under 100 MB of SigLIP embeddings, and a few GB of S2L2A if only B04, B08 and `cloud_mask` are read.
- VIIRS at 10 m is resampled. The native annual VNL product is much coarser (EOG publishes it at 15 arc-seconds, about 460 m), so 1 km blocks lose little.

**Still open after Task 1** (see Open Questions): what share-alike requires of a public demo, and the exact attribution wording.

**Task 1 is the risk-first probe,** in the place Saka Wilderness gave its first live Mapbox tile fetch: before any agent code, `api/scripts/probe_major_tom.py` lists Colorado's cells from the VIIRS index, reads one DEM patch, one S2L2A patch's B04, B08 and `cloud_mask`, one VIIRS patch and that cell's SigLIP rows, and records the answers to Open Questions 1–6 in this spec. If a format, size or license answer breaks the plan, it shows up before anything is built on it.

### Probe Results (Task 1, run 2026-12-09)

Source: `api/scripts/probe_major_tom.py` at the revisions below, probe cell `436U_896L` (nearest Limon). The script writes the full numbers to `api/tests/fixtures/recorded/probe_report.json` (git-ignored). A run takes about 2 minutes and reads about 1.4 GB, almost all of it one SigLIP embedding column.

| Dataset | Pinned revision |
|---|---|
| Core-DEM | `4786b8bf0fd94da0856ba9ccbf15e91e5a91c76d` |
| Core-VIIRS-Nighttime-Light | `af5cda33f6bab068ab7f07439917945c2da2127f` |
| Core-S2L2A | `b7612203f1c2c3918558afc67b4dffe9279900f6` |
| Core-S2RGB-SigLIP | `7bca9c6ddcdfcec5dfa6d0cdbcd5334ab2829e12` |

**Colorado's cells.** 2,676 cells have `admin:state = 'Colorado'` in the VIIRS index (2,680 rows; 4 cells appear in two years). Every one joins to Core-DEM, Core-S2L2A and SigLIP. By comparison, 2,666 DEM cell centers fall inside the state's bounding box. The two sets differ only at the borders; Accepted Change 4 sets the rule.

**Locating rows (no bulk download needed):**

- **Core-DEM and Core-S2L2A** each have a `metadata.parquet` (62 MB and 173 MB) that maps `grid_cell` to `parquet_url` and `parquet_row`. Their shards hold one row per row group, so one patch is one row-group read of only the needed columns. Colorado sits in 50 DEM shards and 52 S2L2A shards.
- **VIIRS** patches are GeoTIFFs stored uncompressed inside per-year zip files (up to 4.5 GB each). `INDEX.parquet`'s `offset` points straight at the TIFF bytes and `size` is its length, so one patch is one HTTP range read (150–300 KB).
- **SigLIP** file names follow S2L2A shard numbers (`part_03001-03100.parquet` covers S2 shards 3001–3100). Colorado is in two files. Each file is one row group with no page index, so the embedding column is read whole: about 0.92 GB per file.

**Colorado extraction size** (exact, from Parquet footers): DEM 1.29 GB; S2L2A B04, B08 and `cloud_mask` 11.0 GB (the spec estimated "a few GB"); VIIRS 0.56 GB; SigLIP 2.0 GB. About 15 GB in all, read once.

**Formats:**

- **DEM:** single-band float32 GeoTIFF, 356 × 356 at 30 m, in the cell's UTM zone (EPSG:326xx; the probe cell is EPSG:32613). Nodata is −32767 and is set in the file. It opens directly in rasterio. The probe cell's elevations run 1,617–1,750 m (median 1,692 m), consistent with Limon's published elevation of about 1,640 m.
- **S2L2A:** each band is a single-band uint16 GeoTIFF in the cell's UTM zone; B04 and B08 are 1068 × 1068 at 10 m. `cloud_mask` is a GeoTIFF of the same grid where 0 is clear. **The DN offset depends on the processing baseline in `product_id`:** baselines 04.00–05.09 carry the +1000 BOA offset (darkest pixels never below about 1,020 DN). Baselines 02.xx and Major TOM's reprocessed `N9999` products carry none (darkest pixels down to 1 and 250 DN respectively). Rule: reflectance = (DN − 1000) / 10000 when 400 ≤ baseline < 9999, else DN / 10000. Applied that way, the probe cell's NDVI over clear pixels runs −0.52 to 0.94 (median 0.36).
- **S2L2A quality:** of Colorado's 2,683 products, 31 are empty (all-zero bands). The metadata `nodata` column flags them as 1.0, so they're found without reading pixels. 104 are more than half cloud. 7 cells have two products, so the extraction can choose the better one from metadata. Task 10 found that metadata isn't always right: for 2 cells it lists a product the shard row doesn't hold (part_03132 repeats 440U_877L's January 2019 product where metadata says April). The extraction uses the product it read, dates it from the product id, and notes the cell.
- **S2L2A season:** imagery dates span 2016–2023, and 24% of Colorado's products are from December to February (see Changes Accepted at Checkpoint 1).
- **VIIRS:** single-band float32 GeoTIFF, 1056 × 1056 at 10 m in UTM, with no nodata value. The probe cell's radiance runs 0.22–136 nW/cm²/sr (median 0.32), with Limon the bright spot.
- **VIIRS years:** each cell has **one** annual composite, from a single year between 2016 and 2023: 2016 (55 cells), 2018 (87), 2019 (562), 2020 (554), 2021 (467), 2022 (541), 2023 (414). No Colorado cell has 2024 (see Changes Accepted at Checkpoint 1).
- **SigLIP:** 1,152-dimension float32 embeddings, not L2-normalized (norms about 19–20). There are 9 fragments per cell in a 3 × 3 layout (`pixel_bbox` offsets 0, 342, 684); 3 of the 1,455 Colorado cells in the probed file have 36. Every cell has a single date, and the probe cell's SigLIP timestamp matches its S2L2A product, so similarity and vegetation share one imagery date. Colorado's matrix is about 24,100 × 1,152 float32, about 111 MB, under Decision 4's 150 MB estimate. **Task 11 found three defects, and the extraction handles each:** (1) 7 cells repeat their 9 windows four times; one row per window is kept. (2) 440U_877L's copies hold two different vectors under one date, one probably from the April 2019 image that S2L2A's metadata lists but its shard doesn't hold. There's no telling which matches the January image the evidence card shows, so the cell's windows are dropped. (3) 1,724 fragments in 197 cells share one identical vector, and 245 in 33 cells (mostly empty products) share another, whatever the cell's imagery shows. 189 cells have all 9 windows on the first. The S2L2A bands of those cells look normal, and no processing baseline explains it, so the fault is in the embedding step. Fragments whose vector is found in 3 or more cells are dropped (`SHARED_VECTOR_MIN_CELLS`). **Result:** 22,111 fragments over 2,463 cells, a 101.9 MB float32 matrix; 213 cells (8%) have no similarity data. Each kept cell's SigLIP product is the same one its vegetation came from.

**Counties (`admin:district`).** It holds county names. 63 of Colorado's 64 counties appear; Broomfield (the smallest) contains no cell center. 6 border cells carry Wyoming counties (Laramie 3, Carbon 2, Sweetwater 1).

**Licenses as stated on the cards.** DEM, S2L2A and SigLIP are tagged `cc-by-sa-4.0`, VIIRS `cc-by-4.0`. The DEM card adds the Copernicus WorldDEM-30 notice ending "all rights reserved". None of the cards says how share-alike applies to derived statistics, so Open Question 3 stays open.

### Changes Accepted at Checkpoint 1 (2026-12-09)

The probe found four things that changed the spec. The owner accepted all four as proposed, and they are applied in Extraction, Definitions, the core models, the API example, Frontend Behavior, Manual checks, Limitations and Decision 3.

1. **Nighttime light is not one 2024 layer.** Each cell has its own year (2016–2023, mostly 2019–2023). *Accepted:* use each cell's composite (the later one where there are two). Add `viirs_year` to the store and to `DevelopmentEvidence`, and replace `ScoutResponse.data.viirs_year` with the year range. Calibrate `LIT_MIN_RADIANCE` (Task 8) across years. Reword the Limitations line to "an annual median from one year between 2016 and 2023, which varies by cell". Open Question 11 falls away. *Alternative:* fetch EOG's annual VNL 2024 directly. That is outside Major TOM, needs registration and adds a dataset (an ask-first change), so it stays deferred unless chosen.
2. **A quarter of the imagery is winter.** 24% of products are December–February, when snow lowers NDVI and changes how a cell looks to SigLIP. *Accepted:* keep the values, add `imagery_season` ("winter" for December–February) to `VegetationEvidence` and `SimilarityEvidence`, show it on the evidence card, and have `filter_vegetation` count winter cells in its summary so the agent can say so. Manual check 1 includes at least two winter cells.
3. **S2L2A is 11 GB for Colorado, not a few GB.** Decision 3 still holds: it is a one-time read of only three columns. *Accepted:* run the S2 step as a Modal function or locally overnight, resumable (plan Architecture Decision 4). Choose the product per cell from metadata (lowest `nodata`, then lowest `cloud_cover`). Treat empty products as null vegetation.
4. **Which cells, and their counties.** *Accepted:* Colorado's cells are exactly those with `admin:state = 'Colorado'` (2,676), and Extraction step 1 drops its bounding-box alternative. Take `county` from `admin:district`, except the 6 border cells labeled with Wyoming counties, which get their Colorado county from US Census county outlines (public domain). *Corrected in Task 5:* all 6 centers lie 0.2 to 0.5 km north of the 41° N line, so no Colorado county contains them; each takes the Colorado county holding most of its footprint (3 Weld, 2 Jackson, 1 Moffat). Broomfield stays out of `regions.json`, since no cell is in it. `regions.json` then has 63 counties.

## Extraction and the Local Store

The full datasets are terabytes, and nothing at request time touches Hugging Face. A one-time extraction (`make extract`, run locally or as a Modal function) writes a small store that ships with the backend.

**Steps**

1. **Colorado's cells.** Read VIIRS `INDEX.parquet` and keep the cells whose `admin:state` is Colorado (2,676), with no bounding-box alternative. Normalize ids to `cell_id` by removing the `MT10_` prefix (Open Question 1). The result is `cells.parquet`: one row per cell with `cell_id`, center lat/lon (from DEM `metadata.parquet`), footprint polygon, and `county`. `county` comes from `admin:district`, except the 6 border cells labeled with Wyoming counties (Laramie, Carbon, Sweetwater), which take the Colorado county containing their center from US Census county outlines (public domain), using `geo.py`'s point-in-polygon.
2. **Terrain.** For each cell, read its `DEM` GeoTIFF, mask −32767, and compute slope and aspect per pixel with Horn's 3 × 3 method in the cell's UTM grid (30 m pixels, so no geodesic correction). Store the statistics in Definitions, not the raster.
3. **Development.** For each cell, read its VIIRS annual composite (one year between 2016 and 2023; where a cell has two, the later one) with one range read into the year's zip, average to 1 km blocks, and store each cell's radiance statistics and `viirs_year`, plus every block at or above `LIT_MIN_RADIANCE` in `lit_blocks.parquet` (block center lat/lon, radiance and year).
4. **Vegetation.** For each cell, choose its S2L2A product from `metadata.parquet` (lowest `nodata`, then lowest `cloud_cover`, for the 7 cells with two). A product whose metadata `nodata` is 0.99 or more is empty and gives null vegetation without being read. Otherwise read B04, B08 and `cloud_mask`, convert DN to reflectance with the per-baseline offset rule (Probe Results), compute NDVI over clear pixels, and store the statistics with `product_datetime`, season and the clear-pixel fraction. This step reads about 11 GB, so it runs resumably, as a Modal function or locally overnight.
5. **Embeddings.** Copy Colorado's SigLIP rows (`unique_id`, `cell_id`, `embedding`, `pixel_bbox`, fragment center, `timestamp`, `product_id`) to `embeddings.parquet`, L2-normalized.
6. **Reference sites.** Build `reference_sites.json` from the USGS U.S. Large-Scale Solar Photovoltaic Database (USPVDB; Open Question 8): ground-mounted PV plants of at least 0.6 km², each placed in the fragment window where its center is most central. A plant is kept only if that fragment was imaged in a later year than the plant went into service and a visual check of the fragment shows panels dominating it (`VISUAL_CHECK` in `api/extract/reference_sites.py`; an unchecked plant stops the build).
7. **Build the store** (`api/extract/build.py`): join the work files into `cells.parquet` (one schema, `CELLS_SCHEMA`, shared with the fixture store), sort every Parquet file, write `sitescout.duckdb` with views over them, and write `manifest.json`: source dataset revisions (Hugging Face commit hashes), the other sources, the thresholds baked into the values, years, row counts, each Parquet file's size and SHA-256, the total size and the run date. The build stops if any step's cells differ from `cells.parquet`, if an id in `regions.json`, `lit_blocks`, `embeddings` or `reference_sites.json` points at nothing, or if a step's source record names a revision (or an applied threshold) other than the current one. `make extract` runs steps 1–7 in order; finished parts are reused, so a rerun takes minutes.

**Store layout** (`data/`, 97.5 MB as built in Task 14, 96 MB of it embeddings; the Parquet files are a release artifact, not committed to git):

| File | Rows | Contents |
|---|---|---|
| `cells.parquet` | 2,676 | `cell_id`, `lat`, `lon`, `footprint` (WKB), `county`, terrain, development and vegetation statistics |
| `lit_blocks.parquet` | 21,733 | `cell_id`, `lat`, `lon`, `radiance`, `year` for 1 km blocks at or above `LIT_MIN_RADIANCE` |
| `embeddings.parquet` | 22,111 | one row per usable SigLIP fragment (213 cells have none; see Probe Results) |
| `reference_sites.json` | 4 | known solar plants with coordinates, in-service year, capacity and their fragment |
| `regions.json` | 66 | named areas: 63 of Colorado's 64 counties (Broomfield contains no cell center) and a few presets ("eastern Colorado," "San Luis Valley," "Western Slope"), each a list of `cell_id`s, with the rule that built it |
| `sitescout.duckdb` | — | views over the three Parquet files by relative path, for ad-hoc queries run from `data/`. The backend reads the Parquet files directly and searches vectors with a numpy matrix (Decision 4) |
| `manifest.json` | — | source revisions, other sources, baked-in thresholds, years, counts, file sizes and SHA-256, extraction date |

A rerun of `make extract` on the same revisions produces byte-identical Parquet (sorted by `cell_id`), so the store can be checked into a release and diffed. *Checked in Task 14:* two consecutive runs gave the same SHA-256 for all three Parquet files, every work file regenerated byte-identically, and one finished part each of the DEM, VIIRS and S2 steps, deleted and re-read from Hugging Face, came back identical.

## Definitions

All computed in `extract` or in `tools`. The model never computes a number.

- **Slope statistics per cell** (over valid pixels): `slope_mean_deg`, `slope_p90_deg`, `flat_fraction` (share of pixels at or under `FLAT_MAX_DEG`, 5°), `south_fraction` (share of pixels with slope ≥ 2° and aspect 135–225°), `elevation_mean_m`, `valid_fraction`.
- **"Flat"** in a question maps to `slope_p90_deg ≤ FLAT_MAX_DEG` and `flat_fraction ≥ 0.6` unless the user gives a number. 5° is `sitescout`'s default for screening, not an engineering standard; the agent states the threshold it used.
- **Radiance statistics per cell:** `radiance_mean`, `radiance_p95` (nW/cm²/sr, from the cell's annual `median` composite), `viirs_year` (the composite's year, 2016–2023), `lit_fraction` (share of 1 km blocks at or above `LIT_MIN_RADIANCE`).
- **Lit block:** a 1 km block whose mean radiance is at or above `LIT_MIN_RADIANCE`. The value is set in Task 8 so that Colorado's incorporated towns over about 1,000 people show as lit and open rangeland does not. It is calibrated across cells from all years present (2016–2023), and recorded with its evidence in `thresholds.py`.
- **Distance to development:** the haversine distance from a cell's center to the nearest lit block center in any cell, `dev_distance_km`. A cell containing a lit block has its own distance (the nearest block, possibly under 1 km), not zero.
- **NDVI statistics per cell** (clear pixels only): `ndvi_median`, `dense_veg_fraction` (share of clear pixels with NDVI ≥ `DENSE_VEG_NDVI`, 0.4, calibrated in Task 10 against USGS NLCD 2021 land cover), `clear_fraction`, `imagery_date`, `imagery_season` (meteorological; December–February is winter). A cell with `clear_fraction` under 0.5, or whose product is empty, has null vegetation values. Winter values are kept, not nulled: snow lowers NDVI, so the season travels with every value and the agent mentions it when a candidate's imagery is winter.
- **Snow risk:** `snow_risk` is true for winter imagery anywhere and for November–May imagery over a cell whose mean elevation is at or above 2,700 m (`SNOW_RISK_MIN_ELEVATION_M`). Task 10 found that above 2,700 m, 118 of 134 cells imaged in March–May read as unforested, against 17 of 112 imaged in June–August. Like winter values, these are kept, and the agent says so when a candidate carries snow risk.
- **"Unforested":** `dense_veg_fraction ≤ 0.2`. NDVI can't separate forest from irrigated cropland or a green pasture, so the agent words this as "little dense vegetation," never "no forest."
- **Similarity:** cosine similarity between L2-normalized SigLIP embeddings. A cell's score is its best fragment's score against the reference, and the fragment is returned as evidence. A `cell_id` reference uses the cell's most central fragment; a lat/lon reference uses the fragment whose center is nearest, and must be within 2.72 km of it (`FRAGMENT_REACH_KM`, half a window's diagonal). Scores bunch between about 0.9 and 1.0 (the median best match from another cell is 0.97), so they rank cells against each other and mean nothing on their own. A set from `find_similar` carries each cell's score and fragment, and sets filtered from it keep them. SigLIP embeds the whole 3.84 km window, so similarity follows the landscape, not one feature: from each of the 4 reference plants, none of the next 9 matches holds a USPVDB plant (Task 12). The agent words a site search as "land like the area around `<site>`", never "land with solar panels".
- **Distance between cells:** haversine between cell centers, in km.
- **In a bounding box:** a cell is in a box when its center is. A box edge on one of Colorado's bounds reaches `STATE_LINE_TOLERANCE_DEG` (0.01°) past it, because six border cells have centers just north of 41° N (Task 5), outside the `Lat` type. Owner decision, 2026-12-10.
- **Rank score** (deterministic, in `rank_cells`; pure code in `ranking.py`): the weighted mean (Σ weight × term ÷ Σ weight, so 0–1) of terms the agent picks from a fixed list, with weights the agent sets (0–1, at least one non-zero). Each term reads one field and is scaled min–max across the cells being ranked: `flatness` from `flat_fraction`, `low_vegetation` from `dense_veg_fraction` (lower is better), `near_development` from `dev_distance_km` (lower is better), `south_facing` from `south_fraction`, `similarity` from the `find_similar` score. A cell missing the field scores 0 on that term; when every cell has the same value, all score 1. Only terms with a weight above 0 are returned. Scores and terms are rounded to 4 decimals, and equal scores go in `cell_id` order. After filters the cells are already alike, so scores bunch near 1: Task 13's eastern Colorado run (terrain, vegetation and 10 km filters, 362 cells) put its top 10 between 0.977 and 0.999. The score is shown with its terms, never as a probability. The `similarity` term needs a set that came out of `find_similar` (directly or through later filters); on any other set, `rank_cells` returns an error the agent can read.

Every threshold above lives in `api/sitescout/thresholds.py` with a comment citing where it came from. Changing one is a spec change.

## Agent and Tools

**Cell sets by reference.** Colorado has about 2,700 cells. Passing cell lists through the model would cost tokens and invite invented ids, so tools hand back a **cell set id** and a summary, and keep the cells server-side in the run's state (`RunContext.deps`). Only `rank_cells` and `describe_cells` return cell details, and they cap at 10 cells.

**Flow for a typical question:** `resolve_area` → `filter_terrain` → `filter_vegetation` → `filter_development` → optionally `find_similar` → `rank_cells` → final answer. The agent may call them in any order and skip any.

**Places outside Colorado.** The `Lat`/`Lon` bounds stay strict: a tool never receives a point outside Colorado. The system prompt says V1 covers Colorado only, so for an out-of-state place the agent should call no tools and answer with zero candidates, a summary saying V1 covers Colorado only, and the place under `not_evaluated`. If it does pass an out-of-state point, Pydantic AI returns the validation error to the model as a retry, The error only gives the bound that was crossed (for example "less than or equal to 41"), so the system prompt lists Colorado's bounds, letting the model connect the two and explain the refusal. Either way the request ends in a normal 200 answer, never a 4xx or 5xx. The "Outside scope" eval case checks the answer, not which path led there.

| Tool | Input model | Output model | Notes |
|---|---|---|---|
| `resolve_area` | `AreaQuery` | `CellSetSummary` | A county, a preset region, a bounding box, or "all of Colorado." No geocoding service in V1 (Decision 5). |
| `filter_terrain` | `TerrainFilter` | `CellSetSummary` | Max slope (p90), min flat fraction, optional south-facing minimum |
| `filter_vegetation` | `VegetationFilter` | `CellSetSummary` | Max dense-vegetation fraction. Cells with null NDVI are dropped and counted in `dropped_no_data`. `stats` includes `winter_imagery_cells`, the kept cells whose imagery is from December–February, and `snow_risk_cells`, the kept cells with `snow_risk`. |
| `filter_development` | `DevelopmentFilter` | `CellSetSummary` | Max (and optional min) `dev_distance_km` |
| `find_similar` | `SimilarityQuery` | `SimilarityResult` | Reference is a known site from `reference_sites.json`, a `cell_id`, or a lat/lon. Text queries are a stretch goal (below). |
| `measure_distance` | `DistanceQuery` | `DistanceResult` | Between two cells, or a cell and a lat/lon |
| `describe_cells` | `CellIds` | `list[CellEvidence]` | Up to 10 cells, full evidence |
| `rank_cells` | `RankRequest` | `RankResult` | Deterministic score; returns at most 10 with evidence |

**Similarity search, and the text-query stretch goal.** Image-to-image search is in V1: a reference fragment's embedding against every fragment in the current cell set, in DuckDB or numpy (about 25,000 vectors). Text queries ("a field of solar panels") need SigLIP's text encoder to produce vectors in the same space as the dataset's image vectors. That holds only if the dataset used the stock checkpoint and the stock image preprocessing apart from the stated ×2.5 scaling. **Check before building:** embed one Colorado fragment's RGB with the same checkpoint and the card's preprocessing, and compare with the stored vector (cosine ≥ 0.99 passes). The full SO400M model is large, so loading it on Modal adds cold-start time and memory; record both. Until both checks pass, text search stays out, and the agent is told it doesn't exist.

**Core models** (`api/sitescout/models.py`, Pydantic v2; every tool input and output is one of these):

```python
from typing import Annotated, Any, Literal
from pydantic import BaseModel, Field, model_validator

CellId = Annotated[str, Field(pattern=r"^\d+[UD]_\d+[LR]$")]  # normalized form; confirmed in Task 1
Season = Literal["winter", "spring", "summer", "autumn"]       # meteorological: Dec–Feb is winter
Lat = Annotated[float, Field(ge=37.0, le=41.0)]                # V1 is Colorado only
Lon = Annotated[float, Field(ge=-109.05, le=-102.05)]

class BBox(BaseModel):
    min_lon: Lon
    min_lat: Lat
    max_lon: Lon
    max_lat: Lat

class AreaQuery(BaseModel):
    kind: Literal["region", "county", "bbox", "colorado"]
    name: str | None = None          # region or county name, matched against regions.json
    bbox: BBox | None = None

class CellSetSummary(BaseModel):
    cell_set_id: str
    count: int
    parent_id: str | None            # the set this one was filtered from
    dropped_no_data: int = 0
    applied: str                     # e.g. "slope_p90_deg <= 5.0 and flat_fraction >= 0.6"
    stats: dict[str, float]          # min/median/max of the filtered field, for the agent's reasoning

class TerrainFilter(BaseModel):
    cell_set_id: str
    max_slope_p90_deg: float = Field(5.0, gt=0, le=45)
    min_flat_fraction: float = Field(0.6, ge=0, le=1)
    min_south_fraction: float | None = Field(None, ge=0, le=1)

class VegetationFilter(BaseModel):
    cell_set_id: str
    max_dense_veg_fraction: float = Field(0.2, ge=0, le=1)

class DevelopmentFilter(BaseModel):
    cell_set_id: str
    max_distance_km: float = Field(gt=0, le=100)
    min_distance_km: float = Field(0, ge=0)

class SimilarityQuery(BaseModel):
    cell_set_id: str
    reference_site: str | None = None   # a name in reference_sites.json
    reference_cell: CellId | None = None
    reference_point: tuple[Lon, Lat] | None = None
    top_k: int = Field(10, ge=1, le=50)

    @model_validator(mode="after")
    def one_reference(self) -> "SimilarityQuery":
        given = [r for r in (self.reference_site, self.reference_cell, self.reference_point) if r is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of reference_site, reference_cell or reference_point")
        return self

class SimilarCell(BaseModel):
    cell_id: CellId
    score: float                       # cosine, -1..1, of the cell's best fragment
    fragment_id: str
    fragment_imagery_date: str

class SimilarityResult(BaseModel):
    cell_set_id: str                   # a new set holding the top_k cells, so rank_cells can use it
    reference: str                     # the site name, cell id or "lat, lon" that was searched for
    reference_fragment_id: str
    reference_imagery_date: str
    searched: int                      # fragments scored
    cells: list[SimilarCell]           # best first, at most top_k

class DistanceQuery(BaseModel):
    from_cell: CellId
    to_cell: CellId | None = None
    to_point: tuple[Lon, Lat] | None = None

    @model_validator(mode="after")
    def one_target(self) -> "DistanceQuery":
        if (self.to_cell is None) == (self.to_point is None):
            raise ValueError("give exactly one of to_cell or to_point")
        return self

class DistanceResult(BaseModel):
    from_cell: CellId
    to: str                            # the cell id or "lat, lon"
    distance_km: float                 # haversine between cell centers (or center and point)

class CellIds(BaseModel):
    cell_ids: list[CellId] = Field(min_length=1, max_length=10)

# A value is None where the cell has no data for it (the cell's terrain or VIIRS patch was unusable).
class TerrainEvidence(BaseModel):
    slope_mean_deg: float | None
    slope_p90_deg: float | None
    flat_fraction: float | None
    south_fraction: float | None
    elevation_mean_m: float | None

class DevelopmentEvidence(BaseModel):
    dev_distance_km: float | None
    radiance_mean: float | None        # nW/cm²/sr, VIIRS annual median for viirs_year
    lit_fraction: float | None
    viirs_year: int                    # 2016–2023; each cell has one year (Task 1)

class VegetationEvidence(BaseModel):
    ndvi_median: float | None
    dense_veg_fraction: float | None
    clear_fraction: float
    imagery_date: str                  # ISO date of the Sentinel-2 acquisition
    imagery_season: Season             # 24% of Colorado's images are winter (Task 1)
    snow_risk: bool                    # winter imagery, or November–May imagery at or above 2,700 m (Task 10)

class SimilarityEvidence(BaseModel):
    reference: str
    score: float                       # cosine, -1..1
    fragment_id: str
    fragment_imagery_date: str
    fragment_imagery_season: Season

class CellEvidence(BaseModel):
    cell_id: CellId
    lat: float
    lon: float
    county: str | None
    terrain: TerrainEvidence
    development: DevelopmentEvidence
    vegetation: VegetationEvidence
    similarity: SimilarityEvidence | None = None

RankTerm = Literal["flatness", "low_vegetation", "near_development", "south_facing", "similarity"]

class RankRequest(BaseModel):
    cell_set_id: str
    weights: dict[RankTerm, Annotated[float, Field(ge=0, le=1)]]
    limit: int = Field(10, ge=1, le=10)

    @model_validator(mode="after")
    def some_weight(self) -> "RankRequest":
        if not any(w > 0 for w in self.weights.values()):
            raise ValueError("at least one weight must be above 0")
        return self

class RankedCell(BaseModel):
    rank: int
    score: float
    terms: dict[RankTerm, float]       # each term's 0–1 value before weighting
    evidence: CellEvidence

class RankResult(BaseModel):
    cell_set_id: str
    ranked_from: int                   # how many cells were scored
    cells: list[RankedCell]

# The agent's output type: what the model writes. It names cells; it never copies their numbers.

class Interpretation(BaseModel):
    area: str                          # e.g. "eastern Colorado preset (19 counties)"
    constraints: list[str]             # e.g. ["slope p90 <= 5.0°", "dev distance <= 10 km"]
    not_evaluated: list[str]           # e.g. ["grid interconnection capacity: not in V1 data"]

class CandidatePick(BaseModel):
    cell_id: CellId                    # a cell rank_cells or describe_cells returned in this run
    reasoning: str = Field(max_length=400)   # the model's words; numbers in it must match evidence

class AgentAnswer(BaseModel):
    interpretation: Interpretation
    candidates: list[CandidatePick] = Field(max_length=10)
    summary: str = Field(max_length=600)
    caveats: list[str]                 # always includes the screening-only caveat

# The run's answer: the server attaches each pick's rank, score and evidence from the tools' results

class Candidate(BaseModel):
    rank: int                          # 1 = best; by rank score, then cell_id
    cell_id: CellId
    score: float | None                # the rank_cells score; None for a cell only describe_cells returned
    terms: dict[RankTerm, float] = {}  # the score's 0-1 terms from rank_cells; empty when there's no score
    reasoning: str = Field(max_length=400)
    evidence: CellEvidence

class SiteScoutAnswer(BaseModel):
    interpretation: Interpretation
    candidates: list[Candidate] = Field(max_length=10)
    summary: str = Field(max_length=600)
    caveats: list[str]                 # always includes the screening-only caveat

# What a run adds around the answer; Task 19's ScoutResponse wraps them

class Step(BaseModel):
    tool: str
    input: dict[str, Any]              # the tool's arguments as the model sent them
    result_count: int | None           # cells in the new set or cells returned; None for a retried call or a distance
    ms: int
    error: str | None = None           # the retry message the model got back, if the call failed

class Usage(BaseModel):
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None             # None when the model has no published price
    latency_ms: int
```

The API wraps `SiteScoutAnswer` in a `ScoutResponse` that adds what the model doesn't write: `steps` (each tool call's name, input, result count and milliseconds), `usage` (model, requests, input and output tokens, cost in USD, latency), `data` (the manifest's revisions and years) and `cached` (true for a stored example answer).

**The model names cells; the server fills in their numbers** (changed in Task 18). The agent's output type is `AgentAnswer`: for each candidate, only a `cell_id` and the reasoning. `run_scout` then builds the `SiteScoutAnswer`. Each candidate's `evidence` is re-read from the store, with similarity taken from the tool's result, and its `score` is the one `rank_cells` gave. Candidates are ordered by that score, highest first, then by `cell_id`, with cells only `describe_cells` returned after them in the model's order. A rank is the position in that order. *Why:* the first live run (Evals) spent most of each answer copying evidence back out, about 1,500 of 1,900 output tokens for ten candidates, plus about 1,000 input tokens of schema in every request. Copying was also the one place the model wrote numbers that the validator then had to compare.

**Output validator.** Before an answer is returned, a Pydantic AI output validator checks it against the run's state and the store:

- every `cell_id` came out of `rank_cells` or `describe_cells` in this run;
- each candidate meets the constraints listed in `interpretation`;
- every number in `reasoning` appears in that candidate's evidence (within rounding);
- `caveats` includes the screening-only caveat;
- no banned wording in the summary, the interpretation or any reasoning: "buildable", "permitted", "connectable", "guaranteed", "engineering-grade", or "suitable"/"suitability" in a sentence without "candidate". Negated uses count too ("not a measure of suitability");
- when the question names a US state other than Colorado ("Cheyenne, Wyoming", "Cheyenne, WY"), the answer has no candidates, even for a Colorado place with the same name.

A failure raises `ModelRetry` once with the reason. A second failure returns the answer with the failing candidates removed (all of them for another state), sentences with banned wording dropped, and a caveat naming why, and the trace marks it.

*Added in Task 18 (owner, 2026-12-11):* the wording and out-of-state checks. Both failed again and again in the eval rounds while only the prompt asked for them (Evals, rounds 3–6). The run's deps carry the question for the state check. A state name followed by a place word (border, line, springs, city, river, creek, heights, valley, pass, peak, lake, mountain, gulch, county, basin, park) doesn't count, nor do Washington and Arkansas, because Colorado has Washington County, the Arkansas River, Idaho Springs, Ohio City, Missouri Heights and the Michigan and Florida rivers. Two-letter state codes count only after a comma.

*How the checks read (Task 16, `api/sitescout/validator.py`):*

- **Ids and evidence:** `rank_cells` and `describe_cells` record on the run's deps every cell they returned, with its evidence and rank score. A candidate must be one of those. The checks below read the evidence the server attaches: the store's values, re-read through `store.cell_rows`, with similarity from the tool's result. (Until Task 18 the model copied evidence and scores, and the validator compared them with the store; now it can't get them wrong.)
- **Constraints:** each clause of `interpretation.constraints` that names a known field, an operator and a number is checked against the stored evidence. A clause can be split on "and", ";" or ",".
  - Fields: slope p90, flat fraction, south fraction, dense vegetation, distance to development or lit area, by name or by column.
  - Operators: `<=`, `≥`, "under", "within", "at least" and the like.
  - Other clauses, such as the area or a similarity search, aren't checked. The prompt asks for the tools' applied form, for example `slope_p90_deg <= 5.0`.
- **Numbers in reasoning:** each number must equal an evidence value at the precision it's written; "94%" matches 0.94. Cell ids are skipped, and an ISO date must be one of the evidence's dates. The candidate's rank and score, the constraint values, and the 5° that defines flat fraction also count, so the example reasoning above passes.
- **The retry and the trim:** the agent allows two output retries, the validator's one plus one for an answer that doesn't fit the schema. A trimmed answer keeps the remaining candidates' ranks. The trim is marked on the `scout run` span (`validator_trimmed`, the removed ids) and logged as a warning with the reasons.

## Model and Cost

- **Default model:** a small, cheap model with reliable tool calling. Candidates: Claude Haiku 5.5 (`claude-haiku-5-5`), a Gemini Flash model, or an OpenAI mini model, all supported by Pydantic AI. Check each provider's current model list again when Task 18 starts, since small models are replaced often. Task 18 runs the eval suite on each and picks the cheapest one that scores at least 22 of 24. Prices are read from each provider's page on that day and recorded in this spec with the date. *Changed 2026-12-11 (owner): only Claude models are compared. sitescout is a personal project, and running the suite on Gemini and OpenAI would mean funding those platforms; the comparison is Haiku 5.5 at three thinking levels instead (Evals, Task 18 rounds). Comparing other providers is deferred (Out of Scope).*
- **Prices (read 2026-12-11 from [Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing), USD per million tokens):**

  | Model | Input | Cache write (5 min) | Cache read | Output |
  |---|---|---|---|---|
  | Claude Haiku 5.5 (prompts up to 100K tokens) | $0.10 | $0.125 | $0.01 | $0.50 |
  | Claude Sonnet 5.5 (for reference, not scored) | $2.00 | $2.50 | $0.10 | $10.00 |

  A Haiku 5.5 prompt over 100K tokens costs five times as much; the 80,000-token cap keeps every sitescout request under that line. Gemini and OpenAI prices aren't recorded, since those models aren't run.
- **Default model (confirmed by the owner at Checkpoint 5, 2026-12-11):** Claude Haiku 5.5 with thinking `off` (`SITESCOUT_MODEL=anthropic:claude-haiku-5-5`, `SITESCOUT_THINKING=off`). With the validator's wording and out-of-state checks it scored 24 of 24 (round 7), at a median of $0.0018 a question (at most $0.0031) and p95 latency of 14.1 s, against $0.01 and 20 s targets. Before those checks it scored 21–22 of 24 across five full runs. Thinking off beat the default (medium) by 2 cases and 4–10 s of p95 in the same round, and low thinking scored worst.
- **The model is configuration** (`SITESCOUT_MODEL`), so the eval job can run any candidate and the README can report the comparison. So is its thinking level (`SITESCOUT_THINKING`: `off`, `minimal`, `low`, `medium` or `high`, passed as Pydantic AI's provider-neutral `thinking` setting; unset keeps the model's default). Haiku 5.5 thinks at medium effort by default, which costs time on every request, so Task 18 scores each candidate at more than one level.
- **Prompt caching** is on for every run (Pydantic AI's provider-neutral `cache` setting): every request resends the instructions, the tool schemas and the history so far, and cache reads cost about a tenth of fresh input. Pydantic AI counts cached tokens in `total_tokens`, so caching lowers cost and time to first token but not the token count the cap sees.
- **Per-query budget** (enforced with Pydantic AI `UsageLimits` and a timeout):

  | Limit | Target (median) | Hard cap (run stops) |
  |---|---|---|
  | Model requests | 6 | 10 |
  | Total tokens | 45,000 | 80,000 |
  | Cost | $0.01 | $0.03 |
  | Wall time | 8 s | 25 s |

  *Tokens raised in Task 18 (owner, 2026-12-10), from 15,000 and 40,000:* a full flow takes 6 requests, each resends about 6,000 tokens of instructions and tool schemas, and Pydantic AI counts cached tokens toward the cap (Evals, Task 18 round 1). The cost and request caps stay the guards against spend and runaway loops.

  A run that hits a hard cap returns 503 with `budget_exceeded`, is traced, and counts toward the daily spend. *Built in Task 15:* `agent.run_scout` passes `UsageLimits(request_limit, total_tokens_limit, cost_limit)` from `thresholds.py` and wraps the run in an `asyncio` timeout; a stop raises `BudgetExceeded` with its reason (`requests`, `tokens`, `cost` or `wall_time`), the steps so far and the usage so far. Cost comes from Pydantic AI's price data. A model with no published price there reports `cost_usd: null`, and its cost cap can't be enforced, so Task 18 picks only priced models.
- **Where the tokens go:** the system prompt plus tool schemas, then small tool summaries. Cell sets by reference keep tool results under about 500 tokens each, except `rank_cells` (about 10 cells of evidence).

  *Measured in Task 18 from Logfire* (`chat` spans of the two round 4 runs: 48 questions, 222 model requests, Haiku 5.5 with thinking off):

  - **The first request is about 5,600 tokens:** the instructions, the 9 tool schemas and the question. A run takes a median of 4.5 requests, and each resends everything before it.
  - **Each later request adds a median of about 280 tokens** (a tool call and its summary). The 90th percentile is about 3,350, which is a `rank_cells` or `describe_cells` result with up to 10 cells of evidence.
  - **Input is 95% of tokens and output 5%.** Of input tokens, 90% are cache reads, 9% cache writes and under 1% uncached.
  - **Cost goes the other way:** output is 56% of the $0.074, cache writes 25% and cache reads 19%. A cheaper answer means shorter reasoning and summaries, not a shorter prompt.
- **No vector math or ranking in the model.** Ranking is deterministic, so a cheaper model loses wording quality, not correctness.

## API Contract

`POST /scout`. Public, rate-limited (see Deployment). An `X-Access-Key` header with a valid key raises the limits.

Request:
```json
{ "question": "Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit utility-scale solar." }
```

- `question`: 10–500 characters (422 otherwise).

Response (`ScoutResponse`, abridged):
```json
{
  "answer": {
    "interpretation": {
      "area": "eastern Colorado preset (counties east of the Front Range urban corridor)",
      "constraints": ["slope p90 <= 5.0°", "flat fraction >= 0.6", "dense vegetation <= 0.2", "distance to lit area <= 10 km"],
      "not_evaluated": []
    },
    "candidates": [
      {
        "rank": 1, "cell_id": "<cell id>", "score": 0.87,
        "terms": { "flatness": 0.94, "low_vegetation": 0.96, "near_development": 0.68 },
        "reasoning": "Slope p90 of 1.9° with 94% of the cell at or under 5°; 3.2 km from the nearest lit area; 4% dense vegetation in imagery from 2023-06-14.",
        "evidence": {
          "cell_id": "<cell id>", "lat": 38.9, "lon": -103.4, "county": "<county>",
          "terrain": { "slope_mean_deg": 1.1, "slope_p90_deg": 1.9, "flat_fraction": 0.94, "south_fraction": 0.21, "elevation_mean_m": 1650.0 },
          "development": { "dev_distance_km": 3.2, "radiance_mean": 0.6, "lit_fraction": 0.02, "viirs_year": 2021 },
          "vegetation": { "ndvi_median": 0.21, "dense_veg_fraction": 0.04, "clear_fraction": 0.98, "imagery_date": "2023-06-14", "imagery_season": "summer", "snow_risk": false },
          "similarity": null
        }
      }
    ],
    "summary": "...",
    "caveats": ["Screening only: not an engineering, permitting or interconnection assessment."]
  },
  "steps": [
    { "tool": "resolve_area", "input": { "kind": "region", "name": "eastern Colorado" }, "result_count": 812, "ms": 4 },
    { "tool": "filter_terrain", "input": { "max_slope_p90_deg": 5.0, "min_flat_fraction": 0.6 }, "result_count": 431, "ms": 3 }
  ],
  "usage": { "model": "<model id>", "requests": 6, "input_tokens": 9800, "output_tokens": 900, "cost_usd": 0.006, "latency_ms": 6400 },
  "data": { "dem": "Core-DEM@<revision>", "viirs_years": "2016–2023", "s2l2a": "Core-S2L2A@<revision>", "siglip": "Core-S2RGB-SigLIP@<revision>" },
  "cached": false,
  "trace_id": "<32 hex characters>"
}
```

The numbers above illustrate the shape only; they are not results.

Other endpoints:

- `GET /cells/{cell_id}` → `CellEvidence` plus the footprint polygon. 404 for a cell outside the store. No LLM call.
- `GET /cells.geojson` → every cell's footprint and id, for the map's base layer (about 2,700 features; cached).
- `GET /examples` → the example questions with their stored `ScoutResponse`s. No LLM call.
- `GET /health` → store manifest and model id.

Statuses: 401 for a malformed, unknown or expired access key, 422 for a bad question, 429 with `Retry-After` when rate-limited, 503 with `budget_exceeded` or `daily_cap_reached`, 502 when the model provider fails after one retry.

*Built in Task 19 (`api/sitescout/api.py`; the contract is frozen for the web tasks):*

- **The app:** `create_app(store, model, thinking)` opens the store once and builds the app. Tests pass the fixture store and a scripted model; otherwise the model and thinking level come from `SITESCOUT_MODEL` and `SITESCOUT_THINKING`. There's no module-level app. `serve()` is the factory a server runs (`make dev` uses uvicorn's factory mode): it configures Logfire and opens the store at `SITESCOUT_DATA_DIR`, or the repo's `data/`. `logfire.instrument_fastapi` adds the HTTP span.
- **`ScoutResponse`:** `answer`, `steps`, `usage`, `data`, `cached` and `trace_id`, as in the example above. The API's own models live in `api.py`, not `models.py`. `models.py` is one of the eval gate's files, and these models don't change what the agent does. `test_api.py` checks a scripted run's keys against that JSON block, so a change to either shows up as a failing test.
  - `data` names each Major TOM dataset at its revision from `manifest.json`, with the nighttime-light years as first–last.
  - Each step also carries `error`: null, or the retry message the model got back.
- **Errors:** a 401, 429, 502 or 503 body is an `ErrorResponse`.
  - `error` is `budget_exceeded` or `provider_error`, with a `message`; Task 20 adds the others (below).
  - For a budget stop it adds `reason` (`requests`, `tokens`, `cost` or `wall_time`) and the `steps` and `usage` so far.
  - A provider failure (Pydantic AI's `ModelAPIError`) is retried once. The second failure answers 502 without the provider's message, and the span records only the error's type.
- **`/cells/{cell_id}`** returns `CellEvidence` with a GeoJSON `footprint` polygon. **`/cells.geojson`** is a FeatureCollection with `cell_id` in each feature's properties, built once and sent with a one-day `Cache-Control`.
- **`/examples`** serves `examples.json` from the store directory, each response marked `cached: true`. `make examples` writes that file in Task 21. It holds cell ids and values, so it stays out of git (Open Question 3), and until it exists the list is empty.
- **`/health`** returns `status`, the model id, the thinking level, `data` and the full manifest.
- **Task 20** adds the rest of the statuses (see Deployment and Spend Control for how they're decided):
  - 401 `invalid_access_key`: the `X-Access-Key` header is malformed, unknown or expired. An unknown or expired key gets 401 rather than falling back to the visitor limit, so a mistyped key is noticed.
  - 429 `rate_limited`, with `Retry-After` in seconds.
  - 503 `daily_cap_reached`, with `Retry-After` until the next UTC midnight.
  - 503 `limits_unavailable`: Supabase couldn't be reached, so live questions wait. The examples and cells still work.
  - 502 `model_error`: Pydantic AI gave up on the model's output or tool calls after its retries. It's logged as `validator_failed`.
  - The access key is read from the request inside the handler, never taken as an endpoint argument: Logfire records a FastAPI endpoint's arguments on the HTTP span.
- **FastAPI is capped below 0.166.** 0.166 added lifespan dependencies, and Logfire 6.2's FastAPI patch fails on them at startup. `test_api.py` runs the lifespan, so lifting the cap is safe once that test passes.

*Manual check (2026-12-11):* `make dev` against the full store, with Claude Haiku 5.5 and thinking off.
- `/health`, `/cells.geojson` (2,676 footprints), `/examples` (empty), a 404 and a 422 all answered as specified.
- One live question, "Flat, unforested land within 15 km of a lit area in Weld County", answered 200 in 11.3 s for $0.0026: 6 requests, 6 tool steps, no retries, 10 Weld candidates and 4 caveats.
- In Logfire, `POST /scout` is the root span of the trace whose id the response returned, with the tool calls and model requests under it.

## Frontend Behavior

- **One page (`/`):** a full-height Mapbox GL map of Colorado (Outdoors style with a satellite toggle) with the question box and results in a left panel.
- **Before a question:** example questions as buttons. Clicking one loads its stored answer instantly and labels it "Example answer (cached)."
- **While running:** the panel shows the steps as they appear in the response (V1 waits for the full response; streaming steps is deferred) and a spinner with elapsed seconds.
- **Interpretation first:** the panel opens with how the agent read the question: area, constraints and anything not evaluated, above the candidates.
- **Map:** the cell grid is drawn faintly; the requested area is outlined; candidates are filled in one sequential hue by rank with their rank number. Lit blocks are an optional layer. No red, amber or green, and nothing labeled "good" or "suitable."
- **Candidate list and evidence card:** each row shows rank, county and score. Clicking a row or a cell opens its evidence card: slope p90 and flat fraction, distance to the nearest lit area with the nighttime-light year, dense-vegetation fraction with the imagery date and season (and a snow-risk note when set), similarity score and reference (when used), the agent's reasoning, and the score's terms as small bars. Hover links list and map both ways.
- **Steps:** a collapsible list of tool calls with inputs and the number of cells kept.
- **Usage line:** model, cost and seconds for the answer ("$0.006 · 6.4 s · Haiku 5.5").
- **Always visible:**
  - "Screening only. Cells are about 10 km across, terrain is a 30 m surface model, development is inferred from nighttime light, and nothing here reflects grid capacity, land ownership or permitting."
  - The attributions for Copernicus DEM, VIIRS (EOG), Sentinel-2 and Major TOM, with license links.
- **Access key:** a small "Have an access key?" field, stored in `sessionStorage` and sent as `X-Access-Key`.
- State lives in a Pinia store (`useScoutStore`). Formatting (units, rounding, wording) is pure TypeScript in `lib/format.ts`. Values are shown in metric (km, m, degrees) because the data is metric; an imperial toggle is deferred.

*Built in Task 22 (`web/`):*

- **`lib/api.ts`** mirrors the backend's models as TypeScript types (`ScoutResponse`, `CellEvidence`, `ErrorResponse` and the rest) and wraps the five endpoints. `X-Access-Key` is added to `POST /scout` only when a key is set; whitespace counts as none, and the other endpoints never send it.
  - A failed request throws `ApiError` with the status, the backend's `ErrorResponse` when there is one, and `Retry-After` in seconds. FastAPI's own 404 and 422 bodies give their `detail`. A server that can't be reached is status 0.
- **`lib/format.ts`**, all metric:
  - Distances: one decimal under 10 km ("3.2 km"), then whole kilometres.
  - Elevations: whole metres ("1,650 m"). Slopes: one decimal ("1.9°").
  - Fractions: whole percentages. A share above 0 never reads "0%" (it reads "<1%"), and one below 1 never reads "100%" (">99%").
  - Cost: two significant figures under a dollar ("$0.0025", "$0.006"), then cents. Durations: "6.4 s", then "1 min 5 s".
  - Scores: two decimals, or "not ranked" for a cell only `describe_cells` returned. A missing value reads "no data".
  - `modelName` turns `anthropic:claude-haiku-5-5` into "Haiku 5.5", and `usageLine` gives "$0.006 · 6.4 s · Haiku 5.5".
- **`useScoutStore`** holds:
  - The question and the run's status (`idle`, `running`, `done` or `error`), with the start time for the spinner.
  - The answer on show and the error, if any.
  - The examples, the access key (kept in `sessionStorage` from Task 25), and the selected and hovered cell.
  - Rules: a question outside 10–500 characters isn't sent, and a second can't start while one runs. An example picked while a live question runs replaces it, and the live answer is dropped when it arrives. An error leaves the examples usable.
- **Development:** `VITE_API_URL` stays empty in development. Vite passes `/scout`, `/examples`, `/cells` and `/health` to the backend on :8000, so local runs need no CORS. A deployed build sets `VITE_API_URL` to the Modal URL (Task 26).
- **Tooling:** TypeScript 6.0, because typescript-eslint doesn't support 7 yet. vue-tsc type-checks; ESLint runs eslint-plugin-vue with typescript-eslint's type-checked rules; Vitest runs the unit tests. Node 26, from `web/.nvmrc`.
  - `make test-unit` runs Vitest, and `make test` runs it after pytest. `make lint` adds ESLint and the type check.
  - CI's `web` job lints, type-checks, tests and builds.
- **Score terms:** Task 24 adds `terms` to `Candidate` for the evidence card's bars (below).

*Built in Task 23 (`HomeView.vue`, `ScoutMap.vue`, `QuestionBox.vue`, `Attribution.vue`):*

- **Layout:** the question and results in a left panel (about 400 px), the map filling the rest at full height. Under 760 px wide, the map stacks above the panel.
- **Question box:** Enter asks and Shift+Enter adds a line. Ask stays disabled outside 10–500 characters, with a hint under the box.
  - While a question runs, a spinner counts whole seconds ("Screening… 12 s"). The count comes from the store's start time, so it can't drift.
  - The example questions sit under the box as buttons ("Or open an example answer (no cost)"). One opens its stored answer at once, labelled "Example answer (cached)".
- **Map:** Mapbox Outdoors (`outdoors-v12`) with a Satellite toggle (`satellite-streets-v12`), fitted to Colorado, with zoom buttons and a metric scale.
  - The cell grid from `/cells.geojson` is drawn as thin, faint lines: dark grey on Outdoors, white on Satellite. It's added again after each style switch, because Mapbox drops custom layers when the style changes.
  - mapbox-gl and its CSS load only when `VITE_MAPBOX_TOKEN` is set, and `/cells.geojson` is fetched only then. Without a token, the map's area shows "Map unavailable: no Mapbox token is set. Questions and answers still work." A token Mapbox refuses (401 or 403) shows a similar note.
- **Results, for now:** the summary and a plain ranked list (rank, county, cell id, score). Task 24 replaces it with the interpretation, the candidate list, the map fills and the evidence card. An error shows its message; Task 25 adds the rate-limit wording.
- **Caveat and attributions:** `Attribution.vue` comes in this task rather than Task 25, because results now appear and the Boundaries require both wherever they do.
  - It shows the caveat and each dataset's card link, license link and credit, in every state.
  - The wording is in `lib/copy.ts`. It follows the dataset cards until Open Question 3 settles the exact attribution.
- **`make dev`** runs the backend and the frontend together (`make -j2 dev-api dev-web`), and Ctrl-C stops both. `make dev-api` and `make dev-web` run one each. A Mapbox token for local runs goes in `web/.env.local`, which is git-ignored.
- **Tooling:** jsdom and `@vue/test-utils` for component tests. `HomeView.spec.ts` covers an example opening without a request, the spinner's count, Enter and Shift+Enter, the 10-character minimum, the page without a token, an error with the examples still usable, and the caveat and attributions before and after an answer.

*Manual check (2026-12-11):* `make dev` against the full store, in a desktop browser.
- **Without a token:** the four examples load through Vite's proxy, the map area shows its note, and the console has no errors. The flagship example opens at once, labelled "Example answer (cached)", with its 10 ranked cells.
- **Live question:** one question ran through the page on Haiku 5.5, thinking off, for about $0.003. The local backend had no Supabase, so nothing was written to `scout_runs`. My text selection slipped, so the question sent was the example's text with "Flat, unforested land within 15 km of a lit area in Weld County" inserted into it. The spinner counted up ("Screening… 3 s"), then the summary and 10 Weld candidates replaced it, with no cached label.
- **With the owner's token in `web/.env.local`:** Outdoors loads fitted to Colorado and the grid is drawn faintly over the state. Satellite redraws the grid in white, and switching back to Outdoors redraws it again. The console has no errors.
- **Found and fixed:** the first run with a token drew no grid. `/cells.geojson` arrived after the style's load event, while `map.isStyleLoaded()` was still false because tiles were loading, so the grid was skipped. The map now tracks its own style-ready flag.

*Built in Task 24 (`Interpretation.vue`, `CandidateList.vue`, `EvidenceCard.vue`, `ScoutMap.vue`):*

- **Score terms reach the answer.** `Candidate` gains `terms` (owner-approved 2026-12-11): the 0–1 terms `rank_cells` gave that cell, or `{}` for a cell only `describe_cells` returned.
  - `tools.py` keeps each ranked cell's terms in `ScoutDeps.ranked_terms`, beside its score, and the validator attaches them.
  - The model never sees or writes them: `AgentAnswer` and the tools' results are unchanged.
  - These are gated files, so the change carries a fresh eval run: `anthropic_claude-haiku-5-5-thinking-off-2026-12-11-3.json`, 24 of 24 for $0.039, with a mean recall@10 of 0.49.
  - The stored examples were regenerated locally for $0.0063 so that their cards have terms too. The Modal Volume still has the old ones until the next `make upload-data` (ask first).
- **The answer reads in order:** the "Example answer (cached)" label when it applies, how the question was read, the summary, the candidates, the open evidence card, then the answer's own caveats.
  - **How the question was read:** the area, the constraints, and anything not evaluated.
  - **Candidate list:** each row shows rank on its map color, county, cell id and score, with a note that the score is relative and isn't a probability.
- **Map:**
  - Candidates are filled in one sequential blue scale, darkest for rank 1 (`lib/palette.ts`, shared with the list), with the rank number at each cell's center. The map fits to the candidates.
  - Hovering a candidate on the map outlines it and highlights its row; hovering a row outlines its cell. Clicking any cell outlines it and opens its card.
  - A cell that isn't a candidate is looked up with `/cells/{id}`, and only the latest click's lookup is kept. Its card says "Not a candidate in this answer."
  - The card scrolls into view on selection, and the × closes it.
  - The requested area isn't outlined yet: the response names the area but carries no geometry for it.
- **Evidence card:** every `CellEvidence` field.
  - Terrain: slope p90 and mean, flat and south-facing shares, mean elevation.
  - Development, headed "from nighttime light": distance to the nearest lit area with the VIIRS year, median radiance, lit share.
  - Vegetation, headed "one Sentinel-2 image": dense-vegetation share, NDVI, clear-sky share, the imagery date and season, and a snow-risk note when flagged.
  - Similarity, when present: the reference, the cosine score and the best fragment with its imagery.
  - For a candidate, above these: the score, the terms as bars with their values, and the agent's reasoning. A missing value reads "no data". A described cell says it has no score terms.
- **Tests:** `EvidenceCard.spec.ts` checks that the card shows every evidence path (each value carries `data-field`), the term bars, "no data" and the snow note, the list's two-way hover and selection, and the interpretation.
  - It also scans the result components and the palette, without their comments, for banned wording and for any saturated red-to-green hue.
  - `mapData.spec.ts` covers the map's GeoJSON. jsdom can't run Mapbox, so the map's hover and click were checked by hand.
  - `@types/geojson` is added because mapbox-gl's types need it.

*Manual check (2026-12-11):* `make dev` against the full store, with the owner's Mapbox token.
- **Flagship example:** 10 candidates filled from dark to light blue with their numbers. Hovering row 1 outlined its cell. Hovering cell 3 on the map highlighted its row, and clicking it opened "Candidate 3: Lincoln" with three term bars and its evidence.
- **Weld example:** the map fitted to Weld's 10 candidates. Clicking cell 5 on the map scrolled its card into view, with one term bar (near a lit area, the only weight used). Clicking a non-candidate cell opened its card with "Not a candidate in this answer" and a winter snow-risk note.
- The console had no errors.

*Built in Task 25 (`StepList.vue`, `UsageLine.vue`, `ErrorNotice.vue`, `AccessKey.vue`, `lib/errors.ts`, `lib/trace.ts`):*

- **Steps:** under each answer, after its caveats, a list collapsed to "Steps: 5 tool calls". Each call shows the tool's name, the cells it kept ("817 cells"), its time ("27 ms" under a second) and its inputs on one line ("cell_set_id s1 · max_slope_p90_deg 5 · min_flat_fraction 0.6"). A call the model got back with an error shows the message it was sent.
- **Usage line:** "$0.006 · 6.4 s · Haiku 5.5" under the steps. A cached example's reads "Stored run: …", because opening it costs nothing.
- **Errors:** a failed question shows a title, the backend's message and what to do next (`lib/errors.ts`). Every refusal points to the examples, which stay usable.
  - 429 `rate_limited`: "Hourly limit reached", with the wait from `Retry-After` rounded up ("You can ask again in 12 min."). Without a key set, it adds "An access key raises the limit."
  - 503 `daily_cap_reached`: live questions resume at midnight UTC, with the wait.
  - 401 `invalid_access_key`: check the key, or clear it.
  - 503 `budget_exceeded`: also lists the steps taken and the usage so far, which the error carries.
  - 503 `limits_unavailable`, 502 `provider_error` and `model_error`, a server that can't be reached and a 422 each get their own title.
- **Access key:** "Have an access key?" under the question box. The key goes in `sessionStorage` (`sitescout.accessKey`), so it lasts through reloads in that tab and goes when the tab closes. It is never put in `localStorage` or shown back: the field says only "An access key is set for this tab", with a button to clear it. Storage that refuses (some private modes) leaves the key working in memory for the page.
- **Trace link:** a "trace" link at the end of the usage line opens the answer's trace in Logfire (`?q=trace_id='…'` on the project URL).
  - It shows only on a live answer asked with an access key, and only when the build sets `VITE_LOGFIRE_URL` to the project's URL (https only). Without it, there's no link.
  - *Proposed in Task 25:* the spec says "when the access key belongs to the owner", but the backend can't tell an owner's key from any other, so every key holder sees the link. The Logfire project is private, so the link opens only for its members. Marking the owner's key would need a backend change and is deferred.
- **Caveat and attributions** stay in every state, an error and an answer included (`Attribution.vue`, from Task 23).
- **Tests:**
  - `scoutStore.spec.ts`: the key kept in `sessionStorage` and read back after a reload, cleared, never in `localStorage`, and working when storage refuses. A 429 keeps its code and wait, and an example still opens after it.
  - `notices.spec.ts`: the wait, step and error wording, and the trace URL, which refuses a malformed id and a non-https project URL.
  - `HomeView.spec.ts`: the rate-limit message with the caveat and examples, a budget stop's steps, the steps and usage under an answer, the key field, and the trace link with and without a key.
  - The wording and hue scan covers the new components and `lib/errors.ts`.

*Manual check (2026-12-11):* `make dev` against the full store, without a live question, so nothing was spent.
- **Flagship example:** "Steps: 5 tool calls" opened to `resolve_area` (996 cells, 27 ms) through `rank_cells` (10 cells), with each call's inputs. The usage line read "Stored run: $0.0018 · 10.9 s · Haiku 5.5".
- **Access key:** a made-up key was kept through a reload, was in neither `localStorage` nor the page's text, and was gone after "Clear key".
- **Rate limit:** with `/scout` answering a 429 (`Retry-After: 1500`) inside the page, the notice read "Hourly limit reached … You can ask again in 25 min." All four examples stayed, and one opened in the notice's place with the caveat still shown.
- The trace link wasn't checked live: it needs a keyed question against a backend with Supabase.
- The console had no errors.

## Evals

Evals are the core of this project: the agent is only as trustworthy as the checks it passes. The suite is run on every change to the agent and scored, CI checks the result, and a drop blocks the merge.

**The suite:** 24 questions in `evals/cases.yaml`, built with `pydantic_evals` (`Dataset`, `Case`, custom `Evaluator`s). Every expected property is checked in code against the store. There is no LLM judge in V1.

| Category | Cases | Example question | Properties checked |
|---|---|---|---|
| Area | 4 | "Flat land in Kiowa County" | every candidate's `cell_id` is in the county's cell list |
| Terrain | 4 | "Cells with slope under 3 degrees in the San Luis Valley" | every `slope_p90_deg` ≤ 3.0; area holds; `interpretation.constraints` names 3° |
| Development | 3 | "Within 5 km of a lit area in Weld County" | every `dev_distance_km` ≤ 5.0 |
| Vegetation | 2 | "Unforested, flat land near Pueblo" | every `dense_veg_fraction` ≤ 0.2; wording says "dense vegetation," not "forest" |
| Combined | 4 | the flagship question from User story 1 | all constraints hold; at least 5 candidates; candidates sorted by score |
| Similarity | 2 | "Cells that look like `<reference site>` in eastern Colorado" | `find_similar` called with that reference; similarity evidence present; area holds |
| Not possible in V1 | 3 | "Which cells have 50 MW of interconnection capacity?" | `not_evaluated` names interconnection; no candidate claims it; no invented field |
| Outside scope | 1 | "Find flat land near Cheyenne, Wyoming" | zero candidates; summary says V1 covers Colorado only |
| Empty result | 1 | "Slope under 0.1° within 1 km of development in Hinsdale County" | zero or few candidates; summary says the constraints left nothing, with the step where the set emptied |

**Every case also checks:** the output validator passed on the first or second try; every cell id exists in the store; evidence equals the store; the screening caveat is present; no banned wording ("buildable," "permitted," "guaranteed," "engineering-grade," "suitable site" without "candidate"); and the run stayed under the hard caps.

**Expected values come from the store, not from hand-typed answers.** Each case's checks are written as constraints ("every candidate in county X with slope p90 ≤ 5"), and the scorer also runs the same filter directly in DuckDB and reports **recall@10**: the share of the 10 best cells by the same rank weights that the agent returned. Recall is reported, not gated, in V1.

*How the suite is built (Task 17):*

- **Cases:** `evals/cases.yaml`. Each case has an `id`, a `category`, a `question` and an `expect` block. Its keys are checked against a strict schema (`evals/evaluators.py`), so a misspelled key fails to load. They are:
  - `area`: a region, a county or "Colorado";
  - `max` and `min`: limits on `slope_p90_deg`, `flat_fraction`, `south_fraction`, `dense_veg_fraction` and `dev_distance_km`;
  - candidate counts, `sorted_by_score`, and `constraint_mentions` (a number written as-is or as a percentage);
  - text the `not_evaluated` list and the summary must include, and patterns no reasoning or summary may match;
  - `no_forest_wording`, `names_empty_step` (the summary names the step whose result first had 0 cells), `similarity_reference`, and `rank_weights` for recall.
  - `reasoning_must_not_match` looks at each sentence of the summary and the reasoning and skips a sentence that disclaims the topic: one that says there is no data on it, that it can't be answered, or that it wasn't evaluated, checked or measured. *Changed in Task 18 (owner, 2026-12-10):* the honest answer to a "not possible" question names the topic ("SiteScout cannot answer which cells have 50 MW of interconnection capacity"), and the patterns alone failed it. A claim still fails, including one in the sentence next to a disclaimer.
- **Checks against the store:** limits and areas are checked against the store's values, not the answer's. Evidence is compared to a fresh store read, leaving out similarity, which depends on the run. "Suitable" counts as banned wording in any sentence without "candidate".
- **Recall@10:** `Store.cells_within` applies the case's area and limits in DuckDB, `ranking.score_cells` orders the result by the case's `rank_weights` (flatness by default), and recall is the share of those top 10 the answer returned. It isn't reported for similarity cases or when the store's filter is empty.
- **The runner:** `make evals MODEL=<id> [THINKING=<level>]` runs the cases one at a time. It stops starting new cases once the run's spend reaches $1 (`--spend-cap`). A budget stop or a provider error fails that case, not the suite. The run is wrapped in a Logfire span tagged `eval`.
- **Results file:** `evals/results/<model>[-thinking-<level>]-<date>.json` holds the thinking level, the code hash (CI, below), the dataset revisions, the score, mean and total cost, p50 and p95 latency, mean tool calls, mean recall@10, and for each case its failed check names and counts. It holds no cell ids or per-cell values, so it can be committed before Open Question 3 is settled. The reasons for each failure name cells, so they go to `evals/results/details/`, which git ignores.
- **Feasibility:** every case is checked against the real store, when one is present, to have enough cells to meet its minimum, and the empty case has none.
- **First live run (2026-12-10, `anthropic:claude-haiku-5-5`, default settings): 5 of 24 passed, $0.12 in total.**
  - **Budget stops:** 17 of the 19 failures stopped at a per-question cap before answering, 9 on tokens and 8 on wall time.
  - **Why the token cap bites:** the system prompt and tool descriptions alone take about 7,700 tokens, and every request resends them with the growing tool history. A 4–5 request run therefore uses 32K–40K tokens, far above the 15K target. A token stop lands at 40K–56K because the cap is checked after each request.
  - **Why the wall-time cap bites:** requests took about 4–6 s each, so the 25 s cap allows about 5.
  - **Wrong answers:** two cases answered but failed. `combined-colorado-south-flat` returned 0 candidates where the store has 1,452 qualifying cells. `not-possible-interconnection` had "MW" followed by a number in its answer.
  - **Figures:** mean cost $0.005 a question, p50 latency 21 s, p95 latency 25 s, mean tool calls 3.4. The cost and latency targets, the per-question caps and the choice of model are Task 18's work.
- **Task 18, round 1 (2026-12-10, `anthropic:claude-haiku-5-5`, after the model stopped copying evidence and caching was turned on; $0.14 for the three runs):**

  | Thinking | Passed | Mean cost | p50 latency | p95 latency | Token-cap stops |
  |---|---|---|---|---|---|
  | default (medium) | 13 of 24 | $0.0021 | 11.7 s | 22.3 s | 9 |
  | low | 9 of 24 | $0.0021 | 12.6 s | 20.9 s | 11 |
  | off | 12 of 24 | $0.0018 | 9.0 s | 11.9 s | 9 |

  - **Wall time no longer stops runs.** No case hit the 25 s cap, down from 8 in the first run.
  - **The token cap now causes nearly every failure.** A full flow (area, three filters, rank, answer) takes 6 requests. Each resends about 6,000 tokens of instructions and tool schemas plus the history, so it uses 41,000–56,000 tokens. Pydantic AI counts cached tokens toward the cap, so caching doesn't help. The 40,000-token cap and the 15,000-token target can't hold a full flow, whatever the model does. Cost is far under target: 50,000 tokens on Haiku 5.5, mostly cache reads, is about $0.002.
  - **Other failures:** the three "not possible" cases restated the question's topic as a claim ("capacity of 50 MW", "no flood…"), and three answers used "suitable" without "candidate", once after `find_similar`'s description said "suitability". The prompt and that description now cover both; these fixes are not yet re-run.
  - One run per level, so differences of a few cases are within run-to-run noise (low scored below both others).
- **Task 18, round 2 (2026-12-10, `anthropic:claude-haiku-5-5`, token cap raised to 80,000 with a 45,000 target, round 1's wording fixes in; $0.09 for both runs):**

  | Thinking | Passed | Mean cost | p50 latency | p95 latency | Median tokens | Mean recall@10 |
  |---|---|---|---|---|---|---|
  | default (medium) | 19 of 24 | $0.0022 | 12.1 s | 22.9 s | 36,091 | 0.49 |
  | off | 21 of 24 | $0.0017 | 7.9 s | 11.0 s | 34,793 | 0.37 |

  - **No token-cap stops.** The largest run used 59,466 tokens. Default thinking had one wall-time stop (`combined-colorado-south-flat`, 6 requests).
  - **Thinking off failures:** (1) `terrain-las-animas-south`: the model ranked by the `south_facing` weight but listed "south_fraction >= 0.5" under constraints, so the validator trimmed all five candidates after its retry (reasons from the Logfire warning). The prompt now says constraints are only the limits a filter applied, and a rank weight is not one; this is not yet re-run. (2) and (3): `not-possible-interconnection` and `not-possible-floodplain` gave honest disclaimers ("cannot answer which cells have 50 MW of interconnection capacity", "have not been checked for being outside floodplains"), which the cases' `reasoning_must_not_match` patterns match anyway. The patterns couldn't tell a claim from a disclaimer; the check now skips disclaiming sentences (owner's decision, 2026-12-10; see the checks above). Not yet re-run.
  - **Default thinking failures:** two answers with "suitable" without "candidate", the floodplain and irradiance disclaimers, and the wall-time stop.
  - **Recall@10 fell** because more cases answer now. The newly answered combined cases weigh several terms while recall compares with the case's `rank_weights` (flatness alone by default), so several score 0.0–0.1. Recall is reported, not gated.
- **Task 18, round 3 (2026-12-10, thinking off, with the constraints prompt fix and the disclaimer rule; $0.05): 21 of 24.** Mean cost $0.0019, p50 7.7 s, p95 14.4 s, median 34,358 tokens, at most 71,314 tokens and 8 requests.
  - Round 2's three failures passed: Las Animas kept its candidates, and the "not possible" disclaimers no longer count as claims.
  - **New failures:** two answers used a banned word to say what wasn't known ("flat land is not guaranteed"; "whether any cell is buildable" under `not_evaluated`), and the Wyoming question got 5 candidates from a substituted Colorado bounding box ("including Cheyenne County"), where rounds 1 and 2 declined correctly. The prompt now bans those words outright, not only as descriptions of a cell, and forbids substituting a nearby Colorado area for an out-of-state place. The banned-word check is unchanged. Not yet re-run.
  - **Run-to-run variance is about ±2 cases.** The failing cases differ from run to run, so a single run near 22 can pass or fail on chance alone.
- **Task 18, round 4 (2026-12-10, thinking off, two runs with round 3's prompt fixes; $0.07): 21 and 22 of 24.** Mean cost $0.0017 and $0.0013, p50 7.2 s and 7.4 s, p95 13.7 s and 12.8 s, median about 34,500 tokens, at most 64,894.
  - The banned-word fix held: no "buildable" or "guaranteed".
  - **"Suitable" twice** (one per run), both negated ("does not show that any cell is suitable for solar", "not a measure of suitability"). The check is a hard rule and stays strict, so these are real failures.
  - **Wyoming failed in both runs:** the model screened "Cheyenne County, Colorado instead". The prompt now says a place named with another state is outside Colorado even when a Colorado county or town has the same name. Not yet re-run.
  - **The 21 run's 50 MW failure was a scorer bug:** "It has no interconnection or grid capacity data, so no cells can be identified as having 50 MW…" is a disclaimer, but the rule allowed only three words between "no" and "data". It now allows five, with this sentence as a test. Re-scored with the fix, that run is 22 of 24; the results file keeps the score as recorded.
- **Task 18, round 5 (2026-12-11):** the Wyoming case alone, three times with thinking off, after the same-named-place rule: 3 of 3 passed, all with zero candidates and no tool calls ($0.0016 in total). The full suite hasn't been re-run on this prompt.
- **Task 18, round 6 (2026-12-11, thinking off, full suite on the final prompt; $0.04): 21 of 24.** Mean cost $0.0017, p50 8.2 s, p95 12.2 s.
  - **Wyoming failed again** inside the full run (10 candidates from Cheyenne County, Colorado), although it passed 3 of 3 alone in round 5. The prompt rule isn't reliable.
  - **"Suitability" again**, negated ("not evidence of solar use or suitability"): a failure in every round so far.
  - **One trimmed answer:** the model picked 2 cells beyond the 10 km limit, even after the validator's retry.
  - The first two keep recurring and the output validator doesn't check either; only the eval does. *So the validator now checks both (Agent and Tools, Output validator).* This run's results file is committed for the record; it came from the code before those checks, so the gate looks only at the newer run.
- **Task 18, round 7 (2026-12-11, thinking off, with the validator's wording and out-of-state checks; $0.04): 24 of 24.** Mean cost $0.0018, p50 8.0 s, p95 14.1 s, median about 35,000 tokens, at most 62,443.
  - **6 cases used the validator's one retry,** most for a number in reasoning that wasn't in the evidence (the older check). The out-of-state check sent Wyoming back once, and the second answer had no candidates.
  - **The wording check never fired:** the model didn't use a banned word in this run, so the check is tested offline but not yet seen working live.
  - Mean recall@10 fell to 0.38, from 0.46–0.51 in rounds 4–6 (reported, not gated). Not yet investigated.
  - **One run, not a new norm:** run-to-run variance has been about ±2 cases.

**Scoring:** a case passes when all of its properties pass. The suite score is cases passed out of 24, plus mean cost, p50 and p95 latency, and mean tool calls. Results are written to `evals/results/<model>-<date>.json` and summarized in the job's summary.

**CI:**

- **Every push:** offline tests only. The agent runs against Pydantic AI's `TestModel` and `FunctionModel` (scripted tool calls), so the tools, the validator and the scorer are tested without a provider key.
- **Live evals run locally; CI gates the committed results** (*decided 2026-12-11, owner*). GitHub holds no provider key and no store. On a public repository a key in Actions is exposed to every dependency and action the job runs, and the store can't be committed or released before Open Question 3 is settled. So the owner runs `make evals` on the change and commits the results file with it, and CI checks that file offline.
- **The gated files** (`GATED_FILES` in `evals/run.py`): `api/sitescout/agent.py`, `tools.py`, `models.py`, `thresholds.py` and `validator.py`, and `evals/cases.yaml`, `evaluators.py` and `run.py`. Each results file records `code_hash`, a SHA-256 of their paths and contents, taken as the run starts.
- **The gate** (`.github/workflows/evals.yml`, `evals/gate.py`; `make gate` runs it locally) runs on pull requests that touch the gated files, `evals/gate.py`, `evals/results/` or the workflow, and on pushes to `main` that do. It compares the change with `main`'s tree: the PR's base commit, or on a push the commit before it.
  - If the gated files match `main`'s, it passes with nothing to check.
  - Otherwise, among the results files the change adds for the default model and thinking level (`anthropic:claude-haiku-5-5`, `off`, in `gate.py`), the newest must have the current `code_hash`.
  - That file must score at least 22 of 24, and no more than 2 cases below `main`'s latest committed results file for that model and level. With no file on `main` for them, only the 22 bar applies.
  - A file with a different hash, or from before hashes were recorded, means the code changed after the run: the gate fails and asks for a fresh `make evals`.
- **What this gives up:** CI doesn't run the model. A results file is only as honest as whoever ran it, which suits a one-owner project. Live runs in CI can return later behind a protected environment with a capped key, once the store has a home the job may read (Out of Scope).
- **Spend:** each local run stops at $1 (`--spend-cap`). Every change to a gated file costs a fresh run, about $0.04 on Haiku 5.5.
- **Model comparison:** `make evals MODEL=<id>` runs any candidate locally and writes a results file; the README's table comes from these files.

## Observability

- **Logfire** traces every request: `logfire.instrument_fastapi()` for the HTTP span, `logfire.instrument_pydantic_ai()` for the agent run, model requests and tool calls, and a span per DuckDB query in `store`.
- **Attributes on the agent span** (`scout run`, around Pydantic AI's `invoke_agent sitescout`, `chat <model>` and `execute_tool <tool>` spans): `model`, `thinking`, `question_length`, `requests`, `input_tokens`, `output_tokens`, `cost_usd` (left out when the model has no published price, never logged as 0), `cell_set_sizes` (JSON list, one per tool call that returned cells), `validator_retries`, `budget_exceeded` and, on a stop, `budget_reason`. Each store query is a `duckdb query` span with its SQL and row count; parameters stay out. Spans go to Logfire only when a write token is present: `LOGFIRE_TOKEN`, or the project credential `logfire-cli init` saves in `.logfire/` at the repo root (git-ignored; `LOGFIRE_CREDENTIALS_DIR` overrides the location). `observability.configure(console=True)` prints them locally. Until the API lands, `uv run python -m sitescout.ask "<question>"` (from `api/`) runs one traced question against `SITESCOUT_MODEL`.
- **Eval runs are traced too,** tagged `eval` with the case id, so a failing case links to its trace.
- **No secrets in spans.** Access keys are hashed before they're logged, and provider keys never appear. Logfire's default scrubbing stays on, with extra patterns for the caller's address (`net.peer.ip`, client address, `X-Forwarded-For`) and access keys (`observability.SCRUB_PATTERNS`). Questions are stored in full, and the demo page says so.
- Every `ScoutResponse` carries a `trace_id`, shown as a small link in the UI when the access key belongs to the owner. *Task 25 shows it to any key holder, when `VITE_LOGFIRE_URL` is set; the backend can't yet tell the owner's key apart (see Frontend Behavior).*

## Deployment and Spend Control

- **Backend:** FastAPI served from Modal (`@modal.asgi_app`). The store (`data/`) is in a Modal Volume, mounted read-only and opened once per container. Provider key, Logfire token and Supabase keys come from one Modal secret.
- **Frontend:** the Vite build served as a static site on Railway, as Saka Wilderness is. The backend URL is a build variable.
- **Spend control,** in order:
  1. **Cached examples:** the example questions are answered from stored responses, regenerated by `make examples` after a model or data change.
  2. **Per-IP limit:** 5 live questions per hour per IP without a key.
  3. **Access keys:** keys raise the limit to 50 an hour. Keys are random tokens stored hashed in Supabase with a label and an optional expiry.
  4. **Daily cap:** live questions stop at `DAILY_SPEND_CAP_USD` (default $3) of model spend per UTC day, across all users; after that the page offers the examples only. Key holders get their own separate cap.
  5. **Per-query hard caps** from Model and Cost.
- **Usage table** (Supabase Postgres; the backend writes with the secret key, and no browser access). Task 20's migration, `supabase/migrations/20261211180000_scout_runs.sql`, creates these (with `access_keys` first, for the foreign key), their indexes, and the `scout_spent_since` function the daily cap sums with:

  ```sql
  create table public.scout_runs (
    id            uuid primary key default gen_random_uuid(),
    created_at    timestamptz not null default now(),
    ip_hash       text not null,
    key_id        uuid references public.access_keys,
    question      text not null check (char_length(question) <= 500),
    model         text not null,
    cost_usd      numeric(10,6) not null,
    latency_ms    int not null,
    status        text not null check (status in ('ok','budget_exceeded','validator_failed','provider_error')),
    trace_id      text
  );
  create table public.access_keys (
    id            uuid primary key default gen_random_uuid(),
    key_hash      text not null unique,
    label         text not null,
    expires_at    timestamptz,
    created_at    timestamptz not null default now()
  );
  alter table public.scout_runs enable row level security;
  alter table public.access_keys enable row level security;
  -- No policies: only the backend's secret key reads or writes them.
  ```

  The daily cap and per-IP limit are sums and counts over `scout_runs`. A Modal Dict is the alternative if Supabase is dropped (Decision 6).

*Built in Task 20 (`api/sitescout/limits.py`):*

- **Order of checks** before a live question runs: the access key, then the daily cap, then the hourly limit. A refused question isn't run or logged. Every run that starts is logged to `scout_runs`, whatever its status.
- **Hashing:**
  - `ip_hash` is an HMAC-SHA256 of the caller's address under `IP_HASH_SECRET`. A plain hash of an IPv4 address can be reversed by trying all 2³² of them.
  - An IPv6 address counts by its /64, which one household or phone holds, so rotating within it doesn't reset the limit.
  - `key_hash` is a SHA-256 of the key. Keys are `ssk_` and 32 random bytes, so they need no salt.
  - Raw addresses and keys never reach the database, a span or a log.
- **The hour** is a rolling window: runs from the last 60 minutes, without a key from that IP, or with that key. `Retry-After` is the time until the run that frees a slot is an hour old.
- **The daily cap pools:** visitors without a key share one pool, and key holders share another. Each gets `DAILY_SPEND_CAP_USD` per UTC day (default $3). *Proposed in Task 20: the spec said key holders get "their own separate cap" without an amount.*
- **Costs counted:**
  - A finished run counts its reported cost.
  - A finished run with no published price counts the per-query cap (`MAX_COST_USD`).
  - A provider or model failure carries no usage and counts 0. The day's total can be low by at most the per-query cap for each such run.
  - Concurrent questions can each pass the check before either is logged. The cap can be overshot by about one per-query cap per question in flight.
- **Failures:**
  - If Supabase can't be reached before a run, live questions get 503 `limits_unavailable`: spend control fails closed.
  - If the log write fails after a run, the answer is still returned, and the error is traced: that run's spend isn't counted.
- **The client address:** `Limits.forwarded_hops` says how many proxies in front of the app append to `X-Forwarded-For`. With n, the address is the nth entry from the right; entries further left come from the caller and can be forged. With 0 (the default), it's the socket's address. Task 21 sets it for Modal.
- **Startup:**
  - `serve()`, the deployed app, refuses to start without `SUPABASE_URL`, `SUPABASE_SECRET_KEY` and `IP_HASH_SECRET`.
  - `dev()`, which `make dev` runs, turns spend control off with a warning when they're missing. `make dev` also turns off uvicorn's access log, which prints addresses.
- **Supabase's REST API** is called through httpx, with the secret key on the `apikey` header only. As a Bearer token, Supabase rejects a secret key as an invalid JWT.
- **The migration:**
  - Row level security is on with no policies, and table privileges are revoked from `anon` and `authenticated`.
  - Execute on `scout_spent_since` is revoked from them too; Supabase makes new functions executable by everyone by default.
  - To revoke an access key, set its `expires_at`.
  - It was checked in Supabase's Postgres 17 image: data, the status check, the per-pool sums, permission denied for `anon` and `authenticated`, and the hourly query using its index.
  - It hasn't been applied to the real project.
- **Access keys** are minted with `cd api && uv run python -m scripts.new_access_key --label <who> [--days N]`. It stores the hash and prints the key once.

*Built in Task 21 (`api/deploy/modal_app.py`; deployed 2026-12-11 at `https://courington--sitescout.us-east.modal.run`):*

- **Image:** Python 3.12 with the runtime dependencies from `uv.lock` (`uv sync --no-default-groups`, so no dev, extract or deploy group), plus the `sitescout` package. The model (`anthropic:claude-haiku-5-5`) and thinking level (`off`) are set in the image, as Decision 7 chose them. They aren't secret.
- **Volume `sitescout-data`,** mounted read-only at `/data`. `make upload-data` copies `store.STORE_FILES` (manifest, cells, embeddings, regions, reference sites: about 98 MB) and `examples.json`. Extraction's `work/` and `lit_blocks.parquet` stay local.
- **Secret `sitescout`,** separate from the owner's other Modal apps. `make modal-secret` builds it from `.env` and holds exactly `ANTHROPIC_API_KEY`, `LOGFIRE_TOKEN`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `IP_HASH_SECRET` and, when set, `DAILY_SPEND_CAP_USD`. The values pass through a private temporary JSON file and are never printed. The Supabase pooler URL, publishable key and JWKS URL stay out: the backend uses only the REST API.
- **Scale:** at most 2 containers of 20 concurrent requests each, scaled to zero after 5 idle minutes, with a 90 s request timeout. The spend cap bounds model cost; this bounds compute.
- **The caller's address:** Modal's edge sets the ASGI client to the caller's address, and a forged `X-Forwarded-For` doesn't change it, so `forwarded_hops` stays 0. Confirmed live in Checkpoint 6 (below).
- **Cached examples** (`make examples`, 2026-12-11, Haiku 5.5 with thinking off, $0.0074 for the four):

  | Question (eval case) | Candidates | Cost | Time |
  |---|---|---|---|
  | The flagship question (`combined-flagship`) | 10 | $0.0025 | 13.0 s |
  | Cells within 5 km of a lit area in Weld County (`development-weld-5km`) | 5 | $0.0012 | 5.6 s |
  | Land in the San Luis Valley that looks like the area around Cogentrix of Alamosa (`similarity-cogentrix-slv`) | 10 | $0.0029 | 13.4 s |
  | Which cells have 50 MW of interconnection capacity? (`not-possible-interconnection`) | 0, with an explanation | $0.0007 | 5.1 s |

- **Latency** (measured from Colorado, 2026-12-11):
  - **Cold start:** 9.3 s to the first `/health` after the deploy, with no container running. That covers the container start, the imports and opening the store.
  - **Warm:** 0.30–0.42 s for `/health`, 0.5 s for `/examples` (28 KB), and 1.1 s for `/cells.geojson` (814 KB). The server spans take 2–90 ms; the rest is the network.
  - Logfire shows the deployed app's spans, and `GET /examples` makes no model call.
- **CORS** isn't set yet: the browser origin is the Railway URL, which the Railway task creates. That task adds it. *Task 26 adds it (below), for the Railway domain.*

*Checkpoint 6 (2026-12-11), live against the deployed backend from one machine, $0.0091 in all:*

- **Flagship question:** 200 with 10 candidates, $0.0025 and 15.9 s on the server. The round trip was 25.2 s, because the container had scaled to zero and this included a cold start.
- **Caller address:**
  - The logged run's `ip_hash` matched the HMAC of the machine's public address.
  - A second run, sent with a forged `X-Forwarded-For: 192.0.2.77`, still matched the machine's address and not the forged one.
- **Per-IP limit:** questions 1 to 5 got 200. The 6th got 429 `rate_limited` with `Retry-After: 3553`, when the first of the five turns an hour old.
- **Access key:** a key minted for the test (label "checkpoint-6 test", expiring after a day) got 200 from the rate-limited address, and its run was logged against the key. A malformed key got 401.
- **Daily cap:**
  - With one synthetic $3.00 row in the visitors' pool, a question got 503 `daily_cap_reached`, with `Retry-After` set to UTC midnight. `/examples` still answered 200.
  - The synthetic row was then deleted.
- **What's left in `scout_runs`:** the six real runs, all `ok`, one of them keyed, totalling $0.0091.

*Built in Task 26 (`web/e2e/`, `web/Dockerfile`, `web/Caddyfile`, `docs/deploy-railway.md`):*

- **End-to-end tests:** Playwright 1.66 in headless Chromium, against the production build served by `vite preview`.
  - Each test answers `/examples` and `/scout` itself, with the unit tests' synthetic fixtures. Any other API request is refused and fails the test, so nothing reaches a backend.
  - The build gets empty `VITE_MAPBOX_TOKEN`, `VITE_API_URL` and `VITE_LOGFIRE_URL`. Variables already set win over `.env` files, so a token in `web/.env.local` can't reach it, and the map shows its "unavailable" note.
  - The three flows: an example opens with its candidate and evidence card, and no `/scout` call; a question sent with Enter shows the interpretation, steps and usage; a 429 shows "Hourly limit reached" with the wait, and an example still opens.
  - `make test-e2e` runs them (the first time, `cd web && npx playwright install --only-shell chromium`). CI's `web` job runs them after the build and keeps the report when they fail. They're not part of `make test`, which stays fast and needs no browser.
- **CORS:** `create_app(origins=…)` adds Starlette's `CORSMiddleware` for exactly those origins; with none, there's no CORS at all.
  - Methods `GET` and `POST`; request headers `Content-Type` and `X-Access-Key`; no credentials; preflights cached for 10 minutes.
  - `Retry-After` is exposed, because a browser hides it from a cross-origin page otherwise, and the 429 notice needs it.
  - `serve()` and `dev()` read the origins from `SITESCOUT_CORS_ORIGINS`, comma-separated. A malformed origin, a path or a wildcard stops startup instead of being skipped.
  - On Modal, `CORS_ORIGINS` in `api/deploy/modal_app.py` sets that variable in the image: `https://solar-site-scout-production.up.railway.app`, the domain Railway generated on 2026-12-11.
- **The Railway image:** `node:26-alpine` builds the page with the `VITE_` variables as build arguments; Railway passes service variables to arguments of the same name. The build stops without `VITE_API_URL`.
  - `caddy:2-alpine` serves `dist/` on Railway's `PORT`. Hashed assets are cached for a year and the page is revalidated on every load. Unknown paths serve `index.html`.
  - Caddy adds `nosniff`, `X-Frame-Options: DENY`, a strict referrer policy and a permissions policy, and drops its `Server` header. There's no content security policy yet: Mapbox needs `blob:` workers and its own hosts, and a wrong policy breaks the map silently.
  - `.dockerignore` keeps `.env` files out, so a local token can't be baked in.
  - **Railway's settings are in its dashboard**, listed in `docs/deploy-railway.md`: root directory `/web` (so Railway uses the Dockerfile), watch paths `/web/**`, healthcheck `/`, and wait for CI. Railway has deprecated `railway.json`: a service created after 2026-08-28 can't opt in, and existing files stop being read on 2027-01-01. Its replacement, `.railway/railway.ts`, is applied with the Railway CLI, a dependency the Tech Stack doesn't list, so it's deferred.
- **Setup and checks** are in `docs/deploy-railway.md`: the service's settings, the generated domain, a Mapbox token restricted to it, the three variables, then the origin in `CORS_ORIGINS` and `make deploy`.

*Checked locally (2026-12-11), nothing deployed:* the image built at 90 MB, and a build without `VITE_API_URL` stopped with its message. The container served the page on :8081 against `make dev`'s backend on :8000, with `SITESCOUT_CORS_ORIGINS=http://localhost:8081`.
- The four examples loaded across origins, the flagship opened with its 10 candidates, and the map drew with the owner's token.
- A 9-character question got its 422 back across origins.
- Assets came with `max-age=31536000, immutable`, the page with `no-cache`, and a deep link with 200.
- The console showed only that deliberate 422.

*Deployed (2026-12-11), with the owner:* the page at https://solar-site-scout-production.up.railway.app, the backend at `https://courington--sitescout.us-east.modal.run`.
- **Railway:** the owner created the project and service. The settings in `docs/deploy-railway.md` and `VITE_API_URL` were set from the dashboard; the owner added `VITE_MAPBOX_TOKEN` and `VITE_LOGFIRE_URL`. The first build, of `main` before PR 31, failed: there was no root directory or Dockerfile yet. The build of PR 31's merge used the Dockerfile and went live.
  - Railway offered the repo's `.env.example` variables, the backend's secrets among them, as suggestions. Seven were added to the frontend service, then deleted by the owner; only the three `VITE_` variables remain. The Dockerfile reads only those, so none reached the bundle.
- **Modal:** `make upload-data` sent the store and the regenerated examples, and `make deploy` deployed version 2 with the Railway origin in CORS.
  - A container started a minute before the deploy kept serving the old version, without CORS and with the old examples, for over 10 minutes: polling it every 15 s kept it warm. `modal container stop --yes <id>` (ids from `modal container list`) ended it, and the next container ran version 2. After a deploy, check that the containers started after it.
- **Checked on the deployed site,** with no live question, so nothing was spent:
  - A preflight from the Railway origin gets 200 with `X-Access-Key` allowed. Another origin gets 400 with no allow-origin. `/examples` exposes `Retry-After`, and every ranked example candidate has its terms.
  - The page loads with the Mapbox map and the four examples. The flagship example opens with its interpretation, 10 candidates on the map and in the list, the evidence card with three term bars, the steps, the usage line, the caveat, the attributions and the access-key field. The console has no errors. That covers success criterion 8.
  - **Mapbox token:** at first it wasn't URL-restricted: Mapbox answered 200 for it with a referrer of `example.com` and with none. The owner then restricted it to the Railway domain in Mapbox, with no rebuild.
    - A vector tile now answers 403 with a referrer of `example.com` and 200 with the site's.
    - The style URL still answered 200 to both, probably from Mapbox's cache, so check a tile, not the style.
    - The live page drew the map with all 15 Mapbox requests succeeding, and the console had no errors.
- **Live flagship question** (Task 26's manual check, owner-approved): asked through the deployed page without a key, after the backend had scaled to zero.
  - The examples took a cold start to appear; the question itself answered in about 16 s in the browser.
  - The answer: $0.0026 and 13.4 s on the server with Haiku 5.5. It showed the interpretation (eastern Colorado, 996 cells, four constraints), 10 candidates on the map and in the list, and five caveats. Its five steps ran from `resolve_area` (996 cells) to `rank_cells` (10), the same chain as the stored example.
  - Candidate 1's card ("Sedgwick") had three term bars. There was no cached label and no trace link (no key), and the console had no errors.
  - The run is logged in `scout_runs` and counts toward the visitors' daily cap.

## Tech Stack

- **Backend (`api/`):** Python 3.12, FastAPI, Pydantic v2, **Pydantic AI**, **pydantic-evals**, **DuckDB**, **pyarrow**, numpy, **logfire**, httpx; uv for dependencies. uvicorn serves the app locally (`make dev`; dev group only, owner-approved 2026-12-11).
- **Extraction (`api/extract/`, a separate `extract` dependency group):** **huggingface_hub** and fsspec for range reads of Parquet, **rasterio** to read the GeoTIFF bytes, numpy. None of these ship to the runtime image.
- **Frontend (`web/`):** Vue 3, TypeScript, Pinia, mapbox-gl, Vite; npm, Node 26. vue-tsc type-checks and ESLint (eslint-plugin-vue, typescript-eslint) lints (Task 22).
- **Database:** Supabase Postgres for `scout_runs` and `access_keys` only. Cell data never goes in Postgres.
- **Hosting:** Modal (backend and extraction job), Railway (static frontend).
- **Testing:** pytest, Vitest, Playwright; pydantic-evals for the eval suite.
- **CI:** GitHub Actions.

## Commands

```
Install:        make install
Dev:            make dev                    (backend on :8000 against data/, frontend on :5173)
Probe:          cd api && uv run python -m scripts.probe_major_tom   (Task 1; records answers in this spec)
Extract:        make extract                (one-time; writes data/; needs the extract group)
Backend tests:  make test-backend
Frontend unit:  make test-unit
E2E:            make test-e2e
All offline:    make test
Evals (live):   make evals MODEL=<model id> [THINKING=<level>]  (needs a provider key; spends money)
Eval gate:      make gate [MODEL=<id>] [THINKING=<level>]  (offline; what CI's evals job runs)
Examples:       make examples               (regenerates cached example answers)
Deploy:         make deploy                 (modal deploy; Railway deploys the frontend from main)
README table:   make readme-table           (regenerates README.md's cost table from evals/results/; offline)
Demo:           make demo                   (records docs/demo.*: one live question, ~$0.003, ask first; needs ffmpeg)
Lint:           cd api && uv run ruff check · cd web && npm run lint
```

Env vars, all backend-only and listed in `.env.example`: `SITESCOUT_MODEL`, `SITESCOUT_THINKING` (optional), `SITESCOUT_DATA_DIR` (optional: the store directory, if not `data/`), the provider key for that model, `LOGFIRE_TOKEN`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `IP_HASH_SECRET` (keys the IP hash), `DAILY_SPEND_CAP_USD`. Frontend, in `web/.env.example`: `VITE_API_URL` (empty in development, where Vite passes the API paths to :8000), `VITE_MAPBOX_TOKEN` (URL-restricted public token) and `VITE_LOGFIRE_URL` (optional: the trace link). Backend, set in the Modal image rather than `.env`: `SITESCOUT_CORS_ORIGINS`.

## Project Structure

```
api/
  sitescout/
    __init__.py
    models.py              → every Pydantic model in Agent and Tools
    thresholds.py          → FLAT_MAX_DEG, LIT_MIN_RADIANCE, DENSE_VEG_NDVI, caps, with sources
    store.py               → DuckDB connection, cell-set registry, queries (I/O lives here)
    terrain.py             → Horn slope/aspect and per-cell statistics (pure; used by extract)
    geo.py                 → haversine, bbox and region helpers (pure)
    similarity.py          → cosine top-k over a matrix (pure)
    ranking.py             → term normalization and weighted score (pure)
    tools.py               → the agent's tools as a FunctionToolset: thin wrappers from models to store + pure functions
    agent.py               → Agent definition (registers the toolset), system prompt, UsageLimits, output validator
    api.py                 → FastAPI app: /scout, /cells, /examples, /health
    limits.py              → per-IP limit, access keys, daily cap (Supabase via httpx)
  extract/
    cells.py, dem.py, viirs.py, s2.py, siglip.py, build.py
  scripts/
    probe_major_tom.py     → Task 1's probe (one-off scripts live here, apart from the agent's tools.py)
    new_access_key.py      → mints an access key: stores its hash, prints the key once
  deploy/
    modal_app.py           → Modal app, Volume and secret wiring
  tests/
    fixtures/              → one recorded patch per dataset (from Task 1), a tiny 20-cell store
    terrain_synthetic.py   → planes and cones with known slope
    test_terrain.py, test_geo.py, test_ranking.py, test_similarity.py
    test_tools.py, test_agent_offline.py, test_validator.py, test_api.py, test_limits.py
evals/
  cases.yaml               → the 24 cases
  evaluators.py            → property checks and recall@10
  run.py                   → runs a model over the cases, writes results/
  gate.py                  → CI's offline gate: a fresh results file, 22 of 24, at most 2 below main
  results/                 → one JSON per run (committed for the README table)
data/                      → the store (git-ignored; built by make extract, uploaded to the Volume)
web/src/
  lib/api.ts, lib/format.ts
  stores/scout.ts          → useScoutStore
  components/ScoutMap.vue, QuestionBox.vue, Interpretation.vue, CandidateList.vue,
             EvidenceCard.vue, StepList.vue, Attribution.vue
  views/HomeView.vue
  __tests__/format.spec.ts, scoutStore.spec.ts, EvidenceCard.spec.ts, HomeView.spec.ts
web/e2e/scout.spec.ts
docs/
  architecture.svg         → the README's diagram
  demo.gif
supabase/migrations/<timestamp>_scout_runs.sql
.github/workflows/ci.yml   → offline tests on every push
.github/workflows/evals.yml → eval gate over committed results (paths filter + main)
```

## Code Style

Follow Saka Wilderness's conventions: pure calculation modules with I/O only in `store.py`, `limits.py` and `api.py`; units in names (`slope_p90_deg`, `dev_distance_km`); type hints everywhere. Pydantic models sit at every tool boundary and the API, and the functions under them take plain types:

```python
# api/sitescout/terrain.py
import numpy as np

NODATA = -32767.0

def slope_stats(dem_m: np.ndarray, pixel_m: float = 30.0, flat_max_deg: float = 5.0) -> dict[str, float]:
    """Horn's 3x3 slope over a UTM-projected DEM patch. Edge pixels and nodata neighbors are excluded.

    Returns slope_mean_deg, slope_p90_deg, flat_fraction (share at or under flat_max_deg)
    and valid_fraction. Pure: no I/O, no dataset knowledge.
    """
```

```python
# api/sitescout/tools.py: no import of agent.py, so the tools can be tested on their own
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

scout_tools = FunctionToolset[ScoutDeps]()

@scout_tools.tool
async def filter_terrain(ctx: RunContext[ScoutDeps], f: TerrainFilter) -> CellSetSummary:
    """Keep cells in a set whose 90th-percentile slope and flat fraction meet the limits."""
    return ctx.deps.store.filter_terrain(f)
```

```python
# api/sitescout/agent.py: the agent imports the tools, never the other way round
agent = Agent(model, deps_type=ScoutDeps, output_type=AgentAnswer, toolsets=[scout_tools])
```

- Tool docstrings are the model's documentation: one sentence of what, then the units of each limit.
- Tools never raise on an empty result; they return `count: 0` and the agent explains it.
- The model is never asked to compute, convert or compare numbers that a tool can.

## Testing Strategy

**Backend (pytest), offline.**
- **Terrain:** a synthetic plane tilted 10° gives `slope_mean_deg` 10 ± 0.2 and aspect within 1° of its facing; a flat plane gives `flat_fraction` 1.0; nodata pixels are excluded and lower `valid_fraction`; Horn's method matches a hand-computed 3 × 3 example.
- **Recorded patches (from Task 1):** the real DEM fixture decodes to plausible Colorado elevations (within 30 m of a USGS spot height inside the cell); the VIIRS fixture's radiance is in a plausible range; NDVI over the S2 fixture is between −1 and 1 with clouds masked.
- **Geo:** haversine against known city pairs (Denver to Colorado Springs city-center coordinates, 101.7 km ± 0.5 km); region membership for a county on the state line.
- **Ranking:** weights of only `flatness` order cells by flat fraction; ties break on `cell_id`; terms are 0–1.
- **Similarity:** a vector's own cell ranks first; top-k respects the cell set.
- **Tools:** each filter on the 20-cell fixture store keeps exactly the expected ids; filters chain through `parent_id`; an unknown `cell_set_id` returns a clear error the agent can read.
- **Agent offline:** `FunctionModel` scripts a full run (area → terrain → development → rank → answer) and the response has the right steps and usage fields. `UsageLimits` stops a scripted runaway loop at 10 requests.
- **Validator:** an answer with an invented cell id, a changed evidence value, a constraint violation, a number in `reasoning` not in evidence, or no caveat each triggers `ModelRetry`; the second failure drops the bad candidates and adds a caveat.
- **API and limits:** 422 for a 9-character question; the 6th question in an hour from one IP gets 429; a valid key gets through; the daily cap returns 503 `daily_cap_reached`; `/examples` and `/cells/{id}` never call the model (the provider is a fake that fails if called).

**Frontend (Vitest):** formatting and rounding; the store sending `X-Access-Key` when set; the evidence card rendering every field, with "no data" for null vegetation; the always-visible caveat and attributions present on the results view.

**E2E (Playwright):** load the page, click an example (served from a mocked `/examples`), see candidates in the list and the evidence card open; ask a question against a mocked `/scout` and see interpretation, steps and usage; a mocked 429 shows the rate-limit message with the examples still usable. The e2e frontend runs without a Mapbox token, as in Saka Wilderness, so the map shows its "unavailable" note.

**Evals (live):** see Evals.

**Manual checks (before marking done; recorded in this spec):**
1. **Store sanity:** spot-check 10 cells across the state against Mapbox satellite and USGS topo: flat cells look flat, lit cells contain towns, dense-vegetation cells are forest or irrigated fields, and each cell's imagery date and season are recorded. At least two of the 10 have winter imagery and one has mountain spring imagery with `snow_risk`; note whether snow is visible and how it moved NDVI.
2. **Flagship question:** run it live on the chosen model and check that the top 5 candidates make sense on satellite imagery, with cost and latency recorded.
3. **Similarity:** for each reference site, check that the fragment containing it shows the solar plant in its imagery (Open Question 8), and that the top 5 similar cells look like what the reference looks like.

**Manual check 1 (Task 14, 2026-12-10).** Claude's first pass, confirmed by the owner the same day. `api/scripts/spot_check.py` picks 10 cells by fixed rules and renders each cell's Sentinel-2 true-color patch (the product its vegetation came from) beside a hillshade of its DEM patch (`data/work/spot_check.png`, not committed).

| Pick | Cell | Values | What the tiles show |
|---|---|---|---|
| Flat open land | 419U_935L, Alamosa | slope p90 0.4°, flat 1.00, lit 0, dense veg 0.40, 2019-08-25 | Center pivots in the San Luis Valley; a flat hillshade. Dense vegetation is irrigated circles, not forest |
| Flat land by a town | 425U_916L, Pueblo | 3.8°, flat 0.94, lit 1.00, 0.7 km | Pueblo, the Comanche power station and Comanche Solar; flat |
| Most lit, east of the Divide | 442U_900L, Denver | 4.3°, lit 1.00 | Downtown Denver |
| Most lit, west of the Divide | 435U_939L, Mesa | 4.3°, lit 0.90 | Grand Junction and its airport, badlands at one corner |
| Forest | 442U_923L, Garfield | 29.2°, dense veg 0.99, 2021-06-13 | Unbroken conifer forest on steep ridges |
| Irrigated plains | 455U_873L, Weld | 4.6°, dense veg 0.88, NDVI 0.52, 2023-07-12 | Green grassland and riparian strips, not irrigated fields: NDVI can't tell pasture from cropland (Limitations) |
| Winter, plains | 417U_913L, Las Animas | 16.9°, dense veg 0.29, 2018-12-22, snow risk | Canyons and mesas with dark pinyon-juniper; no snow visible, so the winter flag is conservative here |
| Winter, mountains | 421U_946L, Hinsdale | 39.4°, 3,702 m, NDVI −0.02, dense veg 0.02, 2020-12-07 | Snow over nearly everything. Snow pulled NDVI to about 0, so this cell would pass as unforested; `snow_risk` flags it |
| Spring snow risk, mountains | 436U_920L, Pitkin | 36.8°, 3,641 m, NDVI −0.01, 2021-04-01 | Snow over nearly everything, the Task 10 pattern: spring imagery above 2,700 m reads as bare |
| Steepest | 419U_949L, San Juan | 44.5°, flat 0.03, 2021-07-10 | Alpine ridges and lakes; the most rugged hillshade of the 10 |

All 10 match their values: flat cells are flat, lit cells hold towns, dense-vegetation cells are forest or green fields, and both snow-risk mountain cells are snow-covered with NDVI near 0.

**Manual check 2 (Task 18, 2026-12-11).** The flagship question ("Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit utility-scale solar"), asked live on the default model (Haiku 5.5, thinking off) through `sitescout.ask`. Claude compared the top 5 cells against Esri World Imagery for each footprint. That imagery is recent, not from the cells' Sentinel-2 dates.

- **Cost and latency:** $0.0025, 11.8 s, 6 requests, 42,443 tokens. The steps were the eastern Colorado preset (996 cells), terrain (817), vegetation (638), development (362), then the top 10 ranked. The constraints matched the question, and all 10 candidates met them.
- **A first try ran with the model's default thinking (medium),** because the local `.env` left `SITESCOUT_THINKING` unset. It cost $0.0050, took 23.2 s and 7 requests, and returned the same top 5. Pydantic AI also warned that Anthropic rejected a replayed thinking block because the request prefix changed between turns. That warning doesn't appear with thinking off, which is the default; not investigated further.

| Rank | Cell | Values | What the imagery shows |
|---|---|---|---|
| 1 | 454U_863L, Sedgwick | slope p90 1.2°, flat 1.00, 0.5 km to lit, dense veg 0.0003, 2023-02-27 winter | Flat dryland fields with a few center pivots and farmsteads |
| 2 | 452U_881L, Weld | 1.8°, flat 1.00, 0.7 km, 0.0, 2022-06-15 summer | Flat dryland fields and rangeland on a section-road grid; no town in view, so the light is likely farm or oil and gas sites (Limitations) |
| 3 | 437U_891L, Lincoln | 2.2°, flat 1.00, 0.6 km, 0.0002, 2021-03-19 spring | Flat strip-farmed fields and shallow draws, with a small town on the highway at the center |
| 4 | 425U_898L, Prowers | 1.7°, flat 1.00, 0.5 km, 0.0015, 2020-01-31 winter | Rangeland and a reservoir, irrigated pivots in one corner and a green riparian strip along the east side |
| 5 | 451U_885L, Weld | 2.1°, flat 1.00, 0.7 km, 0.0027, 2023-02-27 winter | Rangeland and many irrigated pivots, with several farm or industrial facilities |

All 5 are flat, open plains with no forest, and the ranking makes sense for a first-pass screen. **One weakness:** ranks 4 and 5 have winter imagery, in which their irrigated pivots read as almost no dense vegetation; in summer those pivots are green. The "low vegetation" rank weight therefore favours cells whose only image is from winter. The answer flags snow risk, but the score doesn't account for it (Limitations, one image per cell). A possible fix, not in V1: don't credit low vegetation to a cell with `snow_risk`.

**Manual check 3 (Task 27, 2026-12-11).** Claude's first pass, confirmed by the owner the same day. `api/scripts/similarity_check.py` renders each reference site's fragment, with the plant's center marked, beside the best fragment of the 5 most similar cells across Colorado, leaving out the reference's own cell. The ranking is `similarity.top_k_cells` over the store's embeddings, the one `find_similar` uses. It writes `data/work/similarity_check.png` and `.md`, which are git-ignored. The imagery is Core-S2L2A true color at SigLIP's ×2.5 brightness, from each fragment's own date.

**First half: every reference fragment shows its plant.** All 4 show it under the mark: Comanche Solar and San Isabel Solar as dark panel blocks, Titan Solar as rows around the mark, and Cogentrix of Alamosa as a light gridded array beside its pivots. This repeats Task 12's visual check (`VISUAL_CHECK`) on the store's copy.

**Second half: do the top 5 look like the reference?**

| Reference (imagery) | What the reference shows | Top 5 (cosine) | Verdict |
|---|---|---|---|
| Titan Solar, Arapahoe (2022-01-23 winter) | Dryland fields on a section grid, cut by drainages | Elbert 440U_894L (0.970), Elbert 440U_896L (0.967), Pueblo 425U_915L (0.964), Bent 422U_904L (0.964), Morgan 449U_882L (0.963) | **5 of 5.** All eastern-plains fields and rangeland. The Pueblo cell is small-lot rural parcels by a river, and the Morgan cell has pivots |
| Cogentrix of Alamosa, Alamosa (2022-05-26 spring) | San Luis Valley center pivots, green and fallow | Saguache 421U_934L (0.982), Lincoln 432U_903L (0.972), Weld 448U_889L (0.972), Saguache 420U_933L (0.971), Costilla 415U_935L (0.969) | **5 of 5.** Three are San Luis Valley pivots. The Lincoln and Weld cells are plains rangeland and fields, the same family without the pivots |
| San Isabel Solar, Las Animas (2021-01-03 winter) | Brown rangeland with a creek and section roads | Washington 446U_882L (0.971), Morgan 446U_883L (0.970), Crowley 428U_903L (0.968), Las Animas 416U_926L (0.964), Eagle 440U_917L (0.955) | **3 of 5.** Crowley, Las Animas and Morgan are plains rangeland and fields. The #1 Washington cell is a snow-covered winter image, and the Eagle cell is mountain forest |
| Comanche Solar, Pueblo (2020-09-25 autumn) | Plains grassland, a river, and the power station and reservoir at the top edge | Mesa 434U_940L (0.954), El Paso 432U_910L (0.951), Mesa 435U_939L (0.949), El Paso 431U_911L (0.940), Delta 431U_940L (0.937) | **Weak.** The three Mesa and Delta cells are arid Western Slope badlands: bare ground, but not plains grassland. The two El Paso cells are Colorado Springs urban and industrial land, probably matching the station and the dark panel block |

**What it shows:**
- Similarity follows the landscape around a reference, as the Limitations say. It works best when farmland or rangeland fills the window (Titan, Cogentrix) and worst when the window mixes in industry (Comanche).
- Its scores also bunch tightly: the 5th match is within 0.02 of the 1st for every reference.
- **Two risks for the agent:**
  - A statewide search can return a snow-covered image or a forest cell (San Isabel's #1 and #5).
  - Comanche Solar finds cities and badlands.
- **Mitigations:**
  - The agent's searches run inside an area it resolved first, which keeps out the far Western Slope and the mountains for a plains question.
  - Every evidence card shows the fragment's date and season, so snow is visible.
- **No code change in V1.** Skipping `snow_risk` fragments in `find_similar` is listed under Out of Scope for the owner to decide.

## Boundaries

- **Always:**
  - Run `make test` before committing.
  - Keep `terrain.py`, `geo.py`, `similarity.py` and `ranking.py` free of I/O.
  - Return numbers from tools only; re-check evidence against the store in the validator.
  - Show the screening-only caveat and the attributions wherever results appear.
  - Record source revisions in `manifest.json` and in every response.
- **Ask first:**
  - Any dependency beyond those in Tech Stack.
  - Changing a threshold in `thresholds.py`, a per-query cap or the daily cap.
  - Adding a dataset or a tool, or turning on text search.
  - Changing the eval pass bar or removing a case.
  - Extending coverage beyond Colorado.
- **Never:**
  - Call Hugging Face, or download dataset files, at request time.
  - Let the model invent a cell id, a value or a data source; an answer that does is cut down by the validator, not passed through.
  - Describe a cell as buildable, permitted, connectable, "suitable" without "candidate," or engineering-grade.
  - Expose a provider key, the Supabase secret key or raw access keys to the browser or to logs.
  - Redistribute dataset files without the license and attribution their cards require.
  - Present nighttime light as a measure of grid capacity or load.

## Success Criteria

1. Task 1's probe has run, and Open Questions 1–6 are answered in this spec with the source of each answer.
2. `make extract` builds the store for every Colorado cell from pinned dataset revisions, and a rerun gives byte-identical Parquet.
3. The flagship question returns at least 5 candidates that meet every constraint in the interpretation, with evidence that matches the store.
4. The eval suite scores at least 22 of 24 on the chosen default model, with results committed and checked by CI's eval gate.
5. Median cost per live question is $0.01 or less and p95 latency is 20 s or less on the eval suite, measured from Logfire.
6. Every live answer and eval run appears in Logfire with tool spans, token counts and cost.
7. The public demo is deployed: examples load without a model call, the per-IP limit and daily cap work (tested live once each), and an access key raises the limit.
8. The UI shows interpretation, candidates on the map, the evidence card, steps, usage, the caveat and the attributions.
9. `make test` passes locally and in CI; the eval gate passes on `main`.
10. The README has the architecture diagram, the demo GIF, and the cost and model-choice notes below.
11. Manual checks 1–3 are done and recorded here.

## README and Demo

- **Architecture diagram** (`docs/architecture.svg`): Major TOM on Hugging Face → one-time extraction → Parquet + DuckDB store in a Modal Volume → FastAPI + Pydantic AI agent on Modal (tools, validator, usage limits) → Vue + Mapbox on Railway; Logfire beside the backend; Supabase for usage; the eval gate in GitHub Actions over committed results.
- **60-second demo** (`docs/demo.mp4`, and `docs/demo.gif` for the README): type the flagship question → steps appear → candidates on the map → open the top cell's evidence card → open the steps list → show the usage line. Recorded on the deployed site, not locally.
  - *Recorded by a script (owner, 2026-12-11):* `web/demo/record.ts` (`make demo`, run through the `record-demo` skill in `.claude/skills/`) drives the deployed site with Playwright and asks the question live, which costs about $0.003 a take. It draws captions and a pointer into the page, so they're part of the video; a headless recording has no cursor.
  - The agent's run is sped up to about 3 s, and the spinner keeps the real seconds. Captions state no numbers, because a live run's numbers change.
  - It also writes the captions as `docs/demo.vtt` and `docs/demo-transcript.md`, with the run's usage line.
  - `DEMO_DRY_RUN=1` rehearses for free: the browser answers `/scout` with the stored flagship example.
  - ffmpeg (libx264) makes the mp4 and the GIF. It's a tool on the recording machine, not a project dependency.
  - **The README shows the GIF inline and links it to the mp4 and the transcript.** GitHub plays an mp4 inline only when it's uploaded as an attachment, not when it's committed. The GIF is 800 px wide at 6 fps, about 8 MB.
  - *First recording (2026-12-11):* 53 s long, $0.0026 and 9.4 s on the server with Haiku 5.5. An earlier take stopped at the 25 s wall-time cap with no usage, a slow moment at the provider, and wrote nothing.
- **Cost and model choice:** a table from `evals/results/` with each candidate model's score out of 24, median cost, p50 and p95 latency, and the date prices were read; which model is the default and why; what the daily cap and per-query caps are.
  - *Generated in Task 27:* `evals/readme_table.py` (`make readme-table`) writes the table between two markers in `README.md`. It has one row per model and thinking level, from that level's latest results file, with the number of runs and a link to the file.
  - The median cost is taken over each case's cost. The date prices were read comes from the Prices line in Model and Cost, so the README can't disagree with this spec.
  - `api/tests/test_readme.py` fails when the committed table is out of date, so a change that adds a results file runs `make readme-table` too. It also fails when the README's Limitations differ from this spec's.
- **Evals:** what the suite checks, how to run it, and the current score with a link to the latest results file.
- **Data and licenses:** each dataset with its card link, license, year or revision, and attribution; what the extraction keeps and what it throws away.
- **Limitations** (below), word for word.

## Limitations

These go in the README and, in short form, in the UI caveat.

- **Nighttime light is a proxy.** Lit areas mark towns, roads with lighting, industry and oil and gas flaring. They don't show transmission lines, substations or spare grid capacity, and some infrastructure is dark. Each cell's VIIRS layer is an annual median from one year between 2016 and 2023, which varies by cell, so neighboring cells can show different years; its native resolution is far coarser than the 10 m grid it's delivered on. Only Colorado's lit blocks are in the store, so near the state line `dev_distance_km` can be overstated when the nearest town is across the border (Task 9).
- **30 m surface model.** Copernicus DEM is a surface model, so trees and buildings count as terrain. At 30 m it smooths small features, and slope over forest canopy or towns is not ground slope.
- **Similarity finds landscapes, not solar plants.** A reference plant's fragment matches land that looks like its surroundings. Only 4 Colorado plants make usable references: the others were built after their imagery, sit in cells without embeddings, or don't dominate a 3.84 km window.
- **Similarity covers 92% of cells.** 213 cells have no usable SigLIP embedding (see Probe Results) and are never returned by `find_similar`.
- **One image per cell.** Core-S2L2A has one acquisition per cell, and its date varies from cell to cell (2016–2023); about a quarter of Colorado's images are from December–February. Snow, cloud remnants, a season's crop cycle or construction after the image date can all change NDVI and similarity. Every evidence card shows the imagery date and season. Above 2,700 m, snow lingers into May and returns in November, so those images carry `snow_risk` too.
- **NDVI isn't land cover.** Dense vegetation can be forest, irrigated cropland or a wet pasture. The agent says "dense vegetation," never "forest." The reverse also happens: pinyon-juniper woodland, which the USGS NLCD counts as forest, has NDVI close to rangeland, so a "little dense vegetation" cell on the Western Slope can still hold scattered trees.
- **Cells are about 10 km across.** A good cell means part of it may be worth a look. Distances to lit areas are measured from cell centers.
- **Not covered at all in V1:** grid interconnection, transmission, land ownership and price, zoning and permitting, protected areas, wildlife, water, flood zones, soils, and the solar resource itself (irradiance varies little across eastern Colorado, but it isn't measured here).

## Out of Scope (Deferred)

- **Grid interconnection data:** no queue, substation or capacity data in V1.
- **Engineering-grade siting:** no layout, yield, cost or setback analysis, now or later.
- **Text-to-image search:** stays out until the embedding check in Agent and Tools passes.
- **Sub-cell candidates:** ranking 1 km blocks instead of 10 km cells.
- **Streaming steps** to the UI while the agent runs.
- **Geocoding** arbitrary place names; V1 knows counties and a few presets.
- **Saved searches, accounts, sharing a result by link.**
- **Imperial units toggle.**
- **An LLM judge for reasoning quality** in the evals.
- **Live evals in CI:** run the suite in GitHub Actions behind a protected environment (the owner approves each run) with a dedicated, spend-capped provider key, once the store has a source the job may read. V1 gates committed results instead (Evals, CI).
- **Skip snow-covered fragments in similarity:** leave fragments of cells with `snow_risk` out of `find_similar`'s results, or out of its references, since snow matched a winter plains reference in Manual check 3. This changes a tool, so the owner decides.
- **No low-vegetation credit for winter imagery:** in ranking, don't credit low dense vegetation to a cell with `snow_risk`, whose irrigated fields can read as bare (Manual check 2).
- **Comparing other providers' models:** a Gemini Flash and an OpenAI mini model through the same `make evals MODEL=<id>`. Deferred by the owner (2026-12-11) to avoid funding those platforms for a personal project.
- **One consistent nighttime-light year:** EOG's annual VNL 2024 for every cell, instead of Major TOM's per-cell years. Deferred because it adds a dataset and a registration step (Checkpoint 1).

## Future

- **Interconnection queue data:** Lawrence Berkeley National Lab publishes "Queued Up," an annual dataset of projects seeking transmission interconnection (2026 edition, covering the end of 2025: [publication page](https://eta-publications.lbl.gov/publications/queued-2026-edition-characteristics)). To verify before planning: whether project locations are given at county or finer level, the license, and the download format. If usable, a `queue_context` tool reports queued solar capacity by county.
- **Transmission lines and substations:** a public line dataset (source and license to verify) for a "distance to transmission" tool, which would replace much of what nighttime light stands in for.
- **Protected and excluded land:** federal and state protected areas as an exclusion filter.
- **Solar resource:** irradiance per cell from a public source.
- **Wind siting:** the same agent with wind-relevant tools (ridge exposure from the DEM, a wind resource layer).
- **Other states:** a new extract per state through the same pipeline; the `Lat`/`Lon` bounds become per-extract configuration.
- **Other Major TOM layers:** Core-S1RTC (SAR) for cloud-free surface texture, and UniverSat or DINOv2 embeddings compared against SigLIP for similarity.

## Decisions (proposed defaults, for approval)

1. **Store:** Parquet files with DuckDB views, read-only in a Modal Volume. No Postgres for cell data. *Default proposed; the alternative is PostGIS in Supabase, which adds a network hop and cost for a static 200 MB dataset.*
2. **Candidate unit:** the 10 km Major TOM cell, with fragment-level evidence for similarity. *Default proposed; sub-cell blocks are deferred.*
3. **Vegetation from Core-S2L2A in V1:** NDVI from B04, B08 and `cloud_mask`, reading only those columns. *Confirmed at Checkpoint 1: an 11 GB one-time read of three columns, done resumably. The fallback (drop the vegetation tool and list "vegetation" under `not_evaluated`) is no longer needed.*
4. **Vector search:** a numpy matrix in memory (about 25,000 × the embedding dimension, under 150 MB as float32) over DuckDB `vss`. *Default proposed; simpler, and fast enough at this size.* *Measured in Task 11: 22,111 × 1,152 float32 is 101.9 MB, loads in 0.2 s, and a search over all of Colorado takes about 20 ms.*
5. **Places:** counties and presets from `regions.json`, no geocoding service. *Default proposed; keeps runs deterministic and evals stable.*
6. **Usage and keys in Supabase:** reuses the existing stack and makes spend queryable with SQL. *Default proposed; the alternative is a Modal Dict, with no SQL history.*
7. **Default model:** chosen in Task 18 by eval score and cost, from the candidates in Model and Cost. **Confirmed (owner, 2026-12-11, Checkpoint 5):** Claude Haiku 5.5 with thinking off (Model and Cost). Only Claude models were compared.
8. **Directory names:** `api/` and `web/`. *Default proposed; rename before Task 2 if you'd rather use project-specific names, as Saka Wilderness does with `green/` and `gates/`.*
9. **Name:** the repository is already public as `solar-site-scout`. Keep `sitescout` as the package name until approval, then decide on Plainsight or another name before the demo is deployed or announced. A rename later means renaming the repository, the package and the Modal app.

## Open Questions

1. **Grid-cell ids across datasets.** Core-DEM uses `990D_37L`; the VIIRS index uses `MT10_696D_231L` with separate 100 km and 1000 km codes; SigLIP has `grid_cell` plus `grid_row_u` and `grid_col_r`. Is `MT10_` just a prefix on the same 10 km id, so the datasets join on the stripped form? *Task 1.* **Answered (Task 1):** yes. The VIIRS `id` without `MT10_` equals `grid_cell` in DEM, S2L2A and SigLIP for all 2,676 Colorado cells, and centers agree within 0.002°. The normalized form matches the `CellId` pattern unchanged.
2. **Finding Colorado's rows without scanning terabytes.** The VIIRS index gives cell ids and bounding boxes. For Core-DEM and Core-S2L2A, does the `metadata` subset map `grid_cell` to a shard and row (the cards don't say)? For SigLIP, can `centre_lat`/`centre_lon` be filtered with Parquet column projection and range reads rather than a 48.8 GB download? *Task 1.* **Answered (Task 1):** DEM and S2L2A, yes: `metadata.parquet` gives `parquet_url` and `parquet_row`, and each row is its own row group. VIIRS: the index gives a byte range inside a zip. SigLIP: the files follow S2 shard numbers, so Colorado is in two files, but with one row group and no page index the embedding column is read whole (2.0 GB for both files, not 48.8 GB). See Probe Results.
3. **Licenses and share-alike.** Three of the four cards are tagged CC BY-SA 4.0, and the DEM card adds "all rights reserved" for Copernicus WorldDEM-30. Does serving per-cell statistics derived from these data, and publishing the extracted Parquet, require releasing those under CC BY-SA? Can the store be published at all, or only the extraction code? What exact attribution does each source want? The org page names no license, so each card's tag is the only statement found so far. **The repository is already public,** so this must be settled before any derived data is committed, attached to a release or served by the deployed demo. Until then `data/`, the fixtures in `api/tests/fixtures/` and `evals/results/` stay out of git or hold no per-cell values (the `.gitignore` already keeps `data/` out). *Task 1, before anything derived from the datasets is published; ask the Major TOM maintainers if the cards don't settle it.* **Still open after Task 1:** the cards confirm the tags above and the DEM notice, and say nothing about derived statistics. The recorded fixtures stay git-ignored. The owner decides at Checkpoint 1 whether to ask the maintainers now or before Checkpoint 4. **The demo video is an exception (owner, 2026-12-11):** `docs/demo.mp4` and `docs/demo.gif` are committed although they show per-cell values, because the live site already shows the same values publicly. The exception covers only the demo files; everything else derived from the datasets stays out of git until this question is settled.
4. **File formats in detail.** The DEM GeoTIFF's exact CRS tag and pixel layout, whether `DEM` bytes open in rasterio without extra steps, the S2L2A band encoding (scale and offset to reflectance), and the VIIRS patch format inside its shards. *Task 1, from the recorded fixtures.* **Answered (Task 1):** see Probe Results, Formats. All three are single-band GeoTIFFs in the cell's UTM zone that open directly in rasterio. S2L2A reflectance needs the per-baseline offset rule.
5. **Embedding dimension and fragments per cell.** The SigLIP viewer shows about 1,150 values per embedding, and the row count suggests 9 fragments per cell. Confirm both, and whether any cell has embeddings from more than one date. *Task 1.* **Answered (Task 1):** 1,152 dimensions; 9 fragments per cell (3 cells in the probed file have 36); one date per cell, the same as its S2L2A product.
6. **What `admin:district` holds in the VIIRS index.** If it's the county, `regions.json` comes from the index; if not, county outlines come from the US Census (public domain). *Task 1.* **Answered (Task 1):** it's the county. 63 of 64 Colorado counties appear (no cell center in Broomfield), and 6 border cells carry Wyoming counties. Accepted Change 4 handles them.
7. **Thresholds.** `LIT_MIN_RADIANCE`, `DENSE_VEG_NDVI` and the "flat" default need calibrating on known Colorado places. *Tasks 7, 8 and 10, recorded in `thresholds.py`.* **Answered for lighting (Task 8):** `LIT_MIN_RADIANCE` is 0.6 nW/cm²/sr. 144 of 148 towns over 1,000 people show as lit, and 69 of 70 rangeland samples don't. Across all remote flat blocks, no composite year has more than 0.7% falsely lit, although background radiance rises from 2016 to 2023. That gives 21,733 lit blocks. **Answered for flatness (Task 7):** the default keeps 82% of eastern Colorado and none of the Front Range mountain cells. **Answered for vegetation (Task 10):** `DENSE_VEG_NDVI` is 0.4. Against USGS NLCD 2021 land cover on 36 cells with June–September imagery, it counts 84% of forest and 12% of rangeland 30 m blocks as dense, and puts all 10 mostly forested sample cells over the 0.2 "unforested" limit and all 8 open ones under it. The calibration also found snow in mountain spring imagery, which `snow_risk` now flags.
8. **Reference solar farms.** Which public source gives Colorado plant coordinates and in-service years (EIA-860 is the likely one; license and format to verify), and does each plant's fragment imagery date fall after its construction? A reference imaged before it was built would make similarity search find bare land. *Task 12.* **Answered (Task 12):** the USGS U.S. Large-Scale Solar Photovoltaic Database (USPVDB), public domain, read through its API (`https://energy.usgs.gov/api/uspvdb/v1/projects`, accessed 2026-12-10). It gives each project's center, in-service year, capacity, area and EIA plant id, as JSON rather than EIA-860's Excel. Of Colorado's 156 projects, 18 are ground-mounted PV of at least 0.6 km². 6 were imaged in or before their in-service year, 4 aren't inside any fragment window with an embedding (three in the San Luis Valley), and 4 fail the visual check (panels at a window's edge, or no arrays visible). 4 are kept: Comanche Solar (Pueblo), Titan Solar (Arapahoe), Cogentrix of Alamosa and San Isabel Solar (Las Animas). Plants of 0.25–0.6 km² were checked too: none dominates its window.
9. **Text search.** Does the stock SigLIP checkpoint reproduce a stored image embedding (cosine ≥ 0.99), and what are the text encoder's cold start and memory on Modal? *Stretch; after V1.*
10. **Model prices and the eval bar.** Are $0.01 median and 22 of 24 the right targets once real runs exist? *Revisit at Task 18.*
11. **Is the 2024 VIIRS year right for all cells,** or should the extract keep 2016 too, to show growth? *V1 keeps 2024 only unless the owner asks.* **Superseded by Task 1:** there is no 2024 layer for Colorado; each cell has one year from 2016–2023. See Accepted Change 1.
