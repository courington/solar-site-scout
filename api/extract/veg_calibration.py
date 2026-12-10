"""Calibrate DENSE_VEG_NDVI on USGS NLCD 2021 land cover (Task 10; SPEC.md Open Question 7).

Run from api/ after extract.s2:  uv run python -m extract.veg_calibration
Writes data/work/veg_calibration.json and caches NLCD tiles under data/work/nlcd/.

NLCD is calibration evidence only, like the Census places in Task 8: nothing from it enters the store.
Cells are sampled by elevation band (mountain, foothill and valley, plains) among cells whose imagery is
from June-September and nearly cloud-free. Each cell's Sentinel-2 NDVI is averaged
to 30 m blocks and compared with the NLCD class at the block center, keeping only blocks whose 3 x 3 NLCD
neighborhood is one class, so mixed edges don't blur the classes.

Classes: forest (41, 42, 43) should be dense; shrub and grassland (52, 71) should not. Pasture (81) and
cultivated crops (82, where irrigated fields fall) are reported but not used to choose: NDVI can't separate
a green field from forest, which is why the agent says "dense vegetation", never "forest".
"""

import json
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from extract.s2 import S2, choose_products, dense_fraction, ndvi_array, ndvi_bin, read_band
from extract.sources import hf_file, read_rows, shard_from_url, with_retries, work_dir

NLCD_COVERAGE = "mrlc_download__NLCD_2021_Land_Cover_L48"
NLCD_WCS = "https://www.mrlc.gov/geoserver/mrlc_download/wcs"
FOREST = (41, 42, 43)
RANGELAND = (52, 71)
FIELDS = {"pasture_hay": (81,), "cultivated_crops": (82,)}
BLOCK = 3  # 10 m pixels per side of a 30 m block, NLCD's resolution
ELEVATION_BANDS_M = {"plains": (0, 1800), "foothills_and_valleys": (1800, 2700), "mountains": (2700, 9000)}
CELLS_PER_BAND = 12
# June-September: a first run that took May found two mostly forested cells above 2,700 m (412U_947L on
# 2022-05-26, 437U_911L on 2021-05-06) with dense_veg_fraction under 0.16, consistent with late snow.
GROWING_MONTHS = range(6, 10)
MAX_CLOUD_COVER = 5.0
SEED = 20261210
CANDIDATES = [round(0.05 + 0.01 * i, 2) for i in range(91)]  # 0.05 .. 0.95
REPORT_AT = (0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6)


# ---------------------------------------------------------------- pure helpers


def block_mean(ndvi: np.ndarray, k: int = BLOCK) -> np.ndarray:
    """k x k block means of NDVI, NaN where any pixel in the block isn't clear. Extra rows and columns drop."""
    rows, cols = ndvi.shape[0] // k, ndvi.shape[1] // k
    blocks = ndvi[: rows * k, : cols * k].reshape(rows, k, cols, k)
    return blocks.mean(axis=(1, 3))  # NaN propagates


