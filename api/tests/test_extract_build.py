"""extract/build.py: joining the work files into the final store, checks, manifest and determinism.

The work files here are cut from the synthetic fixture store, so the build's output can be compared with it.
"""

import hashlib
import json
import shutil
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

from extract.build import CELLS_SCHEMA, build, check_ids, join_cells
from extract.sources import REVISIONS
from sitescout.store import Store
from tests.fixtures.build_fixture_store import STORE_DIR

CELL_COLS = ["cell_id", "lat", "lon", "utm_crs", "footprint", "county", "county_source", "viirs_year"]
TERRAIN_COLS = ["cell_id", "slope_mean_deg", "slope_p90_deg", "flat_fraction", "south_fraction"]
TERRAIN_COLS += ["elevation_mean_m", "valid_fraction", "terrain_note"]
DEV_COLS = ["cell_id", "viirs_year", "radiance_mean", "radiance_p95", "viirs_note", "lit_fraction", "dev_distance_km"]
VEG_COLS = ["cell_id", "ndvi_median", "dense_veg_fraction", "clear_fraction", "imagery_date", "imagery_season"]
VEG_COLS += ["snow_risk", "s2_product_id", "veg_note"]


def fixture_parts() -> dict[str, pa.Table]:
    """The fixture's cells table cut into the four work files, rows shuffled as a worker pool might leave them."""
    cells = pq.read_table(STORE_DIR / "cells.parquet")
    order = pa.array(list(reversed(range(cells.num_rows))))
    cells = cells.take(order)
    return {
        "cells": cells.select(CELL_COLS),
        "terrain": cells.select(TERRAIN_COLS),
        "development": cells.select(DEV_COLS),
        "vegetation": cells.select(VEG_COLS),
    }


@pytest.fixture
def work(tmp_path: Path) -> Path:
    w = tmp_path / "work"
    w.mkdir()
    for name, table in fixture_parts().items():
        pq.write_table(table, w / f"{name}.parquet")
    lit = pa.table(
        {
            "cell_id": ["450U_902L", "436U_893L", "450U_902L"],
            "lat": [40.46, 39.21, 40.44],
            "lon": [-104.27, -103.53, -104.28],
            "radiance": [3.5, 0.9, 1.2],
            "year": pa.array([2020, 2020, 2020], pa.int16()),
        }
    )
    pq.write_table(lit, w / "lit_blocks.parquet")
    emb = pq.read_table(STORE_DIR / "embeddings.parquet")
    pq.write_table(emb.take(pa.array(list(reversed(range(emb.num_rows))))), w / "embeddings.parquet")
    dem, viirs = REVISIONS["Major-TOM/Core-DEM"], REVISIONS["Major-TOM/Core-VIIRS-Nighttime-Light"]
    records = {
        "cells.source.json": {
            "revisions": {"Major-TOM/Core-DEM": dem, "Major-TOM/Core-VIIRS-Nighttime-Light": viirs},
            "census": {"url": "https://census.example/counties", "retrieved": "2026-12-09", "license": "public domain"},
        },
        "terrain.source.json": {"revision": {"Major-TOM/Core-DEM": dem}},
        "viirs.source.json": {"revision": {"Major-TOM/Core-VIIRS-Nighttime-Light": viirs}},
        "vegetation.source.json": {"revision": {"Major-TOM/Core-S2L2A": REVISIONS["Major-TOM/Core-S2L2A"]}},
        "embeddings.source.json": {
            "revision": {"Major-TOM/Core-S2RGB-SigLIP": REVISIONS["Major-TOM/Core-S2RGB-SigLIP"]}
        },
        "uspvdb_co.source.json": {
            "url": "https://uspvdb.example",
            "accessed": "2026-12-10",
            "license": "public domain",
        },
    }
    for name, record in records.items():
        (w / name).write_text(json.dumps(record))
    return w


@pytest.fixture
def out(tmp_path: Path) -> Path:
    """The store directory as the earlier steps leave it: regions.json and reference_sites.json already there."""
    o = tmp_path / "data"
    o.mkdir()
    for name in ("regions.json", "reference_sites.json"):
        shutil.copy(STORE_DIR / name, o / name)
    return o


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- join_cells


def test_join_gives_the_store_schema_sorted_by_cell_id() -> None:
    joined = join_cells(**fixture_parts())
    assert joined.schema.equals(CELLS_SCHEMA)
    assert joined.column("cell_id").to_pylist() == sorted(joined.column("cell_id").to_pylist())


def test_the_fixture_store_uses_the_same_schema() -> None:
    fixture = pq.read_table(STORE_DIR / "cells.parquet")
    assert fixture.schema.equals(CELLS_SCHEMA)
    assert join_cells(**fixture_parts()).equals(fixture)


def test_a_cell_missing_from_one_step_stops_the_build() -> None:
    parts = fixture_parts()
    parts["vegetation"] = parts["vegetation"].filter(pc.not_equal(parts["vegetation"]["cell_id"], "436U_894L"))
    with pytest.raises(ValueError, match=r"vegetation.*436U_894L"):
        join_cells(**parts)


def test_a_cell_twice_in_one_step_stops_the_build() -> None:
    parts = fixture_parts()
    parts["terrain"] = pa.concat_tables([parts["terrain"], parts["terrain"].slice(0, 1)])
    with pytest.raises(ValueError, match=r"terrain.*more than once"):
        join_cells(**parts)


