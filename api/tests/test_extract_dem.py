"""extract/dem.py: per-cell terrain statistics from DEM GeoTIFF bytes, and resumable shard bookkeeping."""

import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from extract.dem import SCHEMA, terrain_row
from extract.parts import combine_parts, part_path, pending
from tests.terrain_synthetic import plane

RECORDED = Path(__file__).parent / "fixtures" / "recorded" / "dem_436U_896L.tif"


def geotiff(dem: np.ndarray, pixel_m: float = 30.0, nodata: float | None = -32767.0) -> bytes:
    rasterio = pytest.importorskip("rasterio", reason="needs the extract group")
    from rasterio.transform import from_origin

    with rasterio.MemoryFile() as mem:
        with mem.open(
            driver="GTiff",
            height=dem.shape[0],
            width=dem.shape[1],
            count=1,
            dtype="float32",
            crs="EPSG:32613",
            transform=from_origin(600000.0, 4350000.0, pixel_m, pixel_m),
            nodata=nodata,
        ) as ds:
            ds.write(dem.astype("float32"), 1)
        return mem.read()


# ---------------------------------------------------------------- one cell


def test_tilted_plane_patch() -> None:
    row = terrain_row("436U_896L", geotiff(plane(10.0, 180.0, size=40)))
    assert row["cell_id"] == "436U_896L"
    assert row["slope_p90_deg"] == pytest.approx(10.0, abs=0.2)
    assert row["south_fraction"] == 1.0
    assert row["valid_fraction"] == 1.0
    assert row["terrain_note"] is None


def test_pixel_size_comes_from_the_file() -> None:
    row = terrain_row("x", geotiff(plane(10.0, 180.0, size=40, pixel_m=30.0), pixel_m=60.0))
    assert row["slope_p90_deg"] == pytest.approx(math.degrees(math.atan(math.tan(math.radians(10.0)) / 2)), abs=0.1)


def test_partial_patch_is_kept_with_a_note() -> None:
    dem = np.full((22, 22), 1600.0)
    dem[1:11, 1:21] = -32767.0
    row = terrain_row("x", geotiff(dem))
    assert row["flat_fraction"] == 1.0
    assert row["valid_fraction"] == pytest.approx(0.45)
    assert row["terrain_note"] == "partial coverage: valid_fraction 0.45"


def test_empty_patch_has_null_statistics_and_a_reason() -> None:
    row = terrain_row("x", geotiff(np.full((10, 10), -32767.0)))
    assert row["slope_p90_deg"] is None and row["elevation_mean_m"] is None
    assert row["valid_fraction"] == 0.0
    assert row["terrain_note"] == "no valid pixels"


def test_unreadable_bytes_are_recorded_not_raised() -> None:
    pytest.importorskip("rasterio", reason="needs the extract group")
    row = terrain_row("x", b"not a tiff")
    assert row["slope_p90_deg"] is None
    assert row["terrain_note"].startswith("unreadable GeoTIFF")


# ---------------------------------------------------------------- resuming


def write_part(parts: Path, shard: str, cell_ids: list[str]) -> None:
    rows = [terrain_row_stub(c) for c in cell_ids]
    pq.write_table(pa.Table.from_pylist(rows), part_path(parts, shard))


def terrain_row_stub(cell_id: str) -> dict:
    return {
        "cell_id": cell_id,
        "slope_mean_deg": 1.0,
        "slope_p90_deg": 2.0,
        "flat_fraction": 0.9,
        "south_fraction": 0.1,
        "elevation_mean_m": 1600.0,
        "valid_fraction": 1.0,
        "terrain_note": None,
    }


def test_pending_shards_skips_finished_ones(tmp_path: Path) -> None:
    write_part(tmp_path, "images/part_00001.parquet", ["1U_1L"])
    shards = ["images/part_00001.parquet", "images/part_00002.parquet"]
    assert pending(shards, tmp_path) == ["images/part_00002.parquet"]


def test_combine_sorts_by_cell_id(tmp_path: Path) -> None:
    write_part(tmp_path, "images/part_00002.parquet", ["2U_1L", "1U_9L"])
    write_part(tmp_path, "images/part_00001.parquet", ["1U_1L"])
    table = combine_parts(tmp_path, SCHEMA, ["1U_1L", "1U_9L", "2U_1L"])
    assert table.column("cell_id").to_pylist() == ["1U_1L", "1U_9L", "2U_1L"]


def test_combine_fails_on_a_missing_cell(tmp_path: Path) -> None:
    write_part(tmp_path, "images/part_00001.parquet", ["1U_1L"])
    with pytest.raises(ValueError, match="2U_2L"):
        combine_parts(tmp_path, SCHEMA, ["1U_1L", "2U_2L"])


# ---------------------------------------------------------------- the recorded real patch (Task 1)

# USGS 3DEP elevations from the Elevation Point Query Service (epqs.nationalmap.gov), queried 2026-12-10.
USGS_SPOT_HEIGHTS_M = [
    (-103.7276, 39.2108, 1702.8),  # cell center
    (-103.7000, 39.1800, 1690.3),
    (-103.7600, 39.2400, 1702.4),
]


@pytest.mark.skipif(not RECORDED.exists(), reason="recorded patches are git-ignored until OQ3 is settled")
@pytest.mark.parametrize(("lon", "lat", "usgs_m"), USGS_SPOT_HEIGHTS_M)
def test_recorded_dem_matches_usgs_spot_heights(lon: float, lat: float, usgs_m: float) -> None:
    rasterio = pytest.importorskip("rasterio", reason="needs the extract group")
    from rasterio.warp import transform

    with rasterio.open(RECORDED) as ds:
        (x,), (y,) = transform("EPSG:4326", ds.crs, [lon], [lat])
        dem_m = float(next(ds.sample([(x, y)]))[0])
    assert dem_m == pytest.approx(usgs_m, abs=30.0)
