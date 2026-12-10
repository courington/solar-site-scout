"""Extraction step 6: reference solar plants for find_similar (SPEC.md, Extraction and the Local Store; Open Question 8).

Run from api/ after extract.siglip:  uv run python -m extract.reference_sites
Writes data/reference_sites.json, data/work/reference_sites.source.json and two contact sheets for the manual check
(each fragment in true color with the plant's center marked): reference_sites_all.png before the visual verdicts in
VISUAL_CHECK, reference_sites.png after.

Source: the USGS U.S. Large-Scale Solar Photovoltaic Database (USPVDB), public domain, through its API. Each
project has a center, in-service year, capacity and area, digitized from imagery. Candidates are ground-mounted
PV plants big enough to dominate a 3.8 km fragment. A plant is kept only when its center is inside a fragment window (the one where it's most
central) and that fragment was imaged in a later year than the plant went into service: a fragment imaged before construction shows bare
land, and similarity search would then look for bare land.
"""

import json
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from extract.sources import data_dir, work_dir
from sitescout.thresholds import FRAGMENT_HALF_SIDE_KM

USPVDB_URL = "https://energy.usgs.gov/api/uspvdb/v1/projects?p_state=eq.CO&limit=1000"
USPVDB_LICENSE = "Public domain (USGS). Fujita et al., U.S. Large-Scale Solar Photovoltaic Database, USGS data release."
KM_PER_DEG = 111.195  # mean Earth radius 6,371 km
MIN_AREA_M2 = 600_000  # at least about 4% of a 3.84 km x 3.84 km fragment, and usually far more


# Manual check of each fragment that passes the automatic checks (contact sheet: data/work/reference_sites.png),
# true color at the SigLIP scaling, looked at 2026-12-10. "panels" keeps a plant; anything else is why not.
# SigLIP embeds the whole 3.84 km window, so panels have to dominate it, not just appear in it.
VISUAL_CHECK = {
    "Comanche Solar": "panels",
    "Titan Solar": "panels",
    "Cogentrix of Alamosa": "panels",
    "San Isabel Solar, LLC": "panels",
    "Neptune Energy Center Hybrid": "its center is where four windows meet; arrays are faint in all four",
    "Sun Mountain Solar 1": "graded plots but no arrays in the 2022-04-18 imagery",
    "Pioneer Solar (CO), LLC": "farmland, with arrays only at one edge of the window",
    "Bison Solar, LLC": "the window is mostly Rawhide Energy Station and its lake; arrays only at the edge",
}