def test_disagreeing_viirs_years_stop_the_build() -> None:
    parts = fixture_parts()
    dev = parts["development"]
    years = pa.array([2021, *dev["viirs_year"].to_pylist()[1:]], pa.int16())
    parts["development"] = dev.set_column(dev.schema.get_field_index("viirs_year"), "viirs_year", years)
    with pytest.raises(ValueError, match="viirs_year"):
        join_cells(**parts)


# ---------------------------------------------------------------- check_ids


def ids_ok() -> dict:
    return {
        "cell_ids": {"a", "b"},
        "regions": [{"name": "R", "cell_ids": ["a"]}],
        "lit_block_cells": ["a"],
        "embedding_cells": ["a", "b"],
        "fragment_ids": ["a:0:0", "b:0:0"],
        "reference_sites": [{"name": "S", "cell_id": "a", "fragment_id": "a:0:0"}],
    }


def test_consistent_ids_pass() -> None:
    check_ids(**ids_ok())


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("regions", [{"name": "R", "cell_ids": ["a", "z"]}], "region R.*z"),
        ("lit_block_cells", ["z"], "lit_blocks.*z"),
        ("embedding_cells", ["z"], "embeddings.*z"),
        ("reference_sites", [{"name": "S", "cell_id": "a", "fragment_id": "a:9:9"}], "reference site S.*a:9:9"),
    ],
)
def test_ids_that_point_nowhere_stop_the_build(field: str, value: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_ids(**(ids_ok() | {field: value}))


# ---------------------------------------------------------------- build


def test_build_writes_the_store_layout(work: Path, out: Path) -> None:
    build(work, out, today="2026-12-10")
    names = {p.name for p in out.iterdir()}
    assert names == {
        "cells.parquet",
        "lit_blocks.parquet",
        "embeddings.parquet",
        "regions.json",
        "reference_sites.json",
        "sitescout.duckdb",
        "manifest.json",
    }
    lit = pq.read_table(out / "lit_blocks.parquet")
    assert lit.column("cell_id").to_pylist() == ["436U_893L", "450U_902L", "450U_902L"]
    assert lit.column("lat").to_pylist()[1:] == [40.44, 40.46]  # then by lat, lon
    emb = pq.read_table(out / "embeddings.parquet")
    assert emb.equals(pq.read_table(STORE_DIR / "embeddings.parquet"))


def test_the_built_store_serves_the_tools(work: Path, out: Path) -> None:
    build(work, out, today="2026-12-10")
    store = Store(out)
    assert len(store.all_cell_ids()) == 20
    assert store.reference_site("Fixture Solar One")["fragment_id"] in store.embeddings().row_of


def test_manifest_names_every_revision_and_counts(work: Path, out: Path) -> None:
    manifest = build(work, out, today="2026-12-10")
    assert json.loads((out / "manifest.json").read_text()) == manifest
    assert manifest["built"] == "2026-12-10"
    assert manifest["sources"] == REVISIONS
    assert set(manifest["other_sources"]) == {"census_counties", "uspvdb"}
    assert manifest["counts"] == {
        "cells": 20,
        "lit_blocks": 3,
        "embeddings": 80,
        "embedding_cells": 20,
        "reference_sites": 1,
        "regions": len(json.loads((out / "regions.json").read_text())),
    }
    assert manifest["years"]["viirs"] == {"2020": 20}
    assert set(manifest["years"]["s2_seasons"]) <= {"winter", "spring", "summer", "autumn"}
    assert manifest["thresholds"]["DENSE_VEG_NDVI"] == 0.4
    files = manifest["files"]
    assert set(files) == {"cells.parquet", "lit_blocks.parquet", "embeddings.parquet"}
    assert files["cells.parquet"]["sha256"] == sha256(out / "cells.parquet")
    assert manifest["total_bytes"] == sum(p.stat().st_size for p in out.iterdir() if p.name != "manifest.json")


def test_a_work_file_from_another_revision_stops_the_build(work: Path, out: Path) -> None:
    (work / "terrain.source.json").write_text(json.dumps({"revision": {"Major-TOM/Core-DEM": "0" * 40}}))
    with pytest.raises(ValueError, match=r"terrain\.source\.json.*Core-DEM"):
        build(work, out, today="2026-12-10")


def test_two_builds_give_byte_identical_parquet(work: Path, out: Path, tmp_path: Path) -> None:
    first = build(work, out, today="2026-12-10")
    again = tmp_path / "again"
    shutil.copytree(out, again)
    second = build(work, again, today="2026-12-11")
    for name in ("cells.parquet", "lit_blocks.parquet", "embeddings.parquet"):
        assert sha256(out / name) == sha256(again / name), name
    assert first["files"] == second["files"]


def test_duckdb_views_work_from_the_store_directory(work: Path, out: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    build(work, out, today="2026-12-10")
    shutil.move(out, out.parent / "moved")  # paths in the views are relative, so the store can move
    monkeypatch.chdir(out.parent / "moved")
    con = duckdb.connect("sitescout.duckdb", read_only=True)
    assert con.execute("select count(*) from cells").fetchall() == [(20,)]
    assert con.execute("select count(*) from embeddings").fetchall() == [(80,)]
    assert con.execute("select count(*) from lit_blocks").fetchall() == [(3,)]
