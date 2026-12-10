"""Task 1: probe the four Major TOM datasets before anything is built on them.

Answers SPEC.md Open Questions 1-6 from real data, using only small reads:
the three index files, one patch per dataset (one Parquet row group or one
byte range), Parquet footers for size estimates, and one SigLIP file's columns.

Run from api/:  uv run python -m scripts.probe_major_tom [--cell 436U_913L]

Writes recorded patches and probe_report.json to tests/fixtures/recorded/
(git-ignored until Open Question 3 is settled). Nothing here is used at runtime.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import rasterio
from huggingface_hub import HfFileSystem, hf_hub_download

# Pinned dataset revisions (Hugging Face commit hashes, read 2026-12-09).
REVISIONS = {
    "Major-TOM/Core-DEM": "4786b8bf0fd94da0856ba9ccbf15e91e5a91c76d",
    "Major-TOM/Core-VIIRS-Nighttime-Light": "af5cda33f6bab068ab7f07439917945c2da2127f",
    "Major-TOM/Core-S2L2A": "b7612203f1c2c3918558afc67b4dffe9279900f6",
    "Major-TOM/Core-S2RGB-SigLIP": "7bca9c6ddcdfcec5dfa6d0cdbcd5334ab2829e12",
}
DEM, VIIRS, S2, SIGLIP = REVISIONS

# Colorado's bounding box, as in SPEC.md.
CO_BBOX = {"min_lat": 37.0, "max_lat": 41.0, "min_lon": -109.05, "max_lon": -102.05}
DEFAULT_PROBE_POINT = (39.26, -103.69)  # near Limon, Eastern Plains

OUT_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "recorded"
fs = HfFileSystem()


@dataclass
class Report:
    sections: dict[str, Any] = field(default_factory=dict)
    bytes_read: Counter[str] = field(default_factory=Counter)

    def add(self, section: str, **values: Any) -> None:
        self.sections.setdefault(section, {}).update(values)
        print(f"\n== {section}")
        for k, v in values.items():
            print(f"  {k}: {v}")


def hf_path(repo: str, path: str) -> str:
    return f"datasets/{repo}@{REVISIONS[repo]}/{path}"


def download(repo: str, filename: str, report: Report) -> str:
    local = hf_hub_download(repo, filename, repo_type="dataset", revision=REVISIONS[repo])
    report.bytes_read[repo] += Path(local).stat().st_size
    return local


def shard_from_url(url: str) -> str:
    """'https://huggingface.co/datasets/Major-TOM/Core-DEM/resolve/main/images/part_02539.parquet' -> 'images/part_02539.parquet'."""
    m = re.search(r"/resolve/[^/]+/(.+)$", url)
    if not m:
        raise ValueError(f"unexpected parquet_url: {url}")
    return m.group(1)


def read_row_group(repo: str, shard: str, row: int, columns: list[str], report: Report) -> dict[str, Any]:
    """Read one row of a one-row-per-row-group shard, fetching only the named columns."""
    with fs.open(hf_path(repo, shard), "rb", block_size=1 << 20) as f:
        pf = pq.ParquetFile(f)
        rg = pf.metadata.row_group(row)
        names = [rg.column(i).path_in_schema for i in range(rg.num_columns)]
        report.bytes_read[repo] += sum(rg.column(names.index(c)).total_compressed_size for c in columns)
        if rg.num_rows != 1:
            raise ValueError(f"{shard} row group {row} has {rg.num_rows} rows; expected 1")
        return pf.read_row_group(row, columns=columns).to_pylist()[0]


def describe_tiff(data: bytes) -> tuple[dict[str, Any], np.ndarray]:
    with rasterio.MemoryFile(data) as mem, mem.open() as ds:
        arr = ds.read(1)
        info = {
            "driver": ds.driver,
            "crs": str(ds.crs),
            "shape": list(arr.shape),
            "count": ds.count,
            "dtype": str(arr.dtype),
            "nodata": ds.nodata,
            "pixel_size": [round(ds.transform.a, 4), round(-ds.transform.e, 4)],
            "bounds": [round(b, 5) for b in ds.bounds],
            "scales_offsets": [ds.scales[0], ds.offsets[0]],
            "tags": {k: v for k, v in ds.tags().items() if len(v) < 200},
        }
    return info, arr


def stats(arr: np.ndarray, nodata: float | None = None) -> dict[str, float]:
    a = arr.astype("float64")
    if nodata is not None:
        a = a[a != nodata]
    if a.size == 0:
        return {"valid": 0}
    return {
        "valid_fraction": round(a.size / arr.size, 4),
        "min": round(float(a.min()), 3),
        "p50": round(float(np.median(a)), 3),
        "max": round(float(a.max()), 3),
    }


# ---------------------------------------------------------------- steps


def colorado_cells(con: duckdb.DuckDBPyConnection, report: Report) -> None:
    """Open Questions 1 and 6: Colorado's cells, the id join, and what admin:district holds."""
    for name, (repo, file) in {
        "viirs": (VIIRS, "INDEX.parquet"),
        "dem": (DEM, "metadata.parquet"),
        "s2": (S2, "metadata.parquet"),
    }.items():
        con.sql(f"create view {name} as select * from read_parquet('{download(repo, file, report)}')")

    con.sql("""
        create table co as
        select replace(id, 'MT10_', '') as cell_id, id as viirs_id, year,
               "admin:district" as district, name, "offset", "size", shard,
               (bbox.ymin + bbox.ymax) / 2 as lat, (bbox.xmin + bbox.xmax) / 2 as lon
        from viirs where "admin:state" = 'Colorado'
    """)

    def one(sql: str) -> tuple[Any, ...]:
        return con.sql(sql).fetchall()[0]

    n_rows, n_cells = one("select count(*), count(distinct cell_id) from co")
    in_dem, in_s2 = one("""
        select count(*) filter (where cell_id in (select grid_cell from dem)),
               count(*) filter (where cell_id in (select grid_cell from s2))
        from (select distinct cell_id from co)
    """)
    pattern_ok = one(r"select bool_and(regexp_full_match(cell_id, '\d+[UD]_\d+[LR]')) from co")[0]
    max_center_diff = one("""
        select max(greatest(abs(co.lat - dem.centre_lat), abs(co.lon - dem.centre_lon)))
        from co join dem on co.cell_id = dem.grid_cell
    """)[0]
    bbox_degenerate = one(
        "select bool_and(bbox.xmin = bbox.xmax and bbox.ymin = bbox.ymax) from viirs where \"admin:state\" = 'Colorado'"
    )[0]
    report.add(
        "OQ1 cell ids",
        viirs_colorado_rows=n_rows,
        colorado_cells=n_cells,
        joined_to_dem=in_dem,
        joined_to_s2l2a=in_s2,
        normalized_form_matches_CellId_pattern=pattern_ok,
        join_rule="VIIRS id with the 'MT10_' prefix removed equals DEM/S2L2A/SigLIP grid_cell",
        max_center_difference_deg=round(max_center_diff, 5),
        viirs_bbox_is_a_point=bbox_degenerate,
    )

    years = dict(con.sql("select year, count(*) from co group by 1 order by 1").fetchall())
    dupes = con.sql("select cell_id, list(year order by year) from co group by 1 having count(*) > 1").fetchall()
    report.add(
        "VIIRS years (affects the spec's '2024 layer')",
        rows_by_year=years,
        cells_with_two_years=dict(dupes),
        note="Each cell has one annual composite, from one year between 2016 and 2023; no Colorado cell has 2024.",
    )

    districts = con.sql("select district, count(*) from co group by 1 order by 2 desc").fetchall()
    report.add(
        "OQ6 admin:district",
        distinct_values=len(districts),
        smallest=dict(districts[-8:]),
        note="Holds county names. Check the smallest for out-of-state counties at the borders.",
    )

    dem_bbox = one(f"""
        select count(*) from dem where centre_lat between {CO_BBOX["min_lat"]} and {CO_BBOX["max_lat"]}
        and centre_lon between {CO_BBOX["min_lon"]} and {CO_BBOX["max_lon"]}
    """)[0]
    s2_multi = one(
        "select count(*) from (select grid_cell from s2 where grid_cell in (select cell_id from co) group by 1 having count(*) > 1)"
    )[0]
    report.add(
        "OQ2 locating rows",
        dem_cells_in_colorado_bbox=dem_bbox,
        dem_and_s2l2a_lookup="metadata.parquet maps grid_cell to parquet_url and parquet_row",
        dem_shards=one("select count(distinct parquet_url) from dem where grid_cell in (select cell_id from co)")[0],
        s2l2a_shards=one("select count(distinct parquet_url) from s2 where grid_cell in (select cell_id from co)")[0],
        s2l2a_cells_with_two_products=s2_multi,
        viirs_lookup="INDEX.parquet gives shard (zip), offset and size of an uncompressed GeoTIFF",
    )


