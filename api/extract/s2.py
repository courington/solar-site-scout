"""Extraction step 4: vegetation per cell from Core-S2L2A NDVI (SPEC.md, Extraction and the Local Store).

Run from api/ after extract.cells:
  uv run python -m extract.s2            read B04, B08 and cloud_mask (about 11 GB, resumable)
                                         -> data/work/s2_parts/<shard>.parquet, s2_raw.parquet
  uv run python -m extract.s2 finalize   apply DENSE_VEG_NDVI and MIN_CLEAR_FRACTION, mark snow_risk
                                         -> data/work/vegetation.parquet, vegetation.source.json

Each cell's product is chosen from metadata (lowest nodata, then lowest cloud_cover, then product_id). An
empty product (metadata nodata >= S2_EMPTY_NODATA) gives null vegetation without a read. The read step keeps
a 200-bin NDVI histogram per cell, so the threshold can be calibrated and changed without reading again.
"""

import json
import re
import sys
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from extract.parts import combine_parts, pending, write_part
from extract.sources import REVISIONS, hf_file, read_rows, shard_from_url, with_retries, work_dir
from sitescout.thresholds import (
    DENSE_VEG_NDVI,
    MIN_CLEAR_FRACTION,
    S2_EMPTY_NODATA,
    SNOW_RISK_MIN_ELEVATION_M,
    SNOW_SEASON_MONTHS,
    WINTER_MONTHS,
)

S2 = "Major-TOM/Core-S2L2A"
HIST_BINS = 200  # NDVI -1..1 in steps of 0.01
SEASONS = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring"}
SEASONS |= {6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}
assert all(SEASONS[m] == "winter" for m in WINTER_MONTHS)

RAW_SCHEMA = pa.schema(
    [
        ("cell_id", pa.string()),
        ("product_id", pa.string()),
        ("processing_baseline", pa.int16()),
        ("imagery_date", pa.string()),
        ("imagery_season", pa.string()),
        ("clear_fraction", pa.float64()),
        ("ndvi_median", pa.float64()),
        ("ndvi_hist", pa.list_(pa.int32())),
        ("veg_note", pa.string()),
    ]
)


# ---------------------------------------------------------------- pure helpers


def processing_baseline(product_id: str) -> int | None:
    """'S2B_MSIL2A_20190603T173909_N9999_R098_...' -> 9999."""
    m = re.search(r"_N(\d{4})_", product_id)
    return int(m.group(1)) if m else None


def dn_offset(baseline: int | None) -> int:
    """L2A DN offset by processing baseline (SPEC.md Probe Results, Formats).

    Baselines 04.00-05.xx carry the +1000 BOA offset. 02.xx have none, and Major TOM's reprocessed N9999
    products show none either: their darkest pixels sit far below 1000.
    """
    return 1000 if baseline is not None and 400 <= baseline < 9999 else 0


def imagery_season(timestamp: str) -> str:
    """Meteorological season of a 'YYYYMMDDTHHMMSS' acquisition time; December-February is winter."""
    return SEASONS[int(timestamp[4:6])]


def imagery_date(timestamp: str) -> str:
    return f"{timestamp[0:4]}-{timestamp[4:6]}-{timestamp[6:8]}"


def snow_risk(date: str, elevation_m: float | None) -> bool:
    """Whether snow may hide vegetation in an image from this ISO date over a cell this high.

    Winter imagery anywhere, and November-May imagery at or above SNOW_RISK_MIN_ELEVATION_M (Task 10).
    """
    month = int(date[5:7])
    if month in WINTER_MONTHS:
        return True
    return month in SNOW_SEASON_MONTHS and elevation_m is not None and elevation_m >= SNOW_RISK_MIN_ELEVATION_M


def snow_risk_column(raw: pa.Table, elevation_m: dict[str, float]) -> list[bool]:
    return [
        snow_risk(d, elevation_m.get(c))
        for c, d in zip(raw.column("cell_id").to_pylist(), raw.column("imagery_date").to_pylist(), strict=True)
    ]


