"""Build the synthetic 20-cell fixture store that tool tests run against (plan, Architecture Decision 2).

Run from api/:  uv run python -m tests.fixtures.build_fixture_store
Writes tests/fixtures/store/. The output is committed; test_fixture_store.py checks it matches this script.

Nothing here comes from Major TOM. Cells sit in four real counties (names are public Census data) at
made-up grid positions, five per county in a west-to-east row, so every test can predict which cells
an area or a filter keeps. Later tasks add their columns (terrain, development, vegetation) here.
"""

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from extract.cells import polygon_wkb
from extract.regions import Preset, build_regions
from extract.siglip import schema as siglip_schema

STORE_DIR = Path(__file__).resolve().parent / "store"

# (county, first grid row, first grid column, center lat of the row, west-most center lon, UTM zone EPSG)
COUNTIES = (
    ("Alamosa", 416, 923, 37.55, -106.05, "EPSG:32613"),
    ("Lincoln", 436, 896, 39.20, -103.95, "EPSG:32613"),
    ("Mesa", 432, 940, 39.05, -108.75, "EPSG:32612"),
    ("Weld", 450, 902, 40.45, -104.75, "EPSG:32613"),
)
CELLS_PER_COUNTY = 5
STEP_DEG = 0.12  # spacing between neighboring cell centers, about 10 km
HALF_SIDE_DEG = 0.048  # footprint half-width, about 5 km

# Terrain per county, west to east: (slope_p90_deg, flat_fraction, south_fraction); None = no terrain data.
# Chosen so the default "flat" filter (p90 <= 5.0, flat >= 0.6) has exact edge cases: Lincoln's middle cell
# sits on both limits and is kept; Mesa's east-most misses flat_fraction by 0.01; Weld's middle has no data.
TERRAIN: dict[str, list[tuple[float, float, float] | None]] = {
    "Alamosa": [(14.0, 0.30, 0.30), (6.5, 0.55, 0.20), (3.0, 0.85, 0.05), (2.0, 0.95, 0.02), (1.5, 0.97, 0.01)],
    "Lincoln": [(3.5, 0.90, 0.08), (2.8, 0.95, 0.05), (5.0, 0.60, 0.20), (4.2, 0.75, 0.12), (2.2, 0.97, 0.03)],
    "Mesa": [(22.0, 0.10, 0.35), (18.0, 0.15, 0.30), (9.0, 0.40, 0.25), (6.0, 0.55, 0.22), (4.8, 0.59, 0.18)],
    "Weld": [(4.0, 0.70, 0.10), (3.0, 0.88, 0.06), None, (2.5, 0.92, 0.04), (7.5, 0.50, 0.15)],
}
# Distance from each cell's center to the nearest lit block, km, west to east; None = no development data.
# Mesa's row puts cells just under, on and just over 10 km; Mesa's west-most cell has no data.
DEV_DISTANCE_KM: dict[str, list[float | None]] = {
    "Alamosa": [30.0, 15.0, 6.0, 2.0, 0.9],
    "Lincoln": [12.0, 8.5, 3.2, 0.8, 25.0],
    "Mesa": [None, 22.0, 9.9, 10.0, 10.1],
    "Weld": [0.6, 1.5, 4.0, 10.0, 18.0],
}
ELEVATION_M = {"Alamosa": 2300.0, "Lincoln": 1650.0, "Mesa": 1900.0, "Weld": 1500.0}
# Mesa's west-most cell sits high in the mountains, so its April imagery carries snow risk.
ELEVATION_OVERRIDE_M = {("Mesa", 0): 2950.0}


def terrain_columns(county: str, i: int) -> dict[str, Any]:
    t = TERRAIN[county][i]
    if t is None:
        return {
            "slope_mean_deg": None,
            "slope_p90_deg": None,
            "flat_fraction": None,
            "south_fraction": None,
            "elevation_mean_m": None,
            "valid_fraction": 0.0,
            "terrain_note": "no valid pixels",
        }
    p90, flat, south = t
    return {
        "slope_mean_deg": round(p90 / 2, 2),
        "slope_p90_deg": p90,
        "flat_fraction": flat,
        "south_fraction": south,
        "elevation_mean_m": ELEVATION_OVERRIDE_M.get((county, i), ELEVATION_M[county] + 10 * i),
        "valid_fraction": 1.0,
        "terrain_note": None,
    }