def pick_cell(con: duckdb.DuckDBPyConnection, cell: str | None) -> str:
    if cell:
        return cell
    lat, lon = DEFAULT_PROBE_POINT
    return con.sql(f"select cell_id from co order by (lat - ({lat}))^2 + (lon - ({lon}))^2 limit 1").fetchall()[0][0]


def probe_dem(con: duckdb.DuckDBPyConnection, cell: str, report: Report) -> None:
    url, row, crs = con.sql(f"select parquet_url, parquet_row, crs from dem where grid_cell = '{cell}'").fetchall()[0]
    rec = read_row_group(DEM, shard_from_url(url), row, ["grid_cell", "DEM"], report)
    assert rec["grid_cell"] == cell, rec["grid_cell"]
    info, arr = describe_tiff(rec["DEM"])
    (OUT_DIR / f"dem_{cell}.tif").write_bytes(rec["DEM"])
    report.add(
        "OQ4 DEM patch",
        cell=cell,
        metadata_crs=crs,
        opens_in_rasterio=True,
        **info,
        elevation_m=stats(arr, info["nodata"] if info["nodata"] is not None else -32767),
    )


def probe_s2(con: duckdb.DuckDBPyConnection, cell: str, report: Report) -> int:
    url, row, cloud = con.sql(
        f"select parquet_url, parquet_row, cloud_cover from s2 where grid_cell = '{cell}' order by timestamp desc limit 1"
    ).fetchall()[0]
    shard = shard_from_url(url)
    cols = ["grid_cell", "product_id", "product_datetime", "B04", "B08", "cloud_mask"]
    rec = read_row_group(S2, shard, row, cols, report)
    b04_info, b04 = describe_tiff(rec["B04"])
    _, b08 = describe_tiff(rec["B08"])
    cm_info, cm = describe_tiff(rec["cloud_mask"])
    for band in ("B04", "B08", "cloud_mask"):
        (OUT_DIR / f"s2_{cell}_{band}.tif").write_bytes(rec[band])

    baseline_num = processing_baseline(rec["product_id"])
    offset = dn_offset(baseline_num)

    def refl(dn: np.ndarray) -> np.ndarray:
        return (dn.astype("float64") - offset) / 10000.0

    clear = (cm == 0) & (b04 > 0)
    red, nir = refl(b04), refl(b08)
    ndvi = np.where(clear & ((nir + red) > 0), (nir - red) / np.maximum(nir + red, 1e-9), np.nan)
    report.add(
        "OQ4 S2L2A patch",
        cell=cell,
        product_id=rec["product_id"],
        product_datetime=rec["product_datetime"],
        metadata_cloud_cover=cloud,
        processing_baseline=baseline_num,
        dn_offset_applied=offset,
        B04=b04_info | {"dn": stats(b04)},
        cloud_mask_values={int(v): int(n) for v, n in zip(*np.unique(cm, return_counts=True), strict=True)},
        cloud_mask_crs=cm_info["crs"],
        clear_fraction=round(float(clear.mean()), 4),
        ndvi_clear=stats(ndvi[~np.isnan(ndvi)]),
    )
    return int(re.search(r"part_(\d+)", shard).group(1))