def ndvi_bin(ndvi: np.ndarray) -> np.ndarray:
    """Histogram bin of each NDVI value: bin k holds [-1 + k/100, -1 + (k+1)/100), and 1.0 joins the top bin.

    The small epsilon keeps a value exactly on a hundredth (0.5) in the bin that starts there.
    """
    return np.clip(np.floor(ndvi * 100 + 1e-9).astype(np.int64) + 100, 0, HIST_BINS - 1)


def dense_fraction(hist: Sequence[int], threshold: float) -> float | None:
    """Share of clear pixels with NDVI >= threshold (a multiple of 0.01); None with no clear pixels."""
    total = sum(hist)
    if total == 0:
        return None
    first = int(ndvi_bin(np.array([threshold]))[0])
    return sum(hist[first:]) / total


def choose_products(rows: Iterable[tuple]) -> list[tuple]:
    """One product per cell from (cell_id, product_id, timestamp, nodata, cloud_cover, ...) rows.

    Lowest nodata wins, then lowest cloud_cover, then product_id so the choice is deterministic.
    """
    best: dict[str, tuple] = {}
    for r in sorted(rows, key=lambda r: (r[0], r[3], r[4], r[1])):
        best.setdefault(r[0], r)
    return [best[c] for c in sorted(best)]


# ---------------------------------------------------------------- one cell


def _base(cell_id: str, product_id: str, timestamp: str) -> dict[str, Any]:
    return {
        "cell_id": cell_id,
        "product_id": product_id,
        "processing_baseline": processing_baseline(product_id),
        "imagery_date": imagery_date(timestamp),
        "imagery_season": imagery_season(timestamp),
    }


def empty_row(cell_id: str, product_id: str, timestamp: str, nodata: float) -> dict[str, Any]:
    """A cell whose product is empty per metadata: null vegetation, no pixels read."""
    return _base(cell_id, product_id, timestamp) | {
        "clear_fraction": 0.0,
        "ndvi_median": None,
        "ndvi_hist": None,
        "veg_note": f"empty product (metadata nodata {nodata:.2f})",
    }


def read_band(tiff: bytes) -> tuple[np.ndarray, Any]:
    """A single-band GeoTIFF's array and its rasterio profile."""
    import rasterio  # extract group only

    with rasterio.MemoryFile(tiff) as mem, mem.open() as ds:
        return ds.read(1), ds.profile


