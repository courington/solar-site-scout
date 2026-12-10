"""Where extraction reads from: pinned Major TOM revisions, the Census county outlines, and data paths."""

import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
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


def shard_from_url(url: str) -> str:
    """A metadata parquet_url ('.../resolve/main/images/part_02539.parquet') -> its path in the repo."""
    m = re.search(r"/resolve/[^/]+/(.+)$", url)
    if not m:
        raise ValueError(f"unexpected parquet_url: {url}")
    return m.group(1)


def read_rows(repo: str, shard: str, rows: list[int], columns: list[str]) -> list[dict[str, Any]]:
    """Rows of a one-row-per-row-group shard at the pinned revision, fetching only the named columns.

    One open file per shard, so its footer is read once; each row is one range read per column.
    """
    import pyarrow.parquet as pq
    from huggingface_hub import HfFileSystem  # extract group only

    fs = HfFileSystem()
    with fs.open(f"datasets/{repo}@{REVISIONS[repo]}/{shard}", "rb", block_size=1 << 20) as f:
        pf = pq.ParquetFile(f)
        out = []
        for row in rows:
            if pf.metadata.row_group(row).num_rows != 1:
                raise ValueError(f"{shard} row group {row} has {pf.metadata.row_group(row).num_rows} rows; expected 1")
            out.append(pf.read_row_group(row, columns=columns).to_pylist()[0])
        return out


def with_retries[T](fn: Callable[[], T], attempts: int = 4, first_wait_s: float = 2.0) -> T:
    """Call fn, retrying with exponential backoff (rate limits and dropped range reads)."""
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as e:
            if attempt == attempts - 1:
                raise
            wait = first_wait_s * 2**attempt
            print(f"  retrying in {wait:.0f}s after {type(e).__name__}: {e}")
            time.sleep(wait)
    raise AssertionError("unreachable")


def read_ranges(repo: str, path: str, ranges: list[tuple[int, int]]) -> list[bytes]:
    """Byte ranges (offset, size) of one file at the pinned revision, read in the order given."""
    from huggingface_hub import HfFileSystem  # extract group only

    fs = HfFileSystem()
    out = []
    with fs.open(f"datasets/{repo}@{REVISIONS[repo]}/{path}", "rb", block_size=1 << 16) as f:
        for offset, size in ranges:
            f.seek(offset)
            data = f.read(size)
            if len(data) != size:
                raise OSError(f"{path}: short read at {offset} ({len(data)} of {size} bytes)")
            out.append(data)
    return out
