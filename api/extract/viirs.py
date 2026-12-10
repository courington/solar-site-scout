"""Extraction step 3: nighttime-light statistics and 1 km blocks from Core-VIIRS (SPEC.md, Extraction).

Run from api/ after extract.cells:
  uv run python -m extract.viirs            read every cell's patch -> data/work/viirs_cells.parquet and
                                           viirs_blocks.parquet (every block, lit or not); resumable
  uv run python -m extract.lit_calibration choose LIT_MIN_RADIANCE from towns and rangeland (Task 8)
  uv run python -m extract.viirs finalize  apply LIT_MIN_RADIANCE -> development.parquet (with lit_fraction and
                                           dev_distance_km), lit_blocks.parquet

Blocks: each patch is 1056 x 1056 pixels at 10 m. The centered 1000 x 1000 window (10 km, the grid spacing)
is split into 10 x 10 blocks of 100 x 100 pixels; the 28-pixel margins overlap the neighboring cells and are
left out so a block is never counted twice. Values are the annual `median` composite, nW/cm2/sr.
"""

import itertools
import json
import math
import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from extract.parts import combine_parts, pending, write_part
from extract.sources import REVISIONS, hf_file, read_ranges, with_retries, work_dir
from sitescout.geo import nearest_km

VIIRS = "Major-TOM/Core-VIIRS-Nighttime-Light"
BLOCK_PX = 100  # 1 km at 10 m
BATCH = 100  # cells per resumable part

CELL_SCHEMA = pa.schema(
    [
        ("cell_id", pa.string()),
        ("viirs_year", pa.int16()),
        ("radiance_mean", pa.float64()),
        ("radiance_p95", pa.float64()),
        ("viirs_note", pa.string()),
    ]
)
BLOCK_SCHEMA = pa.schema(
    [
        ("cell_id", pa.string()),
        ("block", pa.int16()),  # row-major in the 10 x 10 grid, 0 = north-west
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("radiance", pa.float64()),
        ("year", pa.int16()),
    ]
)


def block_grid(arr: np.ndarray, block_px: int = BLOCK_PX) -> tuple[np.ndarray, int]:
    """Means of the centered n x n grid of block_px blocks, and the pixel offset where the grid starts."""
    n = min(arr.shape) // block_px
    if n == 0:
        raise ValueError(f"patch {arr.shape} is smaller than one {block_px}-pixel block")
    origin = (min(arr.shape) - n * block_px) // 2
    window = arr[origin : origin + n * block_px, origin : origin + n * block_px].astype("float64")
    return window.reshape(n, block_px, n, block_px).mean(axis=(1, 3)), origin