# Vegetation per cell, west to east: (dense_veg_fraction, ndvi_median, clear_fraction, imagery_date).
# dense_veg_fraction None = null vegetation: Lincoln's east-most product is empty and Mesa's fourth cell is
# under the 0.5 clear fraction. Five kept-at-0.2 cells have December-February imagery,
# and Mesa's west-most cell has snow-risk April imagery.
VEGETATION: dict[str, list[tuple[float | None, float | None, float, str]]] = {
    "Alamosa": [
        (0.05, 0.18, 0.99, "2021-01-15"),
        (0.35, 0.41, 1.0, "2022-07-08"),
        (0.10, 0.22, 1.0, "2022-07-08"),
        (0.20, 0.30, 0.97, "2019-12-03"),
        (0.45, 0.52, 1.0, "2022-07-08"),
    ],
    "Lincoln": [
        (0.02, 0.15, 1.0, "2019-06-03"),
        (0.01, 0.12, 1.0, "2019-06-03"),
        (0.19, 0.28, 0.95, "2020-02-11"),
        (0.03, 0.16, 1.0, "2019-06-03"),
        (None, None, 0.0, "2018-09-14"),
    ],
    "Mesa": [
        (0.05, 0.10, 0.9, "2021-04-20"),  # snow on a mountain cell in April: reads as unforested
        (0.50, 0.48, 0.9, "2021-08-20"),
        (0.25, 0.33, 0.8, "2021-08-20"),
        (None, None, 0.3, "2021-08-20"),
        (0.12, 0.24, 1.0, "2023-01-30"),
    ],
    "Weld": [
        (0.30, 0.38, 1.0, "2022-06-14"),
        (0.15, 0.26, 1.0, "2022-06-14"),
        (0.05, 0.17, 1.0, "2017-12-22"),
        (0.21, 0.31, 1.0, "2022-06-14"),
        (0.04, 0.16, 1.0, "2022-06-14"),
    ],
}
SNOW_SEASON_MONTHS = (11, 12, 1, 2, 3, 4, 5)
SEASON_BY_MONTH = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring"}
SEASON_BY_MONTH |= {6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}


def vegetation_columns(county: str, i: int) -> dict[str, Any]:
    dense, median, clear, date = VEGETATION[county][i]
    note = None
    if dense is None:
        note = "empty product (metadata nodata 1.00)" if clear == 0.0 else None
    return {
        "ndvi_median": median,
        "dense_veg_fraction": dense,
        "clear_fraction": clear,
        "imagery_date": date,
        "imagery_season": SEASON_BY_MONTH[int(date[5:7])],
        "snow_risk": SEASON_BY_MONTH[int(date[5:7])] == "winter"
        or (int(date[5:7]) in SNOW_SEASON_MONTHS and (county, i) in ELEVATION_OVERRIDE_M),
        "veg_note": note,
    }


def development_columns(county: str, i: int) -> dict[str, Any]:
    km = DEV_DISTANCE_KM[county][i]
    if km is None:
        return {
            "radiance_mean": None,
            "radiance_p95": None,
            "lit_fraction": None,
            "dev_distance_km": None,
            "viirs_note": "unreadable GeoTIFF: fixture",
        }
    lit_fraction = 0.2 if km < 1.0 else 0.0  # only cells with a lit block of their own are under 1 km
    return {
        "radiance_mean": round(0.3 + 10 * lit_fraction, 2),
        "radiance_p95": round(0.4 + 40 * lit_fraction, 2),
        "lit_fraction": lit_fraction,
        "dev_distance_km": km,
        "viirs_note": None,
    }


PRESETS = (
    Preset("eastern Colorado", "fixture: Lincoln and Weld counties", ("Lincoln", "Weld")),
    Preset("San Luis Valley", "fixture: Alamosa County", ("Alamosa",)),
    Preset("Western Slope", "fixture: Mesa County", ("Mesa",)),
)


def fixture_cells() -> list[dict[str, Any]]:
    cells = []
    for county, row, col, lat, west_lon, crs in COUNTIES:
        for i in range(CELLS_PER_COUNTY):
            lon = round(west_lon + i * STEP_DEG, 4)
            ring = [
                (lon - HALF_SIDE_DEG, lat - HALF_SIDE_DEG),
                (lon + HALF_SIDE_DEG, lat - HALF_SIDE_DEG),
                (lon + HALF_SIDE_DEG, lat + HALF_SIDE_DEG),
                (lon - HALF_SIDE_DEG, lat + HALF_SIDE_DEG),
            ]
            cells.append(
                {
                    "cell_id": f"{row}U_{col - i}L",  # columns count westward, so eastward cells have smaller L
                    "lat": lat,
                    "lon": lon,
                    "utm_crs": crs,
                    "footprint": polygon_wkb(ring),
                    "county": county,
                    "county_source": "admin:district",
                    "viirs_year": 2020,
                }
                | terrain_columns(county, i)
                | development_columns(county, i)
                | vegetation_columns(county, i)
            )
    return sorted(cells, key=lambda c: c["cell_id"])