def processing_baseline(product_id: str) -> int | None:
    """'S2B_MSIL2A_20190603T173909_N9999_R098_...' -> 9999."""
    m = re.search(r"_N(\d{4})_", product_id)
    return int(m.group(1)) if m else None


def dn_offset(baseline: int | None) -> int:
    """L2A DN offset by processing baseline, as measured by s2_baselines() below.

    04.00-05.xx carry the +1000 BOA offset. 02.xx have none. N9999 (reprocessed
    archive products in Major TOM) also show none: their darkest pixels sit far below 1000.
    """
    return 1000 if baseline is not None and 400 <= baseline < 9999 else 0


def s2_baselines(con: duckdb.DuckDBPyConnection, report: Report, per_baseline: int = 3) -> None:
    """Check the DN offset per processing baseline on real Colorado patches, plus imagery months."""
    baselines = dict(
        con.sql(r"""
        select regexp_extract(product_id, '_N(\d{4})_', 1), count(*) from s2
        where grid_cell in (select cell_id from co) group by 1 order by 1""").fetchall()
    )
    months = dict(
        con.sql("""
        select substr("timestamp", 5, 2) as mon, count(*) from s2
        where grid_cell in (select cell_id from co) group by 1 order by 1""").fetchall()
    )
    rows = con.sql(rf"""
        select b, grid_cell, parquet_url, parquet_row from (
          select regexp_extract(product_id, '_N(\d{{4}})_', 1) b, grid_cell, parquet_url, parquet_row,
                 row_number() over (partition by regexp_extract(product_id, '_N(\d{{4}})_', 1) order by hash(grid_cell)) k
          from s2 where grid_cell in (select cell_id from co))
        where k <= {per_baseline} order by b""").fetchall()
    samples: dict[str, list[Any]] = {}
    for b, cell, url, row in rows:
        rec = read_row_group(S2, shard_from_url(url), row, ["B04"], report)
        _, r = describe_tiff(rec["B04"])
        v = r[r > 0]
        samples.setdefault(f"N{b}", []).append(
            "empty patch (all zero)"
            if v.size == 0
            else {"cell": cell, "dark_p0.1": int(np.percentile(v, 0.1)), "p50": int(np.median(v))}
        )
    winter = sum(n for m, n in months.items() if m in ("12", "01", "02"))
    any_nodata, empty, cloudy, total = con.sql("""
        select count(*) filter (where nodata > 0), count(*) filter (where nodata >= 0.99),
               count(*) filter (where cloud_cover > 0.5), count(*)
        from s2 where grid_cell in (select cell_id from co)""").fetchall()[0]
    report.add(
        "OQ4 S2L2A baselines and offset",
        products=total,
        products_with_some_nodata=any_nodata,
        products_empty_per_metadata=empty,
        products_over_half_cloud=cloudy,
        products_by_baseline=baselines,
        darkest_pixels_by_baseline=samples,
        rule="subtract 1000 DN when 400 <= baseline < 9999; otherwise none. Reflectance = DN / 10000.",
        products_by_month=months,
        dec_to_feb_share=round(winter / sum(months.values()), 3),
    )


