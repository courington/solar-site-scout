"""Extraction step 7: join the work files into the final store (SPEC.md, Extraction and the Local Store).

Run from api/ after every other step (make extract runs them in order):  uv run python -m extract.build
Reads data/work/ and data/regions.json, data/reference_sites.json; writes data/cells.parquet,
lit_blocks.parquet, embeddings.parquet, sitescout.duckdb and manifest.json.

Every Parquet file is sorted (cells by cell_id, lit blocks by cell_id then position, fragments by fragment_id)
and written with fixed settings, so a rebuild from the same work files is byte-identical. The build stops on
anything inconsistent: a cell missing from one step, an id pointing at nothing, or a work file made from a
dataset revision other than the pinned one.
"""

import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from extract.sources import REVISIONS, data_dir, work_dir
from sitescout import thresholds

# The final cells.parquet: the cells step, then terrain, development and vegetation columns. The fixture store
# (tests/fixtures/build_fixture_store.py) uses this schema too.
CELLS_SCHEMA = pa.schema(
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
        ("s2_product_id", pa.string()),
        ("veg_note", pa.string()),
    ]
)
PARQUET_FILES = ("cells.parquet", "lit_blocks.parquet", "embeddings.parquet")

# Each step's source record and the revisions it must name
SOURCE_RECORDS = {
    "cells.source.json": ("revisions", ("Major-TOM/Core-DEM", "Major-TOM/Core-VIIRS-Nighttime-Light")),
    "terrain.source.json": ("revision", ("Major-TOM/Core-DEM",)),
    "viirs.source.json": ("revision", ("Major-TOM/Core-VIIRS-Nighttime-Light",)),
    "vegetation.source.json": ("revision", ("Major-TOM/Core-S2L2A",)),
    "embeddings.source.json": ("revision", ("Major-TOM/Core-S2RGB-SigLIP",)),
}

# The thresholds baked into the store's values; changing one means rerunning the step that applies it
BAKED_THRESHOLDS = (
    "FLAT_MAX_DEG",
    "SOUTH_MIN_SLOPE_DEG",
    "SOUTH_ASPECT_MIN_DEG",
    "SOUTH_ASPECT_MAX_DEG",
    "LIT_BLOCK_KM",
    "LIT_MIN_RADIANCE",
    "DENSE_VEG_NDVI",
    "MIN_CLEAR_FRACTION",
    "SNOW_RISK_MIN_ELEVATION_M",
    "SHARED_VECTOR_MIN_CELLS",
)


def _sorted_by_cell(name: str, table: pa.Table) -> pa.Table:
    ids = table.column("cell_id").to_pylist()
    twice = sorted(c for c, n in Counter(ids).items() if n > 1)
    if twice:
        raise ValueError(f"{name}: cells appear more than once: {twice[:5]}")
    return table.take(pc.sort_indices(table, [("cell_id", "ascending")]))


def join_cells(cells: pa.Table, terrain: pa.Table, development: pa.Table, vegetation: pa.Table) -> pa.Table:
    """One row per cell in CELLS_SCHEMA, sorted by cell_id. Every step must cover exactly the same cells."""
    parts = {"cells": cells, "terrain": terrain, "development": development, "vegetation": vegetation}
    parts = {name: _sorted_by_cell(name, t) for name, t in parts.items()}
    expected = set(parts["cells"].column("cell_id").to_pylist())
    for name, t in parts.items():
        got = set(t.column("cell_id").to_pylist())
        if got != expected:
            missing, extra = sorted(expected - got), sorted(got - expected)
            raise ValueError(f"{name}: cell ids differ from cells.parquet (missing {missing[:5]}, extra {extra[:5]})")
    if not parts["cells"].column("viirs_year").equals(parts["development"].column("viirs_year")):
        raise ValueError("development: viirs_year differs from cells.parquet's for some cells")
    columns = {}
    for f in CELLS_SCHEMA:
        source = next(t for t in parts.values() if f.name in t.column_names)
        columns[f.name] = source.column(f.name)
    return pa.table(columns).cast(CELLS_SCHEMA)


def check_ids(
    cell_ids: set[str],
    regions: list[dict[str, Any]],
    lit_block_cells: list[str],
    embedding_cells: list[str],
    fragment_ids: list[str],
    reference_sites: list[dict[str, Any]],
) -> None:
    """Every id the store's files use points at something that exists."""
    for r in regions:
        unknown = sorted(set(r["cell_ids"]) - cell_ids)
        if unknown:
            raise ValueError(f"region {r['name']} names cells not in cells.parquet: {unknown[:5]}")
    for name, ids in (("lit_blocks", lit_block_cells), ("embeddings", embedding_cells)):
        unknown = sorted(set(ids) - cell_ids)
        if unknown:
            raise ValueError(f"{name}.parquet has cells not in cells.parquet: {unknown[:5]}")
    fragments = set(fragment_ids)
    for s in reference_sites:
        if s["cell_id"] not in cell_ids or s["fragment_id"] not in fragments:
            raise ValueError(
                f"reference site {s['name']} points at {s['cell_id']} / {s['fragment_id']}, not in the store"
            )