def cells_table(cells: list[dict[str, Any]]) -> pa.Table:
    schema = pa.schema(
        [
            ("cell_id", pa.string()),
            ("lat", pa.float64()),
            ("lon", pa.float64()),
            ("utm_crs", pa.string()),
            ("footprint", pa.binary()),
            ("county", pa.string()),
            ("county_source", pa.string()),
            ("viirs_year", pa.int16()),
            ("slope_mean_deg", pa.float64()),
            ("slope_p90_deg", pa.float64()),
            ("flat_fraction", pa.float64()),
            ("south_fraction", pa.float64()),
            ("elevation_mean_m", pa.float64()),
            ("valid_fraction", pa.float64()),
            ("terrain_note", pa.string()),
            ("radiance_mean", pa.float64()),
            ("radiance_p95", pa.float64()),
            ("lit_fraction", pa.float64()),
            ("dev_distance_km", pa.float64()),
            ("viirs_note", pa.string()),
            ("ndvi_median", pa.float64()),
            ("dense_veg_fraction", pa.float64()),
            ("clear_fraction", pa.float64()),
            ("imagery_date", pa.string()),
            ("imagery_season", pa.string()),
            ("snow_risk", pa.bool_()),
            ("veg_note", pa.string()),
        ]
    )
    return pa.Table.from_pylist(cells, schema=schema)


# Synthetic SigLIP fragments: 4 per cell (a 2 x 2 layout, not the real 3 x 3) of 8 dimensions (not 1,152).
# Each county has its own axis, so a cell looks most like its own county's cells; a small per-cell term and
# seeded noise keep scores distinct.
EMBED_DIM = 8
COUNTY_AXIS = {"Alamosa": 0, "Lincoln": 1, "Mesa": 2, "Weld": 3}
FRAGMENT_OFFSETS_PX = ((0, 0), (0, 342), (342, 0), (342, 342))  # (row, column)
FRAGMENT_OFFSET_DEG = 0.0154  # about 1.7 km from the cell center to a fragment center


def embeddings_table(cells: list[dict[str, Any]]) -> pa.Table:
    rng = np.random.default_rng(11)
    rows = []
    for cell in cells:
        i = int(cell["cell_id"].split("_")[1][:-1])  # any per-cell number will do
        lon_step = FRAGMENT_OFFSET_DEG / math.cos(math.radians(cell["lat"]))
        for r, c in FRAGMENT_OFFSETS_PX:
            v = np.zeros(EMBED_DIM)
            v[COUNTY_AXIS[cell["county"]]] = 1.0
            v[4 + i % 4] += 0.3
            v += rng.normal(0.0, 0.05, EMBED_DIM)
            v /= np.linalg.norm(v)
            rows.append(
                {
                    "fragment_id": f"{cell['cell_id']}:{r}:{c}",
                    "cell_id": cell["cell_id"],
                    "unique_id": f"synthetic-{cell['cell_id']}-{r}-{c}",
                    "product_id": "synthetic",
                    "imagery_date": cell["imagery_date"],
                    "imagery_season": cell["imagery_season"],
                    "lat": round(cell["lat"] + (FRAGMENT_OFFSET_DEG if r == 0 else -FRAGMENT_OFFSET_DEG), 6),
                    "lon": round(cell["lon"] + (lon_step if c else -lon_step), 6),
                    "pixel_bbox": [c, r, c + 384, r + 384],
                    "embedding": v.astype(np.float32).tolist(),
                }
            )
    return pa.Table.from_pylist(sorted(rows, key=lambda r: r["fragment_id"]), schema=siglip_schema(EMBED_DIM))


# One synthetic reference site, on a Lincoln County fragment.
REFERENCE_SITES = [
    {
        "name": "Fixture Solar One",
        "county": "Lincoln",
        "lat": 39.212,
        "lon": -103.692,
        "in_service_year": 2015,
        "capacity_mw_ac": 50.0,
        "area_km2": 1.0,
        "uspvdb_case_id": None,
        "eia_plant_id": None,
        "fragment_id": "436U_894L:0:342",
        "cell_id": "436U_894L",
        "imagery_date": "2020-02-11",
        "km_from_fragment_center": 0.3,
    }
]


def build(out_dir: Path = STORE_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cells = fixture_cells()
    pq.write_table(cells_table(cells), out_dir / "cells.parquet", compression="zstd")
    pq.write_table(embeddings_table(cells), out_dir / "embeddings.parquet", compression="zstd")
    (out_dir / "reference_sites.json").write_text(json.dumps(REFERENCE_SITES, indent=1) + "\n")
    regions = build_regions(cells, PRESETS)
    (out_dir / "regions.json").write_text(json.dumps(regions, indent=1) + "\n")
    manifest = {"synthetic": True, "built_by": "api/tests/fixtures/build_fixture_store.py", "cells": len(cells)}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")


if __name__ == "__main__":
    build()
    print(f"wrote {STORE_DIR}")