def probe_viirs(con: duckdb.DuckDBPyConnection, cell: str, report: Report) -> None:
    rows = con.sql(
        f"""select name, "offset", "size", shard, year from co where cell_id = '{cell}' order by year desc"""
    ).fetchall()
    name, offset, size, shard, year = rows[0]
    with fs.open(hf_path(VIIRS, shard), "rb", block_size=1 << 16) as f:
        f.seek(offset)
        data = f.read(size)
    report.bytes_read[VIIRS] += size
    if data[:4] not in (b"II*\x00", b"MM\x00*"):
        raise ValueError(f"{name}: bytes at offset are not a TIFF ({data[:8]!r})")
    info, arr = describe_tiff(data)
    (OUT_DIR / f"viirs_{cell}_{year}.tif").write_bytes(data)
    report.add(
        "OQ4 VIIRS patch",
        cell=cell,
        file=name,
        year=year,
        years_available=[r[4] for r in rows],
        bytes=size,
        **info,
        radiance=stats(arr, info["nodata"]),
    )


def probe_siglip(con: duckdb.DuckDBPyConnection, cell: str, s2_shard_num: int, report: Report) -> None:
    """Open Questions 2 and 5: find the cell's SigLIP rows, embedding size and fragments per cell."""
    lo = (s2_shard_num - 1) // 100 * 100 + 1
    path = f"embeddings/part_{lo:05d}-{lo + 99:05d}.parquet"
    light = ["grid_cell", "timestamp", "product_id", "centre_lat", "centre_lon", "pixel_bbox", "unique_id"]
    with fs.open(hf_path(SIGLIP, path), "rb", block_size=8 << 20) as f:
        pf = pq.ParquetFile(f)
        rg = pf.metadata.row_group(0)
        sizes = {rg.column(i).path_in_schema: rg.column(i).total_compressed_size for i in range(rg.num_columns)}
        t0 = time.monotonic()
        meta = pf.read(columns=light)
        report.bytes_read[SIGLIP] += sum(v for k, v in sizes.items() if k.split(".")[0] in light)
        t_light = time.monotonic() - t0

        co_ids = {r[0] for r in con.sql("select distinct cell_id from co").fetchall()}
        is_co = pc.is_in(meta["grid_cell"], value_set=pa.array(sorted(co_ids)))
        co_rows = meta.filter(is_co)
        per_cell = Counter(co_rows["grid_cell"].to_pylist())
        dates_per_cell = Counter(
            len(set(ts))
            for ts in co_rows.group_by("grid_cell").aggregate([("timestamp", "list")])["timestamp_list"].to_pylist()
        )

        t0 = time.monotonic()
        emb = pf.read(columns=["embedding"])["embedding"]
        report.bytes_read[SIGLIP] += sizes["embedding.list.element"]
        t_emb = time.monotonic() - t0

    mine = pc.equal(meta["grid_cell"], cell)
    rows = meta.filter(mine)
    vecs = np.array(emb.filter(mine).to_pylist(), dtype="float32")
    pq.write_table(rows.append_column("embedding", emb.filter(mine)), OUT_DIR / f"siglip_{cell}.parquet")
    report.add(
        "OQ5 SigLIP",
        file=path,
        file_rows=meta.num_rows,
        colorado_cells_in_file=len(per_cell),
        fragments_per_colorado_cell=dict(sorted(Counter(per_cell.values()).items())),
        distinct_dates_per_colorado_cell=dict(dates_per_cell),
        probe_cell_fragments=len(vecs),
        embedding_dim=int(vecs.shape[1]) if vecs.size else None,
        embedding_l2_norms=[round(float(n), 4) for n in np.linalg.norm(vecs, axis=1)[:3]],
        pixel_bbox_examples=rows["pixel_bbox"].to_pylist()[:3],
        probe_cell_timestamps=sorted(set(rows["timestamp"].to_pylist())),
        embedding_column_MB=round(sizes["embedding.list.element"] / 1e6, 1),
        seconds_light_columns=round(t_light, 1),
        seconds_embedding_column=round(t_emb, 1),
        note="No page index and one row group per file, so the embedding column is read whole.",
    )


