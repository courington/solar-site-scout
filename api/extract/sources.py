"""Where extraction reads from: pinned Major TOM revisions, the Census county outlines, and data paths."""

import datetime as dt
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# Hugging Face commit hashes, pinned in Task 1 (SPEC.md, Probe Results).
REVISIONS = {
    "Major-TOM/Core-DEM": "4786b8bf0fd94da0856ba9ccbf15e91e5a91c76d",
    "Major-TOM/Core-VIIRS-Nighttime-Light": "af5cda33f6bab068ab7f07439917945c2da2127f",
    "Major-TOM/Core-S2L2A": "b7612203f1c2c3918558afc67b4dffe9279900f6",
    "Major-TOM/Core-S2RGB-SigLIP": "7bca9c6ddcdfcec5dfa6d0cdbcd5334ab2829e12",
}

# 2020 Census county outlines from TIGERweb (public domain), Colorado only, generalized to about 100 m.
CENSUS_COUNTIES_LAYER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_Census2020/MapServer/82"
COLORADO_FIPS = "08"


def data_dir() -> Path:
    """The store directory: SITESCOUT_DATA_DIR, or data/ at the repository root (git-ignored)."""
    return Path(os.environ.get("SITESCOUT_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))


def work_dir() -> Path:
    """Intermediate files that later steps join into the final store (plan, Architecture Decision 4)."""
    path = data_dir() / "work"
    path.mkdir(parents=True, exist_ok=True)
    return path


def hf_file(repo: str, filename: str) -> Path:
    """A file from a pinned dataset revision, cached by huggingface_hub."""
    from huggingface_hub import hf_hub_download  # extract group only

    return Path(hf_hub_download(repo, filename, repo_type="dataset", revision=REVISIONS[repo]))


def census_query_url() -> str:
    params = {
        "where": f"STATE='{COLORADO_FIPS}'",
        "outFields": "BASENAME,GEOID",
        "returnGeometry": "true",
        "outSR": "4326",
        "maxAllowableOffset": "0.001",
        "f": "geojson",
    }
    return f"{CENSUS_COUNTIES_LAYER}/query?{urllib.parse.urlencode(params)}"


def census_counties(cache: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """Colorado's county outlines as GeoJSON, fetched once and cached, with a record of where they came from."""
    record_path = cache.with_suffix(".source.json")
    if cache.exists() and record_path.exists():
        return json.loads(cache.read_text()), json.loads(record_path.read_text())
    url = census_query_url()
    with urllib.request.urlopen(url, timeout=60) as resp:
        raw = resp.read()
    geojson = json.loads(raw)
    if len(geojson.get("features", [])) != 64:
        raise ValueError(f"expected Colorado's 64 counties from TIGERweb, got {len(geojson.get('features', []))}")
    record = {"url": url, "retrieved": dt.date.today().isoformat(), "license": "public domain (US Census Bureau)"}
    cache.write_bytes(raw)
    record_path.write_text(json.dumps(record, indent=2))
    return geojson, record