def check_sources(work: Path) -> dict[str, Any]:
    """Each step's source record names the pinned revisions (and the thresholds it applied, where it records them)."""
    records = {}
    for name, (key, repos) in SOURCE_RECORDS.items():
        record = json.loads((work / name).read_text())
        for repo in repos:
            used = record[key].get(repo)
            if used != REVISIONS[repo]:
                raise ValueError(
                    f"{name}: made from {repo} revision {used}, not the pinned {REVISIONS[repo]}; rerun that step"
                )
        for t in BAKED_THRESHOLDS:
            if t in record and record[t] != getattr(thresholds, t):
                raise ValueError(f"{name}: made with {t} = {record[t]}, now {getattr(thresholds, t)}; rerun that step")
        records[name] = record
    return records


def write_parquet(table: pa.Table, path: Path) -> None:
    """Fixed writer settings, so the same table always gives the same bytes."""
    pq.write_table(table, path, compression="zstd", write_statistics=True, row_group_size=1 << 20)


def create_views(out: Path) -> None:
    """sitescout.duckdb: views over the store's Parquet, by relative path, for ad-hoc queries run from data/.

    The backend reads the Parquet files directly (store.Store); this file is for people.
    """
    path = out / "sitescout.duckdb"
    path.unlink(missing_ok=True)
    con = duckdb.connect(str(path))
    con.execute("set file_search_path = ?", [str(out)])
    for name in ("cells", "lit_blocks", "embeddings"):
        con.execute(f"create view {name} as select * from read_parquet('{name}.parquet')")
    con.close()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(work: Path, out: Path, today: str) -> dict[str, Any]:
    """Build the store in out from the work files; returns the manifest it writes."""
    records = check_sources(work)
    cells = join_cells(
        **{name: pq.read_table(work / f"{name}.parquet") for name in ("cells", "terrain", "development", "vegetation")}
    )
    lit = pq.read_table(work / "lit_blocks.parquet")
    lit = lit.take(pc.sort_indices(lit, [(k, "ascending") for k in ("cell_id", "lat", "lon", "radiance")]))
    emb = pq.read_table(work / "embeddings.parquet")
    emb = emb.take(pc.sort_indices(emb, [("fragment_id", "ascending")]))
    regions = json.loads((out / "regions.json").read_text())
    sites = json.loads((out / "reference_sites.json").read_text())
    cell_ids = set(cells.column("cell_id").to_pylist())
    check_ids(
        cell_ids,
        regions,
        lit.column("cell_id").to_pylist(),
        emb.column("cell_id").to_pylist(),
        emb.column("fragment_id").to_pylist(),
        sites,
    )

    write_parquet(cells, out / "cells.parquet")
    write_parquet(lit, out / "lit_blocks.parquet")
    write_parquet(emb, out / "embeddings.parquet")
    create_views(out)

    dates = sorted(cells.column("imagery_date").to_pylist())
    frag_dates = sorted(emb.column("imagery_date").to_pylist())
    manifest = {
        "built": today,
        "sources": dict(REVISIONS),
        "other_sources": {
            "census_counties": records["cells.source.json"]["census"],
            "uspvdb": json.loads((work / "uspvdb_co.source.json").read_text()),
        },
        "thresholds": {t: getattr(thresholds, t) for t in BAKED_THRESHOLDS},
        "years": {
            "viirs": {str(y): n for y, n in sorted(Counter(cells.column("viirs_year").to_pylist()).items())},
            "s2_imagery": {"first": dates[0], "last": dates[-1]},
            "s2_seasons": dict(sorted(Counter(cells.column("imagery_season").to_pylist()).items())),
            "siglip_imagery": {"first": frag_dates[0], "last": frag_dates[-1]},
        },
        "counts": {
            "cells": cells.num_rows,
            "lit_blocks": lit.num_rows,
            "embeddings": emb.num_rows,
            "embedding_cells": len(set(emb.column("cell_id").to_pylist())),
            "reference_sites": len(sites),
            "regions": len(regions),
        },
        "files": {name: {"bytes": (out / name).stat().st_size, "sha256": sha256(out / name)} for name in PARQUET_FILES},
        "total_bytes": sum(p.stat().st_size for p in out.iterdir() if p.is_file() and p.name != "manifest.json"),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    manifest = build(work_dir(), data_dir(), date.today().isoformat())
    print(json.dumps({k: manifest[k] for k in ("counts", "files", "total_bytes")}, indent=2))


if __name__ == "__main__":
    main()