def colorado_sizes(con: duckdb.DuckDBPyConnection, report: Report) -> None:
    """Exact bytes the extraction would read for Colorado, from Parquet footers (Decision 3)."""
    totals: dict[str, int] = {}
    for name, repo, cols in (("dem", DEM, ["DEM"]), ("s2", S2, ["B04", "B08", "cloud_mask"])):
        rows = con.sql(
            f"select parquet_url, parquet_row from {name} where grid_cell in (select cell_id from co)"
        ).fetchall()
        by_shard: dict[str, list[int]] = {}
        for url, row in rows:
            by_shard.setdefault(shard_from_url(url), []).append(row)
        total = 0
        for shard, idx in by_shard.items():
            with fs.open(hf_path(repo, shard), "rb", block_size=1 << 20) as f:
                md = pq.ParquetFile(f).metadata
            names = [md.row_group(0).column(i).path_in_schema for i in range(md.row_group(0).num_columns)]
            for r in idx:
                rg = md.row_group(r)
                total += sum(rg.column(names.index(c)).total_compressed_size for c in cols)
        totals[name] = total
    viirs_latest = con.sql(
        """select sum("size") from (select "size", row_number() over (partition by cell_id order by year desc) k from co) where k = 1"""
    ).fetchall()[0][0]
    siglip = 0
    for p in ("embeddings/part_03001-03100.parquet", "embeddings/part_03101-03200.parquet"):
        with fs.open(hf_path(SIGLIP, p), "rb", block_size=1 << 20) as f:
            rg = pq.ParquetFile(f).metadata.row_group(0)
            siglip += sum(rg.column(i).total_compressed_size for i in range(rg.num_columns))
    report.add(
        "Colorado extraction size",
        dem_DEM_column_GB=round(totals["dem"] / 1e9, 2),
        s2l2a_B04_B08_cloud_mask_GB=round(totals["s2"] / 1e9, 2),
        viirs_one_patch_per_cell_GB=round(viirs_latest / 1e9, 2),
        siglip_two_files_all_columns_GB=round(siglip / 1e9, 2),
    )


