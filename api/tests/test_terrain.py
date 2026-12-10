"""terrain.py: Horn's slope and aspect, and the per-cell statistics in SPEC.md Definitions."""

import math

import numpy as np
import pytest

from sitescout.terrain import horn_slope_aspect, slope_stats
from tests.terrain_synthetic import angle_diff_deg, cone, plane

NODATA = -32767.0

# ---------------------------------------------------------------- slope and aspect


@pytest.mark.parametrize("aspect", [0.0, 90.0, 180.0, 270.0, 135.0])
def test_tilted_plane_has_its_slope_and_aspect(aspect: float) -> None:
    slope, asp = horn_slope_aspect(plane(10.0, aspect), pixel_m=30.0)
    assert np.nanmean(slope) == pytest.approx(10.0, abs=0.2)
    assert angle_diff_deg(float(np.nanmedian(asp)), aspect) < 1.0


def test_hand_computed_horn_example() -> None:
    # 3x3 window a..i, row 0 north. Horn: gx = ((c+2f+i)-(a+2d+g))/8, gy_north = ((a+2b+c)-(g+2h+i))/8.
    dem = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 10.0]])
    gx = ((3 + 2 * 6 + 10) - (1 + 2 * 4 + 7)) / 8  # 1.125: rises to the east
    gy = ((1 + 2 * 2 + 3) - (7 + 2 * 8 + 10)) / 8  # -3.125: rises to the south
    slope, asp = horn_slope_aspect(dem, pixel_m=1.0)
    assert slope[1, 1] == pytest.approx(math.degrees(math.atan(math.hypot(gx, gy))))
    # Downslope points north and a little west.
    assert asp[1, 1] == pytest.approx(math.degrees(math.atan2(-gx, -gy)) % 360)
    assert 330 < asp[1, 1] < 345


def test_edge_pixels_have_no_slope() -> None:
    slope, asp = horn_slope_aspect(plane(10.0, 180.0, size=8), pixel_m=30.0)
    for edge in (slope[0, :], slope[-1, :], slope[:, 0], slope[:, -1], asp[0, :]):
        assert np.isnan(edge).all()
    assert not np.isnan(slope[1:-1, 1:-1]).any()


def test_flat_ground_has_zero_slope_and_no_aspect() -> None:
    slope, asp = horn_slope_aspect(np.full((10, 10), 1600.0), pixel_m=30.0)
    assert np.nanmax(slope) == 0.0
    assert np.isnan(asp[1:-1, 1:-1]).all()


def test_pixel_size_scales_slope() -> None:
    dem = plane(10.0, 180.0, pixel_m=30.0)
    slope_60, _ = horn_slope_aspect(dem, pixel_m=60.0)
    expected = math.degrees(math.atan(math.tan(math.radians(10.0)) / 2))
    assert np.nanmean(slope_60) == pytest.approx(expected, abs=0.05)


def test_nodata_neighbors_void_the_window() -> None:
    dem = plane(10.0, 180.0, size=10)
    dem[5, 5] = NODATA
    slope, _ = horn_slope_aspect(dem, pixel_m=30.0, nodata=NODATA)
    assert np.isnan(slope[4:7, 4:7]).all()
    assert not np.isnan(slope[1, 1])


# ---------------------------------------------------------------- per-cell statistics


def test_flat_plane_statistics() -> None:
    stats = slope_stats(np.full((20, 20), 1600.0))
    assert stats["flat_fraction"] == 1.0
    assert stats["slope_mean_deg"] == 0.0
    assert stats["slope_p90_deg"] == 0.0
    assert stats["south_fraction"] == 0.0
    assert stats["elevation_mean_m"] == pytest.approx(1600.0)
    assert stats["valid_fraction"] == 1.0


def test_tilted_plane_statistics() -> None:
    stats = slope_stats(plane(10.0, 180.0))
    assert stats["slope_mean_deg"] == pytest.approx(10.0, abs=0.2)
    assert stats["slope_p90_deg"] == pytest.approx(10.0, abs=0.2)
    assert stats["flat_fraction"] == 0.0


@pytest.mark.parametrize(("slope", "expected"), [(4.9, 1.0), (5.1, 0.0)])
def test_flat_fraction_uses_the_threshold(slope: float, expected: float) -> None:
    assert slope_stats(plane(slope, 90.0), flat_max_deg=5.0)["flat_fraction"] == expected


@pytest.mark.parametrize(("slope", "aspect", "expected"), [(10.0, 180.0, 1.0), (10.0, 0.0, 0.0), (1.0, 180.0, 0.0)])
def test_south_fraction_needs_south_aspect_and_some_slope(slope: float, aspect: float, expected: float) -> None:
    assert slope_stats(plane(slope, aspect))["south_fraction"] == expected


def test_cone_is_about_a_quarter_south_facing() -> None:
    stats = slope_stats(cone(8.0))
    assert stats["south_fraction"] == pytest.approx(0.25, abs=0.02)
    assert stats["slope_mean_deg"] == pytest.approx(8.0, abs=0.3)


def test_nodata_lowers_valid_fraction_and_is_excluded() -> None:
    dem = np.full((22, 22), 1600.0)
    dem[1:11, 1:21] = NODATA  # half of the 20x20 interior
    stats = slope_stats(dem)
    # The nodata rows plus the row of windows bordering them lose their slope: 11 of 20 interior rows.
    assert stats["valid_fraction"] == pytest.approx(9 / 20)
    assert stats["elevation_mean_m"] == pytest.approx(1600.0)
    assert stats["flat_fraction"] == 1.0


def test_all_nodata_patch() -> None:
    stats = slope_stats(np.full((10, 10), NODATA))
    assert stats["valid_fraction"] == 0.0
    assert math.isnan(stats["slope_mean_deg"])
    assert math.isnan(stats["elevation_mean_m"])
