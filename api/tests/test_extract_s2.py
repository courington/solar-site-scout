"""extract/s2.py: the DN offset rule, NDVI over clear pixels, product choice and the vegetation finalize step."""

from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from extract.s2 import (
    HIST_BINS,
    choose_products,
    dense_fraction,
    dn_offset,
    empty_row,
    imagery_season,
    ndvi_array,
    ndvi_bin,
    processing_baseline,
    vegetation_columns,
    vegetation_row,
)

RECORDED = Path(__file__).parent / "fixtures" / "recorded"
N9999 = "S2B_MSIL2A_20190603T173909_N9999_R098_T13SFD_20230504T045957"
N0509 = "S2A_MSIL2A_20230614T173911_N0509_R098_T13SFD_20230615T001122"


def geotiff(arr: np.ndarray) -> bytes:
    rasterio = pytest.importorskip("rasterio", reason="needs the extract group")
    from rasterio.transform import from_origin

    with rasterio.MemoryFile() as mem:
        with mem.open(
            driver="GTiff",
            height=arr.shape[0],
            width=arr.shape[1],
            count=1,
            dtype="uint16",
            crs="EPSG:32613",
            transform=from_origin(605000.0, 4345000.0, 10.0, 10.0),
        ) as ds:
            ds.write(arr.astype("uint16"), 1)
        return mem.read()


def bands(red_refl: float, nir_refl: float, offset: int, shape=(100, 100)) -> tuple[np.ndarray, np.ndarray]:
    """DN arrays that convert back to the given reflectances under a baseline's offset."""
    return np.full(shape, red_refl * 10000 + offset), np.full(shape, nir_refl * 10000 + offset)


# ---------------------------------------------------------------- the offset rule, per baseline


@pytest.mark.parametrize(
    ("product_id", "baseline", "offset"),
    [
        ("S2A_MSIL2A_20170101T000000_N0201_R000_T13SFD_20170101T000000", 201, 0),
        ("S2A_MSIL2A_20190101T000000_N0211_R000_T13SFD_20190101T000000", 211, 0),
        ("S2A_MSIL2A_20190101T000000_N0212_R000_T13SFD_20190101T000000", 212, 0),
        ("S2A_MSIL2A_20220201T000000_N0400_R000_T13SFD_20220201T000000", 400, 1000),
        ("S2A_MSIL2A_20230101T000000_N0500_R000_T13SFD_20230101T000000", 500, 1000),
        (N0509, 509, 1000),
        (N9999, 9999, 0),
        ("not a product id", None, 0),
    ],
)
def test_offset_rule_per_baseline(product_id: str, baseline: int | None, offset: int) -> None:
    assert processing_baseline(product_id) == baseline
    assert dn_offset(baseline) == offset


# ---------------------------------------------------------------- season and bins


@pytest.mark.parametrize(
    ("timestamp", "season"),
    [
        ("20191201T000000", "winter"),
        ("20190115T000000", "winter"),
        ("20190228T000000", "winter"),
        ("20190301T000000", "spring"),
        ("20190603T173909", "summer"),
        ("20190930T000000", "autumn"),
        ("20191130T000000", "autumn"),
    ],
)
def test_imagery_season_is_meteorological(timestamp: str, season: str) -> None:
    assert imagery_season(timestamp) == season


def test_ndvi_bins_are_hundredths_with_the_threshold_on_a_lower_edge() -> None:
    assert ndvi_bin(np.array([-1.0, -0.995, 0.0, 0.4999, 0.5, 0.999, 1.0])).tolist() == [0, 0, 100, 149, 150, 199, 199]


def test_dense_fraction_counts_bins_at_or_over_the_threshold() -> None:
    hist = [0] * HIST_BINS
    hist[149], hist[150], hist[190] = 3, 1, 1  # 0.49.., 0.50.., 0.90..
    assert dense_fraction(hist, 0.5) == pytest.approx(0.4)
    assert dense_fraction(hist, 0.51) == pytest.approx(0.2)
    assert dense_fraction([0] * HIST_BINS, 0.5) is None


# ---------------------------------------------------------------- one cell


def test_ndvi_uses_the_baseline_offset() -> None:
    red, nir = bands(0.05, 0.45, offset=1000)
    row = vegetation_row("436U_896L", N0509, "20230614T173911", geotiff(red), geotiff(nir), geotiff(red * 0))
    assert row["ndvi_median"] == pytest.approx(0.8, abs=1e-4)  # (0.45 - 0.05) / (0.45 + 0.05)
    assert row["clear_fraction"] == 1.0
    assert row["imagery_date"] == "2023-06-14" and row["imagery_season"] == "summer"
    assert row["processing_baseline"] == 509
    assert sum(row["ndvi_hist"]) == 100 * 100 and row["ndvi_hist"][180] == 100 * 100
    assert row["veg_note"] is None


def test_without_the_offset_the_same_dn_reads_differently() -> None:
    red, nir = bands(0.05, 0.45, offset=1000)
    row = vegetation_row("436U_896L", N9999, "20190603T173909", geotiff(red), geotiff(nir), geotiff(red * 0))
    assert row["ndvi_median"] == pytest.approx((5500 - 1500) / (5500 + 1500), abs=1e-4)


