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

# Source: SPEC.md Definitions, "Lit block". UNCALIBRATED: set in Task 8 so Colorado's incorporated
# towns over about 1,000 people show as lit and open rangeland does not. None until then, so any
# code that uses it before calibration fails loudly.
LIT_MIN_RADIANCE: float | None = None
# Source: SPEC.md Definitions, "Lit block" (1 km blocks inside each 10 m VIIRS patch).
LIT_BLOCK_KM = 1.0

# ---------------------------------------------------------------- vegetation

# Source: SPEC.md Definitions, NDVI statistics ("0.5 to start"). To be calibrated in Task 10 on known
# forest, irrigated-field and rangeland cells.
DENSE_VEG_NDVI = 0.5
# Source: SPEC.md Definitions, "Unforested" (dense_veg_fraction <= 0.2; worded as "little dense vegetation").
UNFORESTED_MAX_DENSE_FRACTION = 0.2
# Source: SPEC.md Definitions, NDVI statistics (a cell under this clear fraction has null vegetation).
MIN_CLEAR_FRACTION = 0.5
# Source: Task 1 probe (Core-S2L2A metadata nodata of 1.0 marks an empty product; 0.99 allows rounding).
S2_EMPTY_NODATA = 0.99
# Source: SPEC.md Definitions, imagery_season (meteorological winter: December-February).
WINTER_MONTHS = (12, 1, 2)

# ---------------------------------------------------------------- agent and answers

# Source: SPEC.md Agent and Tools (rank_cells and describe_cells cap at 10 cells).
MAX_CANDIDATES = 10
# Source: SPEC.md Model and Cost, per-query budget (hard cap; the run stops).
MAX_MODEL_REQUESTS = 10
# Source: SPEC.md Model and Cost, per-query budget (hard cap).
MAX_TOTAL_TOKENS = 40_000
# Source: SPEC.md Model and Cost, per-query budget (hard cap, USD).
MAX_COST_USD = 0.03
# Source: SPEC.md Model and Cost, per-query budget (hard cap, seconds).
MAX_WALL_SECONDS = 25
# Source: SPEC.md Model and Cost, per-query budget (median target; reported, not enforced).
TARGET_MODEL_REQUESTS = 6
# Source: SPEC.md Model and Cost (median target).
TARGET_TOTAL_TOKENS = 15_000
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