def licenses(report: Report) -> None:
    """Open Question 3: what each card states. Settling share-alike still needs a person."""
    found = {}
    for repo in REVISIONS:
        with fs.open(hf_path(repo, "README.md"), "r") as f:
            text = f.read()
        lic = re.search(r"^license:\s*(\S+)", text, re.MULTILINE)
        lines = [
            ln.strip()
            for ln in text.splitlines()
            if re.search(r"licen[cs]e|attribution|copyright|©|rights reserved|cite", ln, re.IGNORECASE)
            and len(ln) < 400
        ]
        found[repo] = {"license_tag": lic.group(1) if lic else None, "mentions": lines[:8]}
    report.add("OQ3 licenses (as stated on the cards)", **found)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cell", help="normalized cell id to probe (default: the cell nearest Limon)")
    ap.add_argument("--skip-sizes", action="store_true", help="skip the footer scan for Colorado sizes")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = Report()
    con = duckdb.connect()
    t0 = time.monotonic()

    colorado_cells(con, report)
    cell = pick_cell(con, args.cell)
    probe_dem(con, cell, report)
    s2_shard = probe_s2(con, cell, report)
    s2_baselines(con, report)
    probe_viirs(con, cell, report)
    probe_siglip(con, cell, s2_shard, report)
    if not args.skip_sizes:
        colorado_sizes(con, report)
    licenses(report)

    report.add(
        "Run",
        revisions=REVISIONS,
        probe_cell=cell,
        seconds=round(time.monotonic() - t0, 1),
        MB_read=({k: round(v / 1e6, 1) for k, v in report.bytes_read.items()}),
    )
    out = OUT_DIR / "probe_report.json"
    out.write_text(json.dumps(report.sections, indent=2, default=str))
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
