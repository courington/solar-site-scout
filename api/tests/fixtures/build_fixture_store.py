"""Build the synthetic 20-cell fixture store that tool tests run against (plan, Architecture Decision 2).

Run from api/:  uv run python -m tests.fixtures.build_fixture_store
Writes tests/fixtures/store/. The output is committed; test_fixture_store.py checks it matches this script.

Nothing here comes from Major TOM. Cells sit in four real counties (names are public Census data) at
made-up grid positions, five per county in a west-to-east row, so every test can predict which cells
an area or a filter keeps. Later tasks add their columns (terrain, development, vegetation) here.
"""

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from extract.cells import polygon_wkb
from extract.regions import Preset, build_regions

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
        ]
    )
    return pa.Table.from_pylist(cells, schema=schema)


def build(out_dir: Path = STORE_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cells = fixture_cells()
    pq.write_table(cells_table(cells), out_dir / "cells.parquet", compression="zstd")
    regions = build_regions(cells, PRESETS)
    (out_dir / "regions.json").write_text(json.dumps(regions, indent=1) + "\n")
    manifest = {"synthetic": True, "built_by": "api/tests/fixtures/build_fixture_store.py", "cells": len(cells)}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")


if __name__ == "__main__":
    build()
    print(f"wrote {STORE_DIR}")
