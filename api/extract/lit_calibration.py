"""Calibrate LIT_MIN_RADIANCE (Task 8; SPEC.md Definitions, "Lit block").

Run from api/ after `extract.viirs` and `extract.dem`:  uv run python -m extract.lit_calibration
Writes data/work/lit_calibration.json and prints the chosen value with its evidence.

Lit samples: every Colorado incorporated place with more than 1,000 people (2020 Census base), at the
block nearest its Gazetteer internal point. Unlit samples: open-rangeland blocks, drawn with a fixed seed
from flat cells (flat_fraction >= 0.6) at least RANGE_MIN_KM from any Census place, incorporated or not,
spread evenly over the composite years. Sources are public-domain Census files, cached under data/work/census.
"""

import csv
import json
import random
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from extract.sources import work_dir
from extract.viirs import choose_threshold, classify
from sitescout.geo import haversine_km

GAZETTEER_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2020_Gazetteer/2020_gaz_place_08.txt"
POPULATION_URL = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024_8.csv"
MIN_POPULATION = 1000
RANGE_MIN_KM = 25.0
RANGE_SAMPLES_PER_YEAR = 10
NEAREST_BLOCK_MAX_KM = 0.75  # a town point farther than this from any block lies outside the block grids
SEED = 20261210


def fetch(url: str, path: Path) -> Path:
    if not path.exists():
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (sitescout extraction)"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            path.write_bytes(resp.read())
    return path


def census_places(cache: Path) -> list[dict[str, Any]]:
    """Every Colorado Census place (incorporated or CDP) with its internal point and, if incorporated, 2020 base population."""
    cache.mkdir(parents=True, exist_ok=True)
    gaz = fetch(GAZETTEER_URL, cache / "gaz_place_08_2020.txt")
    pop = fetch(POPULATION_URL, cache / "sub-est2024_8.csv")
    population = {
        r["PLACE"]: int(r["ESTIMATESBASE2020"])
        for r in csv.DictReader(pop.open(encoding="latin-1"))
        if r["SUMLEV"] == "162"
    }
    places = []
    for r in csv.DictReader(gaz.open(encoding="latin-1"), delimiter="\t"):
        r = {k.strip(): v.strip() for k, v in r.items()}
        code = r["GEOID"][2:]
        places.append(
            {
                "name": r["NAME"],
                "lat": float(r["INTPTLAT"]),
                "lon": float(r["INTPTLONG"]),
                "incorporated": code in population,
                "population": population.get(code),
            }
        )
    return places


def main() -> None:
    out = work_dir()
    places = census_places(out / "census")
    con = duckdb.connect()
    blocks = con.execute(f"""
        select b.cell_id, b.block, b.lat, b.lon, b.radiance, b.year, t.flat_fraction
        from read_parquet('{out / "viirs_blocks.parquet"}') b
        join read_parquet('{out / "terrain.parquet"}') t using (cell_id)
    """).fetchall()
    lat = np.array([b[2] for b in blocks])
    lon = np.array([b[3] for b in blocks])

    # Lit samples: towns over MIN_POPULATION, at their nearest block.
    lit, lit_detail = {}, {}
    towns = [p for p in places if p["incorporated"] and p["population"] > MIN_POPULATION]
    for t in towns:
        d = haversine_km(t["lat"], t["lon"], lat, lon)
        k = int(np.argmin(d))
        if d[k] > NEAREST_BLOCK_MAX_KM:
            continue
        name = t["name"].removesuffix(" city").removesuffix(" town")
        lit[name] = blocks[k][4]
        lit_detail[name] = {"population": t["population"], "cell_id": blocks[k][0], "year": blocks[k][5]}

    # Unlit samples: flat-cell blocks far from every Census place, the same number from each year.
    plat = np.array([p["lat"] for p in places])
    plon = np.array([p["lon"] for p in places])
    far = defaultdict(list)
    for i, b in enumerate(blocks):
        if b[6] is not None and b[6] >= 0.6 and haversine_km(lat[i], lon[i], plat, plon).min() >= RANGE_MIN_KM:
            far[b[5]].append(i)
    rng = random.Random(SEED)
    unlit, unlit_detail = {}, {}
    for year in sorted(far):
        for i in rng.sample(far[year], min(RANGE_SAMPLES_PER_YEAR, len(far[year]))):
            name = f"{blocks[i][0]}#{blocks[i][1]}"
            unlit[name] = blocks[i][4]
            unlit_detail[name] = {"lat": round(lat[i], 4), "lon": round(lon[i], 4), "year": blocks[i][5]}

    threshold = choose_threshold(list(lit.values()), list(unlit.values()))
    result = classify(threshold, lit, unlit)
    report = {
        **result,
        "missed_lit": {k: {"radiance": v, **lit_detail[k]} for k, v in result["missed_lit"].items()},
        "missed_unlit": {k: {"radiance": v, **unlit_detail[k]} for k, v in result["missed_unlit"].items()},
        "towns_by_year": dict(sorted(defaultdict(int, _count(lit_detail)).items())),
        "rangeland_by_year": dict(sorted(_count(unlit_detail).items())),
        "town_radiance_quantiles": _quantiles(lit.values()),
        "rangeland_radiance_quantiles": _quantiles(unlit.values()),
        "towns_outside_block_grids": len(towns) - len(lit),
        "samples": {"lit": {k: {"radiance": v, **lit_detail[k]} for k, v in sorted(lit.items())},
                    "unlit": {k: {"radiance": v, **unlit_detail[k]} for k, v in sorted(unlit.items())}},
    }  # fmt: skip
    (out / "lit_calibration.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "samples"}, indent=1))


def _count(detail: dict[str, dict[str, Any]]) -> dict[int, int]:
    counts: dict[int, int] = defaultdict(int)
    for d in detail.values():
        counts[d["year"]] += 1
    return counts


def _quantiles(values: Any) -> dict[str, float]:
    v = np.array(list(values))
    return {f"p{q}": round(float(np.percentile(v, q)), 3) for q in (0, 5, 25, 50, 75, 95, 100)}


if __name__ == "__main__":
    main()