def test_clouds_and_empty_pixels_are_not_clear() -> None:
    red, nir = bands(0.05, 0.45, offset=0)
    cloud = np.zeros_like(red)
    cloud[:30] = 1  # thick cloud
    cloud[30:40] = 3  # shadow
    red[90:] = 0  # outside the swath
    row = vegetation_row("436U_896L", N9999, "20190603T173909", geotiff(red), geotiff(nir), geotiff(cloud))
    assert row["clear_fraction"] == pytest.approx(0.5)
    assert sum(row["ndvi_hist"]) == 50 * 100


def test_ndvi_stays_in_range_on_noise() -> None:
    rng = np.random.default_rng(1)
    red, nir = rng.integers(0, 12000, (2, 200, 200))
    row = vegetation_row("436U_896L", N0509, "20230614T173911", geotiff(red), geotiff(nir), geotiff(red * 0))
    assert -1.0 <= row["ndvi_median"] <= 1.0
    # Pixels at or under the offset have no reflectance and aren't counted as clear
    assert 0.8 < row["clear_fraction"] < 0.95


def test_ndvi_array_marks_unclear_pixels_nan() -> None:
    red = np.array([[1500, 1500, 0, 900]])
    nir = np.array([[5500, 5500, 5500, 5500]])
    cloud = np.array([[0, 2, 0, 0]])
    ndvi = ndvi_array(N0509, red, nir, cloud)  # offset 1000: the last pixel has no red reflectance
    assert ndvi[0, 0] == pytest.approx(0.8)
    assert np.isnan(ndvi[0, 1:]).all()


def test_no_clear_pixels_gives_null_ndvi_with_a_note() -> None:
    red, nir = bands(0.05, 0.45, offset=0)
    row = vegetation_row("436U_896L", N9999, "20190603T173909", geotiff(red), geotiff(nir), geotiff(red * 0 + 1))
    assert row["ndvi_median"] is None and row["clear_fraction"] == 0.0
    assert row["veg_note"] == "no clear pixels"


def test_unreadable_band_is_recorded_not_raised() -> None:
    pytest.importorskip("rasterio", reason="needs the extract group")
    row = vegetation_row("436U_896L", N9999, "20190603T173909", b"junk", b"junk", b"junk")
    assert row["ndvi_median"] is None and row["clear_fraction"] == 0.0
    assert row["veg_note"].startswith("unreadable GeoTIFF")
    assert row["imagery_season"] == "summer"


def test_empty_product_is_null_without_a_read() -> None:
    row = empty_row("436U_896L", N9999, "20190112T173909", nodata=1.0)
    assert row["ndvi_median"] is None and row["ndvi_hist"] is None and row["clear_fraction"] == 0.0
    assert row["imagery_season"] == "winter"
    assert row["veg_note"] == "empty product (metadata nodata 1.00)"


# ---------------------------------------------------------------- product choice


def test_lowest_nodata_then_lowest_cloud_wins() -> None:
    rows = [
        ("A", "p1", "t", 0.0, 40.0),
        ("A", "p2", "t", 0.0, 5.0),
        ("B", "p3", "t", 0.0, 0.0),
        ("B", "p4", "t", 0.2, 0.0),
        ("B", "p5", "t", 0.0, 0.0),  # a tie on both breaks on product_id
        ("C", "p6", "t", 1.0, 0.0),
    ]
    chosen = {c: p for c, p, *_ in choose_products(rows)}
    assert chosen == {"A": "p2", "B": "p3", "C": "p6"}


# ---------------------------------------------------------------- finalize


def test_vegetation_columns_null_low_clear_and_empty_cells() -> None:
    hist = [0] * HIST_BINS
    hist[120], hist[170] = 3, 1
    raw = pa.Table.from_pylist(
        [
            {"cell_id": "a", "ndvi_median": 0.21, "ndvi_hist": hist, "clear_fraction": 0.9},
            {"cell_id": "b", "ndvi_median": 0.30, "ndvi_hist": hist, "clear_fraction": 0.49},
            {"cell_id": "c", "ndvi_median": None, "ndvi_hist": None, "clear_fraction": 0.0},
        ]
    )
    cols = vegetation_columns(raw, threshold=0.5, min_clear=0.5)
    assert cols["ndvi_median"] == [0.21, None, None]
    assert cols["dense_veg_fraction"] == [0.25, None, None]


@pytest.mark.skipif(not (RECORDED / "s2_436U_896L_B04.tif").exists(), reason="recorded fixtures not present")
def test_recorded_patch_gives_plausible_ndvi() -> None:
    read = {b: (RECORDED / f"s2_436U_896L_{b}.tif").read_bytes() for b in ("B04", "B08", "cloud_mask")}
    row = vegetation_row("436U_896L", N9999, "20190603T173909", read["B04"], read["B08"], read["cloud_mask"])
    assert row["clear_fraction"] == 1.0
    assert row["ndvi_median"] == pytest.approx(0.359, abs=0.005)  # the Task 1 probe's value
    assert -1.0 <= row["ndvi_median"] <= 1.0


