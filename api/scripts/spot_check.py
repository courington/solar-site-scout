"""Manual check 1 (store sanity): pick 10 cells across Colorado and render what to check them against.

Run from api/ after make extract:  uv run python -m scripts.spot_check
Writes data/work/spot_check.png and data/work/spot_check.md (git-ignored: derived from the datasets).

Each cell gets two tiles side by side: its Sentinel-2 true-color patch (the product its vegetation values came
from, at SigLIP's x2.5 brightness) and a hillshade of its Core-DEM patch. The cells are picked by fixed rules,
so a rerun picks the same ones: flat open land, flat land by a town, the two most-lit cells east and west of
the Divide, forest, irrigated plains, winter imagery on the plains and in the mountains, mountain spring imagery
with snow_risk, and the steepest cell. The markdown lists each cell's values to compare with the tiles.
"""

import duckdb
import numpy as np

from extract.dem import DEM
from extract.s2 import S2, dn_offset, processing_baseline, read_band
from extract.sources import data_dir, hf_file, read_rows, shard_from_url, with_retries, work_dir

TILE = 356  # the DEM patch's size; the 1,068 px Sentinel-2 patch is averaged down 3x to match

PICKS = {
    "flat open land": "lit_fraction = 0 and imagery_season = 'summer' order by flat_fraction desc, slope_p90_deg",
    "flat land by a town": "flat_fraction >= 0.9 and dev_distance_km < 2 order by lit_fraction desc",
    "most lit, east of the Divide": "lon > -105.5 order by lit_fraction desc, radiance_mean desc",
    "most lit, west of the Divide": "lon < -106.5 order by lit_fraction desc, radiance_mean desc",
    "forest": "imagery_season = 'summer' and elevation_mean_m > 2500 order by dense_veg_fraction desc",
    "irrigated plains": "imagery_season = 'summer' and lon > -104.5 order by dense_veg_fraction desc",
    "winter, plains": "imagery_season = 'winter' and elevation_mean_m < 1800 order by dense_veg_fraction desc",
    "winter, mountains": "imagery_season = 'winter' and elevation_mean_m > 2700 order by elevation_mean_m desc",
    "spring snow risk, mountains": "imagery_season = 'spring' and snow_risk order by elevation_mean_m desc",
    "steepest": "true order by slope_p90_deg desc",
}
FIELDS = (
    "cell_id, county, lat, lon, slope_p90_deg, flat_fraction, elevation_mean_m, lit_fraction, dev_distance_km, "
    "viirs_year, dense_veg_fraction, ndvi_median, imagery_date, imagery_season, snow_risk, s2_product_id"
)


def pick_cells(con: duckdb.DuckDBPyConnection) -> list[tuple[str, dict]]:
    picked, out = set(), []
    for label, rule in PICKS.items():
        where, order = rule.split(" order by ")
        rows = con.execute(f"select {FIELDS} from cells where {where} order by {order}, cell_id").fetchall()
        names = [d[0] for d in con.description]
        row = next(dict(zip(names, r, strict=True)) for r in rows if r[0] not in picked)
        picked.add(row["cell_id"])
        out.append((label, row))
    return out


def fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def hillshade(dem: np.ndarray, pixel_m: float = 30.0, azimuth: float = 315.0, altitude: float = 45.0) -> np.ndarray:
    dy, dx = np.gradient(dem.astype(np.float64), pixel_m)
    slope = np.arctan(np.hypot(dx, dy))
    aspect = np.arctan2(-dx, dy)
    az, alt = np.radians(360.0 - azimuth + 90.0), np.radians(altitude)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return (np.clip(shade, 0, 1) * 255).astype(np.uint8)


def s2_tile(cell_id: str, product_id: str, meta: duckdb.DuckDBPyConnection) -> np.ndarray:
    url, row = meta.execute(
        f"select parquet_url, parquet_row from read_parquet('{hf_file(S2, 'metadata.parquet')}') "
        "where grid_cell = ? and product_id = ?",
        [cell_id, product_id],
    ).fetchone()
    rec = with_retries(lambda: read_rows(S2, shard_from_url(url), [int(row)], ["B04", "B03", "B02"]))[0]
    offset = dn_offset(processing_baseline(product_id))
    bands = []
    for b in ("B04", "B03", "B02"):
        arr, _ = read_band(rec[b])
        refl = (arr[: TILE * 3, : TILE * 3].astype(np.float64) - offset) / 10000.0
        bands.append(refl.reshape(TILE, 3, TILE, 3).mean(axis=(1, 3)))
    return (np.clip(np.stack(bands) * 2.5, 0, 1) * 255).astype(np.uint8)


def dem_tile(cell_id: str, meta: duckdb.DuckDBPyConnection) -> np.ndarray:
    import rasterio

    url, row = meta.execute(
        f"select parquet_url, parquet_row from read_parquet('{hf_file(DEM, 'metadata.parquet')}') where grid_cell = ?",
        [cell_id],
    ).fetchone()
    rec = with_retries(lambda: read_rows(DEM, shard_from_url(url), [int(row)], ["DEM"]))[0]
    with rasterio.MemoryFile(rec["DEM"]) as mem, mem.open() as ds:
        dem = ds.read(1)[:TILE, :TILE]
    return np.repeat(hillshade(dem)[None], 3, axis=0)


def main() -> None:
    import rasterio

    con = duckdb.connect()
    con.execute(f"create view cells as select * from read_parquet('{data_dir() / 'cells.parquet'}')")
    cells = pick_cells(con)
    meta = duckdb.connect()
    gap = 8
    sheet = np.full((3, len(cells) // 2 * (TILE + gap), 4 * TILE + 3 * gap), 255, np.uint8)
    lines = [
        "| # | Pick | Cell | County | Slope p90 ° | Flat | Elev m | Lit | Dev km (VIIRS yr) | Dense veg | NDVI | "
        "Imagery | Snow risk |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for i, (label, c) in enumerate(cells):
        r, half = divmod(i, 2)
        y, x = r * (TILE + gap), half * (2 * TILE + 2 * gap)
        sheet[:, y : y + TILE, x : x + TILE] = s2_tile(c["cell_id"], c["s2_product_id"], meta)
        sheet[:, y : y + TILE, x + TILE + gap // 2 : x + 2 * TILE + gap // 2] = dem_tile(c["cell_id"], meta)
        lines.append(
            f"| {i + 1} | {label} | {c['cell_id']} | {c['county']} | {c['slope_p90_deg']:.1f} | "
            f"{c['flat_fraction']:.2f} | {c['elevation_mean_m']:.0f} | {c['lit_fraction']:.3f} | "
            f"{c['dev_distance_km']:.1f} ({c['viirs_year']}) | "
            f"{fmt(c['dense_veg_fraction'])} | {fmt(c['ndvi_median'])} | "
            f"{c['imagery_date']} {c['imagery_season']} | {'yes' if c['snow_risk'] else 'no'} |"
        )
        print(lines[-1])
    out = work_dir() / "spot_check.png"
    with rasterio.open(
        out, "w", driver="PNG", width=sheet.shape[2], height=sheet.shape[1], count=3, dtype="uint8"
    ) as ds:
        ds.write(sheet)
    (work_dir() / "spot_check.md").write_text(
        "Tiles read left to right, two cells per row: Sentinel-2 true color, then DEM hillshade.\n\n"
        + "\n".join(lines)
        + "\n"
    )
    print(f"-> {out}")


if __name__ == "__main__":
    main()