def ndvi_array(product_id: str, red_dn: np.ndarray, nir_dn: np.ndarray, cloud: np.ndarray) -> np.ndarray:
    """Per-pixel NDVI, NaN where the pixel isn't clear.

    A pixel is clear when cloud_mask is 0 and both bands have positive reflectance after the baseline's
    offset (0 DN is outside the swath; at or under the offset there's no reflectance to divide).
    """
    offset = dn_offset(processing_baseline(product_id))
    red = (red_dn.astype(np.float64) - offset) / 10000.0
    nir = (nir_dn.astype(np.float64) - offset) / 10000.0
    clear = (cloud == 0) & (red_dn > 0) & (nir_dn > 0) & (red > 0) & (nir > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(clear, (nir - red) / (nir + red), np.nan)


def vegetation_row(
    cell_id: str, product_id: str, timestamp: str, b04: bytes, b08: bytes, cloud_mask: bytes
) -> dict[str, Any]:
    """One cell's NDVI statistics over clear pixels (see ndvi_array). Never raises on bad data."""
    base = _base(cell_id, product_id, timestamp)
    null = {"clear_fraction": 0.0, "ndvi_median": None, "ndvi_hist": None}
    try:
        red_dn, nir_dn, cloud = (read_band(t)[0] for t in (b04, b08, cloud_mask))
    except Exception as e:
        return base | null | {"veg_note": f"unreadable GeoTIFF: {e}"}
    if not red_dn.shape == nir_dn.shape == cloud.shape:
        return base | null | {"veg_note": f"band shapes differ: {red_dn.shape}, {nir_dn.shape}, {cloud.shape}"}

    ndvi = ndvi_array(product_id, red_dn, nir_dn, cloud)
    clear = ndvi[~np.isnan(ndvi)]
    if clear.size == 0:
        return base | null | {"veg_note": "no clear pixels"}
    hist = np.bincount(ndvi_bin(clear), minlength=HIST_BINS)
    return base | {
        "clear_fraction": round(clear.size / ndvi.size, 4),
        "ndvi_median": round(float(np.median(clear)), 4),
        "ndvi_hist": [int(v) for v in hist],
        "veg_note": None,
    }


def vegetation_columns(raw: pa.Table, threshold: float, min_clear: float) -> dict[str, list[float | None]]:
    """ndvi_median and dense_veg_fraction per raw row; null under min_clear clear fraction or without pixels."""
    medians, dense = [], []
    for median, hist, clear in zip(
        raw.column("ndvi_median").to_pylist(),
        raw.column("ndvi_hist").to_pylist(),
        raw.column("clear_fraction").to_pylist(),
        strict=True,
    ):
        ok = hist is not None and clear >= min_clear
        frac = dense_fraction(hist, threshold) if ok else None
        medians.append(median if ok else None)
        dense.append(None if frac is None else round(frac, 4))
    return {"ndvi_median": medians, "dense_veg_fraction": dense}


# ---------------------------------------------------------------- the read step


def resolve_product(cell_id: str, product_id: str, timestamp: str, rec: dict[str, Any]) -> tuple[str, str, str | None]:
    """(product_id, timestamp, note) for a shard row read for a cell.

    A row holding another cell is an error. A row holding the same cell but another product (metadata that
    disagrees with the shard, as in part_03132) uses the product actually read, dated from its id.
    """
    if rec["grid_cell"] != cell_id:
        raise ValueError(f"expected {cell_id} {product_id}, got {rec['grid_cell']} {rec['product_id']}")
    if rec["product_id"] == product_id:
        return product_id, timestamp, None
    actual = rec["product_id"]
    return actual, actual.split("_")[2], f"metadata listed {product_id}; the shard row holds {actual}"


def extract_shard(shard: str, cells: list[tuple[str, str, str, int]], parts_dir: Path) -> int:
    """Read one shard's cells (cell_id, product_id, timestamp, row) and write its part atomically."""
    cols = ["grid_cell", "product_id", "B04", "B08", "cloud_mask"]
    records = with_retries(lambda: read_rows(S2, shard, [c[3] for c in cells], cols))
    rows = []
    for (cell_id, product_id, timestamp, _), rec in zip(cells, records, strict=True):
        try:
            product_id, timestamp, note = resolve_product(cell_id, product_id, timestamp, rec)
        except ValueError as e:
            raise ValueError(f"{shard}: {e}") from None
        row = vegetation_row(cell_id, product_id, timestamp, rec["B04"], rec["B08"], rec["cloud_mask"])
        if note:
            row["veg_note"] = "; ".join(n for n in (row["veg_note"], note) if n)
        rows.append(row)
    write_part(pa.Table.from_pylist(rows, schema=RAW_SCHEMA), parts_dir, shard)
    return len(rows)


def extract(workers: int = 4) -> None:
    out = work_dir()
    parts_dir = out / "s2_parts"
    parts_dir.mkdir(exist_ok=True)
    products = duckdb.sql(f"""
        select m.grid_cell, m.product_id, m."timestamp", m.nodata, m.cloud_cover, m.parquet_url, m.parquet_row
        from read_parquet('{out / "cells.parquet"}') c
        join read_parquet('{hf_file(S2, "metadata.parquet")}') m on m.grid_cell = c.cell_id
    """).fetchall()
    chosen = choose_products(products)
    empty = [r for r in chosen if r[3] >= S2_EMPTY_NODATA]
    by_shard: dict[str, list[tuple[str, str, str, int]]] = {}
    for cell_id, product_id, ts, nodata, _, url, row in chosen:
        if nodata < S2_EMPTY_NODATA:
            by_shard.setdefault(shard_from_url(url), []).append((cell_id, product_id, ts, int(row)))
    for cells in by_shard.values():
        cells.sort(key=lambda c: c[3])
    write_part(
        pa.Table.from_pylist([empty_row(c, p, t, n) for c, p, t, n, *_ in empty], schema=RAW_SCHEMA),
        parts_dir,
        "empty",
    )
    todo = pending(sorted(by_shard), parts_dir)
    print(f"{len(chosen)} cells ({len(empty)} empty) in {len(by_shard)} shards; {len(todo)} shards to read")
    with ThreadPoolExecutor(workers) as pool:
        futures = {s: pool.submit(extract_shard, s, by_shard[s], parts_dir) for s in todo}
        for i, (shard, fut) in enumerate(futures.items(), 1):
            print(f"  [{i}/{len(todo)}] {shard}: {fut.result()} cells", flush=True)

    table = combine_parts(parts_dir, RAW_SCHEMA, [r[0] for r in chosen])
    pq.write_table(table, out / "s2_raw.parquet", compression="zstd")
    print(f"wrote {table.num_rows} cells -> {out / 's2_raw.parquet'}")


def finalize() -> None:
    out = work_dir()
    raw = pq.read_table(out / "s2_raw.parquet")
    cols = vegetation_columns(raw, DENSE_VEG_NDVI, MIN_CLEAR_FRACTION)
    elevation = dict(
        duckdb.sql(f"select cell_id, elevation_mean_m from read_parquet('{out / 'terrain.parquet'}')").fetchall()
    )
    risk = snow_risk_column(raw, elevation)
    table = pa.table(
        {
            "cell_id": raw.column("cell_id"),
            "ndvi_median": pa.array(cols["ndvi_median"], pa.float64()),
            "dense_veg_fraction": pa.array(cols["dense_veg_fraction"], pa.float64()),
            "clear_fraction": raw.column("clear_fraction"),
            "imagery_date": raw.column("imagery_date"),
            "imagery_season": raw.column("imagery_season"),
            "snow_risk": pa.array(risk, pa.bool_()),
            "s2_product_id": raw.column("product_id"),
            "veg_note": raw.column("veg_note"),
        }
    )
    pq.write_table(table, out / "vegetation.parquet", compression="zstd")
    seasons = raw.column("imagery_season").to_pylist()
    record = {
        "revision": {S2: REVISIONS[S2]},
        "DENSE_VEG_NDVI": DENSE_VEG_NDVI,
        "MIN_CLEAR_FRACTION": MIN_CLEAR_FRACTION,
        "cells": table.num_rows,
        "with_vegetation": table.num_rows - table.column("dense_veg_fraction").null_count,
        "null_empty_product": sum(1 for n in raw.column("veg_note").to_pylist() if n and n.startswith("empty")),
        "null_low_clear_fraction": sum(
            1
            for h, c in zip(raw.column("ndvi_hist").to_pylist(), raw.column("clear_fraction").to_pylist(), strict=True)
            if h is not None and c < MIN_CLEAR_FRACTION
        ),
        "seasons": {s: seasons.count(s) for s in ("winter", "spring", "summer", "autumn")},
        "snow_risk": sum(risk),
        # For Manual check 1 (SPEC.md Testing Strategy): at least two of these get checked for snow.
        "winter_cells": [c for c, s in zip(raw.column("cell_id").to_pylist(), seasons, strict=True) if s == "winter"],
        "notes": sorted({n for n in raw.column("veg_note").to_pylist() if n and not n.startswith("empty")})[:10],
    }
    (out / "vegetation.source.json").write_text(json.dumps(record, indent=2))
    print(json.dumps({k: v for k, v in record.items() if k != "winter_cells"}, indent=2))


if __name__ == "__main__":
    finalize() if sys.argv[1:] == ["finalize"] else extract()
