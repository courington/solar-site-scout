"""The committed fixture store matches its builder, and holds nothing but synthetic data."""

import json
from pathlib import Path

import pyarrow.parquet as pq

from tests.fixtures.build_fixture_store import STORE_DIR, build


def test_committed_store_matches_the_builder(tmp_path: Path) -> None:
    build(tmp_path)
    for name in ("cells.parquet", "embeddings.parquet"):
        assert pq.read_table(tmp_path / name).equals(pq.read_table(STORE_DIR / name)), name
    for name in ("regions.json", "manifest.json", "reference_sites.json"):
        assert json.loads((tmp_path / name).read_text()) == json.loads((STORE_DIR / name).read_text()), name


def test_store_is_small_and_marked_synthetic() -> None:
    assert sum(p.stat().st_size for p in STORE_DIR.iterdir()) < 50_000
    assert json.loads((STORE_DIR / "manifest.json").read_text())["synthetic"] is True
