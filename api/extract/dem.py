"""Extraction step 2: terrain statistics per cell from Core-DEM (SPEC.md, Extraction and the Local Store).

Run from api/ after extract.cells:  uv run python -m extract.dem
Writes data/work/terrain_parts/<shard>.parquet as each DEM shard finishes, then data/work/terrain.parquet
and terrain.source.json. A rerun skips finished shards (plan, Architecture Decision 4).

Every Colorado cell gets a row. Statistics are null only when the patch has no valid pixels or can't be
read; terrain_note records why, and also flags partial coverage (valid_fraction under 1).
"""

import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from extract.sources import REVISIONS, hf_file, read_rows, shard_from_url, with_retries, work_dir
from sitescout.terrain import slope_stats
from sitescout.thresholds import DEM_NODATA

DEM = "Major-TOM/Core-DEM"
STAT_FIELDS = ("slope_mean_deg", "slope_p90_deg", "flat_fraction", "south_fraction", "elevation_mean_m")
SCHEMA = pa.schema(
    [("cell_id", pa.string())]
    + [(f, pa.float64()) for f in (*STAT_FIELDS, "valid_fraction")]
    + [("terrain_note", pa.string())]
)


def terrain_row(cell_id: str, tiff: bytes) -> dict[str, Any]:
    """One cell's terrain statistics from its DEM GeoTIFF bytes. Never raises on bad data."""
    import rasterio  # extract group only

    empty = dict.fromkeys(STAT_FIELDS)
    try:
        with rasterio.MemoryFile(tiff) as mem, mem.open() as ds:
            dem = ds.read(1)
            pixel_m = float(ds.transform.a)
            nodata = ds.nodata if ds.nodata is not None else DEM_NODATA
    except Exception as e:
        return {"cell_id": cell_id, **empty, "valid_fraction": 0.0, "terrain_note": f"unreadable GeoTIFF: {e}"}

    stats = slope_stats(dem, pixel_m=pixel_m, nodata=nodata)
    valid = round(stats["valid_fraction"], 4)
    if valid == 0.0:
        return {"cell_id": cell_id, **empty, "valid_fraction": 0.0, "terrain_note": "no valid pixels"}
    note = None if valid == 1.0 else f"partial coverage: valid_fraction {valid:.2f}"
    return {
        "cell_id": cell_id,
        **{f: round(float(stats[f]), 4) for f in STAT_FIELDS},
        "valid_fraction": valid,
        "terrain_note": note,
    }


def part_path(parts_dir: Path, shard: str) -> Path:
    return parts_dir / (Path(shard).stem + ".parquet")


def pending_shards(shards: Sequence[str], parts_dir: Path) -> list[str]:
    return [s for s in shards if not part_path(parts_dir, s).exists()]


def combine_parts(parts_dir: Path, cell_ids: Sequence[str]) -> pa.Table:
    """All parts as one table sorted by cell_id; fails if any expected cell is missing."""
    table = pa.concat_tables([pq.read_table(p, schema=SCHEMA) for p in sorted(parts_dir.glob("*.parquet"))])
    table = table.sort_by("cell_id")
    missing = sorted(set(cell_ids) - set(table.column("cell_id").to_pylist()))
    if missing:
        raise ValueError(f"{len(missing)} cells have no terrain row: {missing[:10]}")
    return table


def extract_shard(shard: str, cells: list[tuple[str, int]], parts_dir: Path) -> int:
    """Read one shard's cells and write its part atomically, so an interrupted shard is redone."""
    records = with_retries(lambda: read_rows(DEM, shard, [row for _, row in cells], ["grid_cell", "DEM"]))
    rows = []
    for (cell_id, _), rec in zip(cells, records, strict=True):
        if rec["grid_cell"] != cell_id:
            raise ValueError(f"{shard}: expected {cell_id}, got {rec['grid_cell']}")
        rows.append(terrain_row(cell_id, rec["DEM"]))
    tmp = part_path(parts_dir, shard).with_suffix(".tmp")
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), tmp)
    tmp.rename(part_path(parts_dir, shard))
    return len(rows)


def main(workers: int = 4) -> None:
    out = work_dir()
    parts_dir = out / "terrain_parts"
    parts_dir.mkdir(exist_ok=True)
    rows = duckdb.sql(f"""
        select c.cell_id, d.parquet_url, d.parquet_row
        from read_parquet('{out / "cells.parquet"}') c
        join read_parquet('{hf_file(DEM, "metadata.parquet")}') d on d.grid_cell = c.cell_id
        order by d.parquet_url, d.parquet_row
    """).fetchall()
    by_shard: dict[str, list[tuple[str, int]]] = {}
    for cell_id, url, row in rows:
        by_shard.setdefault(shard_from_url(url), []).append((cell_id, int(row)))
    todo = pending_shards(sorted(by_shard), parts_dir)
    print(f"{len(rows)} cells in {len(by_shard)} shards; {len(todo)} shards to read")
    with ThreadPoolExecutor(workers) as pool:
        futures = {s: pool.submit(extract_shard, s, by_shard[s], parts_dir) for s in todo}
        for i, (shard, fut) in enumerate(futures.items(), 1):
            print(f"  [{i}/{len(todo)}] {shard}: {fut.result()} cells")

    table = combine_parts(parts_dir, [r[0] for r in rows])
    pq.write_table(table, out / "terrain.parquet", compression="zstd")
    notes = [n for n in table.column("terrain_note").to_pylist() if n]
    record = {
        "revision": {DEM: REVISIONS[DEM]},
        "cells": table.num_rows,
        "with_statistics": table.num_rows - table.column("slope_p90_deg").null_count,
        "notes": len(notes),
        "note_examples": notes[:10],
    }
    (out / "terrain.source.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