# ---------------------------------------------------------------- calibration helpers


def test_block_mean_needs_every_pixel_clear() -> None:
    from extract.veg_calibration import block_mean

    ndvi = np.full((7, 7), 0.5)
    ndvi[0, 0] = np.nan
    ndvi[3:6, 3:6] = np.arange(9).reshape(3, 3) / 10
    means = block_mean(ndvi, 3)
    assert means.shape == (2, 2)  # the 7th row and column are trimmed
    assert np.isnan(means[0, 0])
    assert means[1, 1] == pytest.approx(0.4)
    assert means[0, 1] == means[1, 0] == pytest.approx(0.5)


def test_pure_class_needs_a_uniform_neighborhood() -> None:
    from extract.veg_calibration import pure_class

    nlcd = np.full((5, 5), 42)
    nlcd[0, 4] = 71
    rows, cols = np.array([2, 1, 0, 4]), np.array([2, 3, 0, 4])
    assert pure_class(nlcd, rows, cols).tolist() == [42, 0, 0, 0]  # edges have no full neighborhood


def test_best_threshold_maximizes_balanced_accuracy() -> None:
    from extract.veg_calibration import best_threshold

    dense = [0.55, 0.6, 0.62, 0.7, 0.75]
    sparse = [0.15, 0.2, 0.25, 0.3, 0.33, 0.45]
    t, acc = best_threshold(dense, sparse)
    assert t == pytest.approx(0.5)  # 0.46 to 0.55 all separate the two: the middle of that plateau
    assert acc == 1.0


def test_best_threshold_trades_one_miss_against_another() -> None:
    from extract.veg_calibration import best_threshold

    # One forest block at 0.42 and one rangeland block at 0.45: keeping the forest block (cut <= 0.42)
    # costs 1 of 6 rangeland, losing it costs 1 of 5 forest, so the lower plateau wins.
    t, acc = best_threshold([0.55, 0.6, 0.62, 0.7, 0.42], [0.15, 0.2, 0.25, 0.3, 0.33, 0.45])
    assert 0.34 <= t <= 0.42
    assert acc == pytest.approx((1 + 5 / 6) / 2)


def test_best_threshold_without_samples_in_a_class_is_none() -> None:
    from extract.veg_calibration import best_threshold

    assert best_threshold([], [0.2, 0.3]) == (None, None)


# ---------------------------------------------------------------- metadata that disagrees with the shard


def test_matching_record_keeps_the_metadata_product() -> None:
    from extract.s2 import resolve_product

    assert resolve_product("440U_879L", N9999, "20190603T173909", {"grid_cell": "440U_879L", "product_id": N9999}) == (
        N9999,
        "20190603T173909",
        None,
    )


def test_same_cell_with_another_product_uses_what_was_read() -> None:
    # Core-S2L2A part_03132: metadata puts 440U_877L's April 2019 product at row 308, which holds its
    # January 2019 product again.
    from extract.s2 import resolve_product

    expected = "S2A_MSIL2A_20190419T173911_N0211_R098_T13SGD_20190419T220006"
    actual = "S2B_MSIL2A_20190114T174659_N0211_R098_T13SGD_20190114T202529"
    product, timestamp, note = resolve_product(
        "440U_877L", expected, "20190419T173911", {"grid_cell": "440U_877L", "product_id": actual}
    )
    assert (product, timestamp) == (actual, "20190114T174659")
    assert note == f"metadata listed {expected}; the shard row holds {actual}"


def test_another_cell_is_an_error() -> None:
    from extract.s2 import resolve_product

    with pytest.raises(ValueError, match="440U_878L"):
        resolve_product("440U_877L", N9999, "20190603T173909", {"grid_cell": "440U_878L", "product_id": N9999})


# ---------------------------------------------------------------- snow risk


@pytest.mark.parametrize(
    ("date", "elevation_m", "risk"),
    [
        ("2019-01-15", 1500.0, True),  # winter anywhere
        ("2019-12-03", None, True),
        ("2021-04-20", 2950.0, True),  # mountain spring
        ("2021-11-02", 2700.0, True),  # at the limit
        ("2021-04-20", 2699.0, False),  # just under it
        ("2021-04-20", None, False),  # no terrain: winter only
        ("2021-07-10", 3500.0, False),  # mountain summer
        ("2021-10-01", 3200.0, False),
    ],
)
def test_snow_risk(date: str, elevation_m: float | None, risk: bool) -> None:
    from extract.s2 import snow_risk

    assert snow_risk(date, elevation_m) is risk


def test_finalize_columns_carry_snow_risk() -> None:
    from extract.s2 import snow_risk_column

    raw = pa.Table.from_pylist(
        [
            {"cell_id": "a", "imagery_date": "2021-04-20"},
            {"cell_id": "b", "imagery_date": "2021-04-20"},
            {"cell_id": "c", "imagery_date": "2019-01-15"},
        ]
    )
    assert snow_risk_column(raw, {"a": 3000.0, "b": 1600.0}) == [True, False, True]