def cell_development(cell_id: str, year: int, tiff: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the cell's radiance statistics, its blocks with center lat/lon). Never raises on bad data."""
    import rasterio  # extract group only
    from rasterio.transform import xy
    from rasterio.warp import transform

    empty = {"cell_id": cell_id, "viirs_year": year, "radiance_mean": None, "radiance_p95": None}
    try:
        with rasterio.MemoryFile(tiff) as mem, mem.open() as ds:
            arr = ds.read(1).astype("float64")
            affine, crs = ds.transform, ds.crs
    except Exception as e:
        return {**empty, "viirs_note": f"unreadable GeoTIFF: {e}"}, []

    note = None
    bad = ~np.isfinite(arr)
    if bad.any():
        arr[bad] = 0.0
        note = f"{int(bad.sum())} non-finite pixels set to 0"
    means, origin = block_grid(arr)
    n = means.shape[0]
    window = arr[origin : origin + n * BLOCK_PX, origin : origin + n * BLOCK_PX]

    # Block centers in pixel-corner coordinates, then UTM, then lat/lon.
    idx = np.arange(n) * BLOCK_PX + origin + BLOCK_PX / 2
    cols, rows = np.meshgrid(idx, idx)
    xs, ys = xy(affine, rows.ravel(), cols.ravel(), offset="ul")  # (row, col) given as pixel-corner coordinates
    lons, lats = transform(crs, "EPSG:4326", list(xs), list(ys))
    blocks = [
        {
            "cell_id": cell_id,
            "block": k,
            "lat": round(lats[k], 6),
            "lon": round(lons[k], 6),
            "radiance": round(float(v), 4),
            "year": year,
        }
        for k, v in enumerate(means.ravel())
    ]
    cell = {
        **empty,
        "radiance_mean": round(float(window.mean()), 4),
        "radiance_p95": round(float(np.percentile(window, 95)), 4),
        "viirs_note": note,
    }
    return cell, blocks


# ---------------------------------------------------------------- calibration helpers (pure)


def choose_threshold(lit: Sequence[float], unlit: Sequence[float]) -> float:
    """The cut that classifies the most samples right (lit if radiance >= cut).

    Cuts sit at the geometric mean between neighboring sample values; ties go to the widest gap in log
    terms, which leaves the most margin on both sides.
    """
    samples = sorted([(v, True) for v in lit] + [(v, False) for v in unlit])
    best: tuple[int, float, float] | None = None
    for (lo, _), (hi, _) in itertools.pairwise(samples):
        if hi <= lo or lo <= 0:
            continue
        cut = math.sqrt(lo * hi)
        right = sum(1 for v, is_lit in samples if (v >= cut) == is_lit)
        key = (right, math.log(hi / lo), cut)
        if best is None or key[:2] > best[:2]:
            best = key
    if best is None:
        raise ValueError("need positive, distinct sample values to choose a threshold")
    return best[2]


def classify(threshold: float, lit: Mapping[str, float], unlit: Mapping[str, float]) -> dict[str, Any]:
    return {
        "threshold": threshold,
        "lit_right": sum(v >= threshold for v in lit.values()),
        "lit_total": len(lit),
        "unlit_right": sum(v < threshold for v in unlit.values()),
        "unlit_total": len(unlit),
        "missed_lit": {k: v for k, v in lit.items() if v < threshold},
        "missed_unlit": {k: v for k, v in unlit.items() if v >= threshold},
    }


# ---------------------------------------------------------------- extraction


def extract_batch(key: str, zip_path: str, cells: list[tuple[str, int, int, int]], out: Path) -> int:
    """cells: (cell_id, year, offset, size) sorted by offset, all in one zip."""
    datas = with_retries(lambda: read_ranges(VIIRS, zip_path, [(o, s) for _, _, o, s in cells]))
    cell_rows, block_rows = [], []
    for (cell_id, year, _, _), data in zip(cells, datas, strict=True):
        if data[:4] not in (b"II*\x00", b"MM\x00*"):
            raise ValueError(f"{cell_id}: bytes at the index offset are not a TIFF")
        c, b = cell_development(cell_id, year, data)
        cell_rows.append(c)
        block_rows.extend(b)
    # Blocks first: the cells part marks the batch done.
    write_part(pa.Table.from_pylist(block_rows, schema=BLOCK_SCHEMA), out / "viirs_blocks_parts", key)
    write_part(pa.Table.from_pylist(cell_rows, schema=CELL_SCHEMA), out / "viirs_cells_parts", key)
    return len(cells)


def extract(workers: int = 6) -> None:
    out = work_dir()
    for d in ("viirs_cells_parts", "viirs_blocks_parts"):
        (out / d).mkdir(exist_ok=True)
    index = hf_file(VIIRS, "INDEX.parquet")
    rows = duckdb.sql(f"""
        select c.cell_id, c.viirs_year, v.shard, v."offset", v."size"
        from read_parquet('{out / "cells.parquet"}') c
        join read_parquet('{index}') v on v.id = 'MT10_' || c.cell_id and v.year = c.viirs_year
        order by v.shard, v."offset"
    """).fetchall()
    cell_ids = [r[0] for r in rows]
    if len(set(cell_ids)) != len(cell_ids):
        raise ValueError("a cell matched more than one index row")
    by_zip: dict[str, list[tuple[str, int, int, int]]] = {}
    for cell_id, year, shard, offset, size in rows:
        by_zip.setdefault(shard, []).append((cell_id, int(year), int(offset), int(size)))
    batches = {
        f"{Path(z).stem}_b{i // BATCH:03d}": (z, cells[i : i + BATCH])
        for z, cells in by_zip.items()
        for i in range(0, len(cells), BATCH)
    }
    todo = pending(sorted(batches), out / "viirs_cells_parts")
    print(f"{len(rows)} cells in {len(by_zip)} zips, {len(batches)} batches; {len(todo)} to read")
    with ThreadPoolExecutor(workers) as pool:
        futures = {k: pool.submit(extract_batch, k, *batches[k], out) for k in todo}
        for i, (k, fut) in enumerate(futures.items(), 1):
            print(f"  [{i}/{len(todo)}] {k}: {fut.result()} cells")

    cells = combine_parts(out / "viirs_cells_parts", CELL_SCHEMA, cell_ids)
    blocks = combine_parts(out / "viirs_blocks_parts", BLOCK_SCHEMA, [], sort_by=("cell_id", "block"))
    pq.write_table(cells, out / "viirs_cells.parquet", compression="zstd")
    pq.write_table(blocks, out / "viirs_blocks.parquet", compression="zstd")
    notes = [n for n in cells.column("viirs_note").to_pylist() if n]
    record = {
        "revision": {VIIRS: REVISIONS[VIIRS]},
        "cells": cells.num_rows,
        "blocks": blocks.num_rows,
        "years": dict(sorted(duckdb.sql("select viirs_year, count(*) from cells group by 1").fetchall())),
        "notes": len(notes),
        "note_examples": notes[:10],
    }
    (out / "viirs.source.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record, indent=2))


def finalize() -> None:
    """Apply LIT_MIN_RADIANCE: each cell's lit_fraction, and the lit blocks."""
    from sitescout.thresholds import LIT_MIN_RADIANCE

    if LIT_MIN_RADIANCE is None:
        raise SystemExit("LIT_MIN_RADIANCE is not set yet: run extract.lit_calibration and record the value first")
    out = work_dir()
    con = duckdb.connect()
    con.execute(f"create view b as select * from read_parquet('{out / 'viirs_blocks.parquet'}')")
    con.execute(f"create view c as select * from read_parquet('{out / 'viirs_cells.parquet'}')")
    con.execute(f"""
        copy (select c.*, coalesce(l.lit_fraction, 0.0) as lit_fraction
              from c left join (select cell_id, avg((radiance >= {LIT_MIN_RADIANCE})::int) as lit_fraction
                                from b group by 1) l using (cell_id)
              order by cell_id)
        to '{out / "development.parquet"}' (format parquet, compression zstd)
    """)
    con.execute(f"""
        copy (select cell_id, lat, lon, radiance, year from b where radiance >= {LIT_MIN_RADIANCE}
              order by cell_id, block)
        to '{out / "lit_blocks.parquet"}' (format parquet, compression zstd)
    """)
    (n_lit,) = con.execute(f"select count(*) from read_parquet('{out / 'lit_blocks.parquet'}')").fetchall()[0]
    print(f"LIT_MIN_RADIANCE {LIT_MIN_RADIANCE}: {n_lit} lit blocks -> {out / 'lit_blocks.parquet'}")

    # Distance to development (SPEC.md Definitions): each cell's center to the nearest lit block center in
    # any cell, its own included. A center sits at the corner between four of its own blocks, so a fully lit
    # cell still measures about 0.7 km, never 0.
    dev = pq.read_table(out / "development.parquet")
    centers = con.execute(
        f"select d.cell_id, c.lat, c.lon from dev d join read_parquet('{out / 'cells.parquet'}') c using (cell_id) "
        "order by d.cell_id"
    ).fetchnumpy()
    lit = con.execute(f"select lat, lon from read_parquet('{out / 'lit_blocks.parquet'}')").fetchnumpy()
    km = nearest_km(centers["lat"], centers["lon"], lit["lat"], lit["lon"])
    if list(centers["cell_id"]) != dev.column("cell_id").to_pylist():
        raise ValueError("development.parquet and cells.parquet disagree on cell ids")
    dev = dev.append_column("dev_distance_km", pa.array([round(float(v), 3) for v in km], pa.float64()))
    pq.write_table(dev, out / "development.parquet", compression="zstd")
    print(f"dev_distance_km: min {np.nanmin(km):.2f}, median {np.nanmedian(km):.2f}, max {np.nanmax(km):.2f} km")


if __name__ == "__main__":
    finalize() if sys.argv[1:] == ["finalize"] else extract()