def pure_class(nlcd: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """NLCD class at each (row, col) when its 3 x 3 neighborhood is one class; 0 otherwise or at an edge."""
    out = np.zeros(len(rows), dtype=np.int64)
    inside = (rows >= 1) & (cols >= 1) & (rows < nlcd.shape[0] - 1) & (cols < nlcd.shape[1] - 1)
    for i in np.flatnonzero(inside):
        r, c = rows[i], cols[i]
        win = nlcd[r - 1 : r + 2, c - 1 : c + 2]
        if (win == win[1, 1]).all():
            out[i] = win[1, 1]
    return out


def best_threshold(dense: Sequence[float], sparse: Sequence[float]) -> tuple[float, float] | tuple[None, None]:
    """The candidate NDVI cut with the best balanced accuracy (dense >= cut, sparse < cut).

    Ties take the middle of the tied candidates, so the cut sits inside the gap, not on its edge.
    (None, None) when either class has no samples.
    """
    d, s = np.asarray(dense), np.asarray(sparse)
    if d.size == 0 or s.size == 0:
        return None, None
    acc = np.array([((d >= t).mean() + (s < t).mean()) / 2 for t in CANDIDATES])
    best = [t for t, a in zip(CANDIDATES, acc, strict=True) if np.isclose(a, acc.max())]
    return best[(len(best) - 1) // 2], float(acc.max())


# ---------------------------------------------------------------- I/O


def nlcd_tile(cell_id: str, bounds: tuple[float, float, float, float], cache: Path) -> bytes:
    """NLCD 2021 land cover over (min_lon, min_lat, max_lon, max_lat), cached per cell."""
    import urllib.request

    path = cache / f"{cell_id}.tif"
    if not path.exists():
        lo1, la1, lo2, la2 = bounds
        url = (
            f"{NLCD_WCS}?service=WCS&version=2.0.1&request=GetCoverage&coverageId={NLCD_COVERAGE}"
            f"&subset=Long({lo1:.5f},{lo2:.5f})&subset=Lat({la1:.5f},{la2:.5f})"
            "&subsettingcrs=http://www.opengis.net/def/crs/EPSG/0/4326&format=image/geotiff"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (sitescout calibration)"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
        if not data.startswith((b"II*\x00", b"MM\x00*")):
            raise ValueError(f"{cell_id}: NLCD answered with something that isn't a GeoTIFF: {data[:200]!r}")
        path.write_bytes(data)
    return path.read_bytes()


def sample_cells(out: Path) -> list[tuple[str, str, str, str, str, int]]:
    """(band, cell_id, product_id, timestamp, shard, row) for CELLS_PER_BAND cells per elevation band."""
    products = duckdb.sql(f"""
        select m.grid_cell, m.product_id, m."timestamp", m.nodata, m.cloud_cover, m.parquet_url, m.parquet_row
        from read_parquet('{out / "cells.parquet"}') c
        join read_parquet('{hf_file(S2, "metadata.parquet")}') m on m.grid_cell = c.cell_id
    """).fetchall()
    elevation = dict(
        duckdb.sql(f"select cell_id, elevation_mean_m from read_parquet('{out / 'terrain.parquet'}')").fetchall()
    )
    rng = random.Random(SEED)
    picked = []
    for band, (lo, hi) in ELEVATION_BANDS_M.items():
        pool = [
            r
            for r in choose_products(products)
            if r[3] == 0.0
            and r[4] <= MAX_CLOUD_COVER
            and int(r[2][4:6]) in GROWING_MONTHS
            and elevation.get(r[0]) is not None
            and lo <= elevation[r[0]] < hi
        ]
        for c, p, t, _, _, url, row in rng.sample(pool, CELLS_PER_BAND):
            picked.append((band, c, p, t, shard_from_url(url), int(row)))
    return picked


def cell_samples(cell: tuple, rec: dict[str, Any], cache: Path) -> dict[str, Any]:
    """Pure-class 30 m blocks of one cell: NLCD class and mean NDVI per block, plus the cell's class shares."""
    from rasterio.transform import rowcol, xy
    from rasterio.warp import transform

    band, cell_id, product_id, _, _, _ = cell
    (red, profile), (nir, _), (cloud, _) = (read_band(rec[b]) for b in ("B04", "B08", "cloud_mask"))
    ndvi = ndvi_array(product_id, red, nir, cloud)
    means = block_mean(ndvi)
    r, c = np.indices(means.shape)
    xs, ys = xy(profile["transform"], (r * BLOCK + BLOCK / 2).ravel(), (c * BLOCK + BLOCK / 2).ravel(), offset="ul")
    lons, lats = transform(profile["crs"], "EPSG:4326", xs, ys)
    lons, lats = np.asarray(lons), np.asarray(lats)
    pad = 0.01
    tile = nlcd_tile(cell_id, (lons.min() - pad, lats.min() - pad, lons.max() + pad, lats.max() + pad), cache)
    nlcd, nlcd_profile = read_band(tile)
    nr, nc = rowcol(nlcd_profile["transform"], lons, lats)
    classes = pure_class(nlcd, np.asarray(nr), np.asarray(nc))
    vals = means.ravel()
    keep = (classes > 0) & ~np.isnan(vals)
    clear_ndvi = ndvi[~np.isnan(ndvi)]
    return {
        "band": band,
        "cell_id": cell_id,
        "classes": classes[keep],
        "ndvi": vals[keep],
        "hist": np.bincount(ndvi_bin(clear_ndvi), minlength=200).tolist(),
        "forest_share": float(np.isin(classes[classes > 0], FOREST).mean()) if (classes > 0).any() else 0.0,
        "field_share": float(np.isin(classes[classes > 0], (81, 82)).mean()) if (classes > 0).any() else 0.0,
    }


def summarize_class(vals: np.ndarray, threshold: float) -> dict[str, Any]:
    if vals.size == 0:
        return {"blocks": 0}
    q = np.percentile(vals, [10, 50, 90])
    return {
        "blocks": int(vals.size),
        "ndvi_p10_p50_p90": [round(float(v), 3) for v in q],
        "share_at_or_over_threshold": round(float((vals >= threshold).mean()), 3),
        "share_at_or_over": {str(t): round(float((vals >= t).mean()), 3) for t in REPORT_AT},
    }


def main() -> None:
    out = work_dir()
    cache = out / "nlcd"
    cache.mkdir(exist_ok=True)
    cells = sample_cells(out)
    by_shard: dict[str, list[tuple]] = {}
    for cell in cells:
        by_shard.setdefault(cell[4], []).append(cell)
    results = []
    for shard, group in sorted(by_shard.items()):
        group.sort(key=lambda c: c[5])
        recs = with_retries(
            lambda s=shard, g=group: read_rows(S2, s, [c[5] for c in g], ["grid_cell", "B04", "B08", "cloud_mask"])
        )
        for cell, rec in zip(group, recs, strict=True):
            assert rec["grid_cell"] == cell[1]
            results.append(cell_samples(cell, rec, cache))
            print(f"  {cell[0]:<22} {cell[1]}  {len(results[-1]['ndvi'])} pure blocks", flush=True)

    bands = np.concatenate([np.full(len(r["ndvi"]), r["band"]) for r in results])
    classes = np.concatenate([r["classes"] for r in results])
    ndvi = np.concatenate([r["ndvi"] for r in results])
    forest, rangeland = ndvi[np.isin(classes, FOREST)], ndvi[np.isin(classes, RANGELAND)]
    threshold, accuracy = best_threshold(forest, rangeland)
    cell_rows = sorted(
        (
            {
                "cell_id": r["cell_id"],
                "band": r["band"],
                "forest_share": round(r["forest_share"], 3),
                "field_share": round(r["field_share"], 3),
                "dense_veg_fraction": round(dense_fraction(r["hist"], threshold) or 0.0, 3),
            }
            for r in results
        ),
        key=lambda r: r["cell_id"],
    )
    record = {
        "source": {
            "land_cover": f"USGS NLCD 2021 Land Cover (L48), WCS coverage {NLCD_COVERAGE}, public domain",
            "imagery": f"{S2} chosen products, months {list(GROWING_MONTHS)}, cloud_cover <= {MAX_CLOUD_COVER}",
            "sampling": f"{CELLS_PER_BAND} cells per elevation band {ELEVATION_BANDS_M}, seed {SEED}",
            "blocks": "30 m (3 x 3 Sentinel-2 pixels, all clear) whose 3 x 3 NLCD neighborhood is one class",
        },
        "chosen_threshold": threshold,
        "balanced_accuracy": round(accuracy, 4),
        "forest": summarize_class(forest, threshold),
        "rangeland": summarize_class(rangeland, threshold),
        **{k: summarize_class(ndvi[np.isin(classes, v)], threshold) for k, v in FIELDS.items()},
        # Pinyon-juniper woodland is NLCD evergreen forest but sparse: it pulls forest NDVI down below 2,700 m
        "by_elevation_band": {
            b: {
                "forest": summarize_class(ndvi[(bands == b) & np.isin(classes, FOREST)], threshold),
                "rangeland": summarize_class(ndvi[(bands == b) & np.isin(classes, RANGELAND)], threshold),
                "best_threshold_in_band": best_threshold(
                    ndvi[(bands == b) & np.isin(classes, FOREST)], ndvi[(bands == b) & np.isin(classes, RANGELAND)]
                )[0],
            }
            for b in ELEVATION_BANDS_M
        },
        "cells": cell_rows,
    }
    (out / "veg_calibration.json").write_text(json.dumps(record, indent=2))
    print(json.dumps({k: v for k, v in record.items() if k != "cells"}, indent=2))


if __name__ == "__main__":
    main()
