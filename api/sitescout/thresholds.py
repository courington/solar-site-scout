"""Every threshold sitescout uses, each with where it came from.

Changing a value here is a spec change (SPEC.md, Definitions): update the spec first,
and ask the owner before changing a threshold or a cap. Each constant has a comment
directly above it starting with "Source:"; tests/test_thresholds.py enforces that.
"""

# ---------------------------------------------------------------- coverage

# Source: SPEC.md Extraction step 1 (Colorado's bounding box). Also bounds the Lat/Lon types in models.py.
CO_MIN_LAT = 37.0
# Source: SPEC.md Extraction step 1.
CO_MAX_LAT = 41.0
# Source: SPEC.md Extraction step 1.
CO_MIN_LON = -109.05
# Source: SPEC.md Extraction step 1.
CO_MAX_LON = -102.05
# Source: owner decision 2026-12-10 (Task 6). Six Colorado cells have centers up to 0.0046 deg north of
# 41 N (Task 5), outside the Lat type; a bbox edge on a Colorado bound reaches this far past it.
STATE_LINE_TOLERANCE_DEG = 0.01

# ---------------------------------------------------------------- terrain

# Source: SPEC.md Definitions, "Flat". sitescout's screening default, not an engineering standard;
# the agent states the threshold it used. Checked in Task 7 (2026-12-10) on the real store, applied as
# slope_p90_deg <= 5.0 and flat_fraction >= 0.6:
#   eastern Colorado preset                     817 / 996 cells kept (82%)
#   San Luis Valley preset                       55 / 187 kept (29%; the counties include mountain edges)
#   Front Range mountains (all 29 cells of Clear Creek, Gilpin, Teller)   0 / 29 kept; their slope_p90_deg
#     runs 14.2 (433U_913L, Teller) to 36.3 (441U_908L, Clear Creek)
#   all of Colorado                             974 / 2,676 kept (36%)
# The default keeps the Eastern Plains and drops the Front Range, as intended.
FLAT_MAX_DEG = 5.0
# Source: SPEC.md Definitions, "Flat" (flat_fraction >= 0.6 unless the user gives a number).
# Task 7 note: with slope_p90_deg <= 5.0, at least 90% of a cell is at or under 5 degrees, so this limit
# can't bind at the default; every cell kept above has flat_fraction >= 0.90. It matters only when a
# question raises the slope limit.
FLAT_MIN_FRACTION = 0.6
# Source: SPEC.md Definitions, south_fraction (only pixels at least this steep have a meaningful aspect).
SOUTH_MIN_SLOPE_DEG = 2.0
# Source: SPEC.md Definitions, south_fraction (aspect 135-225 degrees counts as south-facing).
SOUTH_ASPECT_MIN_DEG = 135.0
# Source: SPEC.md Definitions, south_fraction.
SOUTH_ASPECT_MAX_DEG = 225.0
# Source: Core-DEM card and Task 1 probe (nodata is set to -32767 in each GeoTIFF).
DEM_NODATA = -32767.0

# ---------------------------------------------------------------- development

# Source: calibrated in Task 8 (2026-12-10), nW/cm2/sr of a 1 km block's mean annual median radiance;
# full evidence in data/work/lit_calibration.json (extract.lit_calibration).
#   Lit samples: all 148 Colorado incorporated places over 1,000 people (2020 Census base) whose
#     Gazetteer internal point lies in a block grid (Leadville's is 1.06 km from the nearest block center,
#     in a gap between two cells' grids), at the nearest 1 km block, from every composite year 2016-2023.
#   Unlit samples: 70 rangeland blocks, 10 per composite year, drawn with a fixed seed from flat cells at
#     least 25 km from any Census place.
#   At 0.6: 144 / 148 towns lit (97%); missed Minturn 0.32, Winter Park 0.49, Keenesburg 0.52, Fraser 0.59
#     (mountain-valley and small plains towns whose center block is dim). 69 / 70 rangeland blocks unlit;
#     missed 455U_883L block 18 (40.94 N, 104.78 W, Weld County near the Wyoming line, 0.85).
#   Why 0.6 and not the sample optimum 0.45 (147 / 148, 69 / 70): background radiance rises by composite
#     year (median block 0.08 in 2016, 0.40 in 2023). Over all 25,062 flat blocks 25 km or more from any
#     Census place, 0.45 marks 3.0% lit in 2023; 0.6 keeps every year at or under 0.7%. Higher values
#     lose more towns for little gain (0.9: 141 / 148 towns, 0.5% at most).
#   At 0.6 the store has 21,733 lit blocks in 922 cells.
LIT_MIN_RADIANCE: float | None = 0.6
# Source: SPEC.md Definitions, "Lit block" (1 km blocks inside each 10 m VIIRS patch).
LIT_BLOCK_KM = 1.0

# ---------------------------------------------------------------- vegetation