def apply_visual_check(
    sites: list[dict[str, Any]], verdicts: dict[str, str]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Keep sites whose verdict is "panels"; a site without a verdict means nobody has looked, so it fails."""
    unchecked = [s["name"] for s in sites if s["name"] not in verdicts]
    if unchecked:
        raise ValueError(
            f"no visual check yet for {unchecked}: look at the contact sheet and add VISUAL_CHECK verdicts"
        )
    kept = [s for s in sites if verdicts[s["name"]] == "panels"]
    dropped = [
        {"name": s["name"], "reason": f"visual check: {verdicts[s['name']]}"}
        for s in sites
        if verdicts[s["name"]] != "panels"
    ]
    return kept, dropped


def candidates(plants: list[dict[str, Any]], min_area_m2: float = MIN_AREA_M2) -> list[dict[str, Any]]:
    """Ground-mounted PV plants of at least min_area_m2, largest capacity first (ties on case_id)."""
    big = [
        p
        for p in plants
        if p.get("p_tech_pri") == "PV" and p.get("p_sys_type") == "ground" and (p.get("p_area") or 0) >= min_area_m2
    ]
    return sorted(big, key=lambda p: (-(p.get("p_cap_ac") or 0), p["case_id"]))


def check_site(plant: dict[str, Any], fragments: dict[str, np.ndarray]) -> tuple[dict[str, Any] | None, str | None]:
    """(reference site, None) when the plant's nearest fragment was imaged after it went into service, else
    (None, why not)."""
    # East-west and north-south offsets from each fragment center, km (local flat approximation)
    dy = (plant["ylat"] - fragments["lats"]) * KM_PER_DEG
    dx = (plant["xlong"] - fragments["lons"]) * KM_PER_DEG * np.cos(np.radians(plant["ylat"]))
    off_center = np.maximum(np.abs(dx), np.abs(dy))
    row = int(np.argmin(off_center))
    if off_center[row] > FRAGMENT_HALF_SIDE_KM:
        return None, f"not inside any fragment window (nearest is {off_center[row]:.1f} km off center)"
    imaged = str(fragments["imagery_dates"][row])
    if int(imaged[:4]) <= plant["p_year"]:
        return None, f"imagery {imaged} is not after in-service year {plant['p_year']}"
    return {
        "name": plant["p_name"],
        "county": plant["p_county"],
        "lat": plant["ylat"],
        "lon": plant["xlong"],
        "in_service_year": plant["p_year"],
        "capacity_mw_ac": plant["p_cap_ac"],
        "area_km2": round(plant["p_area"] / 1e6, 2),
        "uspvdb_case_id": plant["case_id"],
        "eia_plant_id": plant.get("eia_id"),
        "fragment_id": str(fragments["fragment_ids"][row]),
        "cell_id": str(fragments["cell_ids"][row]),
        "imagery_date": imaged,
        "km_from_fragment_center": round(float(np.hypot(dx[row], dy[row])), 2),
    }, None


def fetch_uspvdb(cache: Path) -> list[dict[str, Any]]:
    path = cache / "uspvdb_co.json"
    if not path.exists():
        req = urllib.request.Request(USPVDB_URL, headers={"User-Agent": "Mozilla/5.0 (sitescout extraction)"})
        with urllib.request.urlopen(req, timeout=120) as r:
            path.write_bytes(r.read())
        (cache / "uspvdb_co.source.json").write_text(
            json.dumps({"url": USPVDB_URL, "accessed": date.today().isoformat(), "license": USPVDB_LICENSE}, indent=2)
        )
    return json.loads(path.read_text())


def contact_sheet(sites: list[dict[str, Any]], out: Path) -> None:
    """True-color crops of each kept fragment (B04, B03, B02) with the plant center marked, for Manual check 3."""
    import duckdb
    import rasterio
    from rasterio.transform import rowcol
    from rasterio.warp import transform

    from extract.s2 import S2, dn_offset, processing_baseline, read_band
    from extract.sources import hf_file, read_rows, shard_from_url

    meta = duckdb.sql(
        f"""
        select f.fragment_id, f.pixel_bbox, m.product_id, m.parquet_url, m.parquet_row
        from read_parquet('{work_dir() / "embeddings.parquet"}') f
        join read_parquet('{hf_file(S2, "metadata.parquet")}') m on m.grid_cell = f.cell_id and m.product_id = f.product_id
        where f.fragment_id in (select unnest($1))
    """,
        params=[[s["fragment_id"] for s in sites]],
    ).fetchall()
    by_fragment = {m[0]: m for m in meta}
    tiles = []
    for site in sites:
        _, bbox, product, url, row = by_fragment[site["fragment_id"]]
        rec = read_rows(S2, shard_from_url(url), [int(row)], ["B04", "B03", "B02"])[0]
        bands, profile = [], None
        for b in ("B04", "B03", "B02"):
            arr, profile = read_band(rec[b])
            bands.append(arr)
        x0, y0, x1, y1 = bbox
        offset = dn_offset(processing_baseline(product))
        rgb = np.stack([(a[y0:y1, x0:x1].astype(np.float64) - offset) / 10000.0 for a in bands])
        rgb = (np.clip(rgb * 2.5, 0, 1) * 255).astype(np.uint8)  # the SigLIP input scaling
        xs, ys = transform("EPSG:4326", profile["crs"], [site["lon"]], [site["lat"]])
        r, c = rowcol(profile["transform"], xs[0], ys[0])
        r, c = r - y0, c - x0
        if 0 <= r < rgb.shape[1] and 0 <= c < rgb.shape[2]:
            rgb[:, max(r - 12, 0) : r + 13, max(c - 1, 0) : c + 2] = [[[255]], [[0]], [[255]]]
            rgb[:, max(r - 1, 0) : r + 2, max(c - 12, 0) : c + 13] = [[[255]], [[0]], [[255]]]
        tiles.append(rgb)
    cols = 4
    rows_n = -(-len(tiles) // cols)
    size = 384 + 8
    sheet = np.full((3, rows_n * size, cols * size), 255, np.uint8)
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        sheet[:, r * size : r * size + t.shape[1], c * size : c * size + t.shape[2]] = t
    with rasterio.open(
        out, "w", driver="PNG", width=sheet.shape[2], height=sheet.shape[1], count=3, dtype="uint8"
    ) as ds:
        ds.write(sheet)


def main() -> None:
    import pyarrow.parquet as pq

    work = work_dir()
    plants = fetch_uspvdb(work)
    t = pq.read_table(work / "embeddings.parquet", columns=["fragment_id", "cell_id", "imagery_date", "lat", "lon"])
    fragments = {
        "fragment_ids": np.array(t.column("fragment_id").to_pylist()),
        "cell_ids": np.array(t.column("cell_id").to_pylist()),
        "imagery_dates": np.array(t.column("imagery_date").to_pylist()),
        "lats": t.column("lat").to_numpy(),
        "lons": t.column("lon").to_numpy(),
    }
    kept, dropped = [], []
    for p in candidates(plants):
        site, reason = check_site(p, fragments)
        if site is not None:
            kept.append(site)
        else:
            dropped.append({"name": p["p_name"], "in_service_year": p["p_year"], "reason": reason})
    contact_sheet(kept, work / "reference_sites_all.png")  # every site that passed the automatic checks
    kept, rejected = apply_visual_check(kept, VISUAL_CHECK)
    dropped += rejected
    (data_dir() / "reference_sites.json").write_text(json.dumps(kept, indent=1) + "\n")
    source = json.loads((work / "uspvdb_co.source.json").read_text())
    record = source | {
        "colorado_projects": len(plants),
        "candidates": len(kept) + len(dropped),
        "min_area_m2": MIN_AREA_M2,
        "kept": [s["name"] for s in kept],
        "dropped": dropped,
    }
    (work / "reference_sites.source.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record, indent=2))
    contact_sheet(kept, work / "reference_sites.png")
    print(f"contact sheet -> {work / 'reference_sites.png'}")


if __name__ == "__main__":
    main()
