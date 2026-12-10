"""extract/viirs.py: 1 km block averaging, per-cell radiance statistics and the lit-threshold chooser."""

import math
from pathlib import Path

import numpy as np
import pytest

from extract.viirs import BLOCK_PX, block_grid, cell_development, choose_threshold, classify
from sitescout.geo import haversine_km

RECORDED = Path(__file__).parent / "fixtures" / "recorded" / "viirs_436U_896L_2019.tif"


def geotiff(arr: np.ndarray) -> bytes:
    rasterio = pytest.importorskip("rasterio", reason="needs the extract group")
    from rasterio.transform import from_origin

    with rasterio.MemoryFile() as mem:
        with mem.open(
            driver="GTiff",
            height=arr.shape[0],
            width=arr.shape[1],
            count=1,
            dtype="float32",
            crs="EPSG:32613",
            transform=from_origin(605000.0, 4345000.0, 10.0, 10.0),
        ) as ds:
            ds.write(arr.astype("float32"), 1)
        return mem.read()


# ---------------------------------------------------------------- block averaging


def test_patch_is_trimmed_to_a_centered_10_by_10_block_grid() -> None:
    arr = np.zeros((1056, 1056))
    arr[:28, :] = 1000.0  # the margin overlaps the neighbor cell and is ignored
    arr[28:128, 28:128] = 5.0  # the north-west block
    arr[928:1028, 928:1028] = np.arange(100.0)[None, :]  # the south-east block: mean of 0..99
    means, origin = block_grid(arr)
    assert means.shape == (10, 10)
    assert origin == 28
    assert means[0, 0] == 5.0
    assert means[9, 9] == pytest.approx(49.5)
    assert means.sum() == pytest.approx(5.0 + 49.5)


def test_exact_multiple_has_no_margin() -> None:
    means, origin = block_grid(np.ones((1000, 1000)))
    assert (means.shape, origin) == ((10, 10), 0)


def test_patch_smaller_than_a_block_fails() -> None:
    with pytest.raises(ValueError, match="smaller"):
        block_grid(np.ones((50, 50)))


# ---------------------------------------------------------------- one cell


def test_cell_statistics_and_block_positions() -> None:
    arr = np.full((1056, 1056), 0.3)
    arr[28:128, 28:128] = 40.0  # a lit north-west block
    cell, blocks = cell_development("436U_896L", 2019, geotiff(arr))
    assert cell["cell_id"] == "436U_896L" and cell["viirs_year"] == 2019
    assert cell["radiance_mean"] == pytest.approx((40.0 + 99 * 0.3) / 100, abs=1e-4)
    assert cell["radiance_p95"] == pytest.approx(0.3, abs=1e-4)  # 1% of the window is lit
    assert cell["viirs_note"] is None
    assert len(blocks) == 100
    nw, ne, sw = blocks[0], blocks[9], blocks[90]
    assert nw["radiance"] == pytest.approx(40.0) and nw["block"] == 0 and nw["year"] == 2019
    assert nw["lat"] > sw["lat"] and nw["lon"] < ne["lon"]
    assert haversine_km(nw["lat"], nw["lon"], blocks[1]["lat"], blocks[1]["lon"]) == pytest.approx(
        BLOCK_PX * 10 / 1000, abs=0.01
    )


def test_unreadable_patch_is_recorded_not_raised() -> None:
    pytest.importorskip("rasterio", reason="needs the extract group")
    cell, blocks = cell_development("x", 2020, b"not a tiff")
    assert cell["radiance_mean"] is None and blocks == []
    assert cell["viirs_note"].startswith("unreadable GeoTIFF")


def test_non_finite_pixels_are_recorded() -> None:
    arr = np.full((1056, 1056), 0.3)
    arr[500, 500] = np.nan
    cell, _ = cell_development("x", 2020, geotiff(arr))
    assert cell["viirs_note"] == "1 non-finite pixels set to 0"
    assert math.isfinite(cell["radiance_mean"])


# ---------------------------------------------------------------- choosing LIT_MIN_RADIANCE


def test_threshold_separates_clean_samples_at_the_geometric_middle_of_the_gap() -> None:
    t = choose_threshold(lit=[5.0, 10.0, 20.0], unlit=[0.2, 0.3, 0.5])
    assert t == pytest.approx(math.sqrt(0.5 * 5.0))


def test_ties_go_to_the_widest_gap() -> None:
    # Cutting between 0.3 and 0.4 or between 0.6 and 5.0 each misclassify one sample; the second gap is wider.
    t = choose_threshold(lit=[0.4, 5.0, 10.0], unlit=[0.2, 0.3, 0.6])
    assert t == pytest.approx(math.sqrt(0.6 * 5.0))


def test_classify_lists_the_misses() -> None:
    result = classify(1.0, lit={"Limon": 12.0, "Dim Town": 0.8}, unlit={"Grassland A": 0.2, "Well pad?": 3.0})
    assert result["lit_right"] == 1 and result["unlit_right"] == 1
    assert result["missed_lit"] == {"Dim Town": 0.8}
    assert result["missed_unlit"] == {"Well pad?": 3.0}


# ---------------------------------------------------------------- the recorded real patch (Task 1)


@pytest.mark.skipif(not RECORDED.exists(), reason="recorded patches are git-ignored until OQ3 is settled")
def test_recorded_viirs_patch_is_plausible() -> None:
    _cell, blocks = cell_development("436U_896L", 2019, RECORDED.read_bytes())
    radiance = sorted(b["radiance"] for b in blocks)
    assert 0.0 <= radiance[0] and radiance[-1] < 1000.0  # nW/cm2/sr
    assert radiance[len(radiance) // 2] < 1.0  # mostly dark plains
    assert radiance[-1] > 10.0  # Limon is the bright spot