# Source: calibrated in Task 10 against USGS NLCD 2021 land cover; owner approved 2026-12-10.
#   Evidence (extract/veg_calibration.py, data/work/veg_calibration.json): 36 cells sampled by elevation
#   band (seed 20261210) with June-September imagery under 5% cloud; Sentinel-2 NDVI averaged to 30 m blocks
#   whose 3 x 3 NLCD neighborhood is one class. Best balanced accuracy, forest (41-43) dense against shrub and
#   grassland (52, 71) not: 0.38 (0.861); 0.4 scores 0.860.
#   At 0.4: 84% of forest blocks and 12% of rangeland blocks are dense (0.5: 70% and 5%). Every threshold
#   from 0.38 to 0.5 puts all 10 mostly forested sample cells over the 0.2 "unforested" limit and all 8
#   open ones at or under it; 0.35 lets 2 open cells over. Above 2,700 m with June-August imagery, 0.4
#   reads 17 of 112 cells as unforested (0.5: 31).
#   Limits: pinyon-juniper woodland is NLCD forest but reads like rangeland (forest median NDVI 0.22 below
#   1,800 m), and snow hides vegetation (see SNOW_RISK_MIN_ELEVATION_M).
DENSE_VEG_NDVI = 0.4
# Source: SPEC.md Definitions, "Unforested" (dense_veg_fraction <= 0.2; worded as "little dense vegetation").
UNFORESTED_MAX_DENSE_FRACTION = 0.2
# Source: SPEC.md Definitions, NDVI statistics (a cell under this clear fraction has null vegetation).
MIN_CLEAR_FRACTION = 0.5
# Source: Task 1 probe (Core-S2L2A metadata nodata of 1.0 marks an empty product; 0.99 allows rounding).
S2_EMPTY_NODATA = 0.99
# Source: SPEC.md Definitions, imagery_season (meteorological winter: December-February).
WINTER_MONTHS = (12, 1, 2)
# Source: Task 10 calibration, owner approved 2026-12-10. Above 2,700 m, 0.4 reads 118 of 134 cells with
# March-May imagery as unforested (June-August: 17 of 112), and 18 of 53 with November imagery: snow.
# snow_risk marks winter imagery anywhere and November-May imagery at or above this elevation.
SNOW_RISK_MIN_ELEVATION_M = 2700.0
# Source: as SNOW_RISK_MIN_ELEVATION_M (the months that carry snow risk at elevation).
SNOW_SEASON_MONTHS = (11, 12, 1, 2, 3, 4, 5)

# ---------------------------------------------------------------- similarity

# Source: Task 11 extraction. In Core-S2RGB-SigLIP, 1,724 Colorado fragments in 197 cells hold one identical
# vector and 245 in 33 cells another (mostly empty products), whatever each cell's imagery shows; 189 cells have
# all 9 windows on the first. No two places give identical embeddings, so a vector found in this many cells
# carries no information and would score 1.0 against any reference holding it: those fragments are dropped.
SHARED_VECTOR_MIN_CELLS = 3
# Source: Core-S2RGB-SigLIP window geometry (384 px at 10 m: half its diagonal is 2.72 km). A reference point
# farther than this from every fragment center isn't inside any window, so find_similar refuses it.
FRAGMENT_REACH_KM = 2.72
# Source: as FRAGMENT_REACH_KM: a window is 3.84 km square, so a point is inside it within 1.92 km of the center
# east-west and north-south. Reference sites must be inside their fragment's window, not just near it.
FRAGMENT_HALF_SIDE_KM = 1.92

# ---------------------------------------------------------------- agent and answers

# Source: SPEC.md Agent and Tools (rank_cells and describe_cells cap at 10 cells).
MAX_CANDIDATES = 10
# Source: SPEC.md Model and Cost, per-query budget (hard cap; the run stops).
MAX_MODEL_REQUESTS = 10
# Source: SPEC.md Model and Cost, per-query budget (hard cap). Raised from 40,000 in Task 18 (owner, 2026-12-10):
# a full 6-request flow resends ~6,000 tokens of prompt and schemas each time, and cached tokens count too.
MAX_TOTAL_TOKENS = 80_000
# Source: SPEC.md Model and Cost, per-query budget (hard cap, USD).
MAX_COST_USD = 0.03
# Source: SPEC.md Model and Cost, per-query budget (hard cap, seconds).
MAX_WALL_SECONDS = 25
# Source: SPEC.md Model and Cost, per-query budget (median target; reported, not enforced).
TARGET_MODEL_REQUESTS = 6
# Source: SPEC.md Model and Cost (median target). Raised from 15,000 in Task 18 (owner, 2026-12-10).
TARGET_TOTAL_TOKENS = 45_000
# Source: SPEC.md Model and Cost (median target, USD).
TARGET_COST_USD = 0.01
# Source: SPEC.md Model and Cost (median target, seconds).
TARGET_WALL_SECONDS = 8

# ---------------------------------------------------------------- spend control (SPEC.md Deployment)

# Source: SPEC.md Deployment and Spend Control, step 2 (live questions per hour per IP without a key).
PER_IP_PER_HOUR = 5
# Source: SPEC.md Deployment and Spend Control, step 3 (live questions per hour with an access key).
ACCESS_KEY_PER_HOUR = 50
# Source: SPEC.md Deployment and Spend Control, step 4 (default; overridden by DAILY_SPEND_CAP_USD).
DEFAULT_DAILY_SPEND_CAP_USD = 3.0
# Source: SPEC.md Evals, CI (a live eval run spends at most this, USD).
EVAL_RUN_CAP_USD = 1.0
# Source: SPEC.md API Contract (question length, characters).
QUESTION_MIN_CHARS = 10
# Source: SPEC.md API Contract.
QUESTION_MAX_CHARS = 500
