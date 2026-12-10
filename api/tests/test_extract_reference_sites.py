"""extract/reference_sites.py: picking plants, finding their fragment and checking the imagery date."""

import numpy as np

from extract.reference_sites import candidates, check_site

FRAGMENTS = {
    "fragment_ids": np.array(["436U_894L:0:0", "436U_894L:0:342", "450U_902L:0:0"]),
    "cell_ids": np.array(["436U_894L", "436U_894L", "450U_902L"]),
    "imagery_dates": np.array(["2020-02-11", "2020-02-11", "2022-06-14"]),
    "lats": np.array([39.2154, 39.2154, 40.4654]),
    "lons": np.array([-103.7299, -103.6901, -104.7703]),
}


def plant(**kw):
    base = {
        "case_id": 1,
        "eia_id": 10,
        "p_name": "Test Solar",
        "p_state": "CO",
        "p_county": "Lincoln",
        "ylat": 39.2150,
        "xlong": -103.6905,
        "p_year": 2018,
        "p_cap_ac": 50.0,
        "p_area": 900_000,
        "p_img_date": 20230601,
        "p_tech_pri": "PV",
        "p_sys_type": "ground",
    }
    return base | kw


def test_candidates_are_large_ground_mounted_pv_biggest_first() -> None:
    plants = [
        plant(case_id=1, p_cap_ac=50.0),
        plant(case_id=2, p_cap_ac=80.0),
        plant(case_id=3, p_area=200_000),  # too small to dominate a 3.8 km fragment
        plant(case_id=4, p_sys_type="rooftop"),
        plant(case_id=5, p_tech_pri="CSP"),
    ]
    assert [p["case_id"] for p in candidates(plants, min_area_m2=600_000)] == [2, 1]


def test_a_plant_built_before_its_imagery_is_kept() -> None:
    kept, reason = check_site(plant(p_year=2018), FRAGMENTS)
    assert reason is None
    assert kept["fragment_id"] == "436U_894L:0:342"  # the nearest fragment center
    assert kept["cell_id"] == "436U_894L"
    assert kept["imagery_date"] == "2020-02-11"
    assert kept["in_service_year"] == 2018
    assert kept["name"] == "Test Solar"
    assert kept["area_km2"] == 0.9


def test_imagery_from_the_in_service_year_or_earlier_is_dropped() -> None:
    for year in (2020, 2021):
        kept, reason = check_site(plant(p_year=year), FRAGMENTS)
        assert kept is None
        assert reason == f"imagery 2020-02-11 is not after in-service year {year}"


def test_a_plant_outside_every_fragment_is_dropped() -> None:
    kept, reason = check_site(plant(ylat=38.0, xlong=-105.0), FRAGMENTS)
    assert kept is None and reason.startswith("not inside any fragment")


def test_the_plant_must_be_inside_the_window_square() -> None:
    # 2.3 km due east of 450U_902L:0:0's center: closer than the window's corner (2.72 km) but outside its
    # east edge (1.92 km from the center)
    lon = -104.7703 + 2.3 / (111.195 * np.cos(np.radians(40.4654)))
    kept, reason = check_site(plant(ylat=40.4654, xlong=lon, p_year=2018), FRAGMENTS)
    assert kept is None and reason.startswith("not inside any fragment")


def test_the_window_where_the_plant_is_most_central_wins() -> None:
    # Between 436U_894L's two fragments but nearer the east one's middle
    kept, _ = check_site(plant(ylat=39.2154, xlong=-103.6950, p_year=2018), FRAGMENTS)
    assert kept["fragment_id"] == "436U_894L:0:342"


def test_visual_verdicts_keep_only_plants_whose_panels_show() -> None:
    from extract.reference_sites import apply_visual_check

    sites = [{"name": "A Solar"}, {"name": "B Solar"}]
    kept, dropped = apply_visual_check(sites, {"A Solar": "panels", "B Solar": "panels at the window's edge only"})
    assert [s["name"] for s in kept] == ["A Solar"]
    assert dropped == [{"name": "B Solar", "reason": "visual check: panels at the window's edge only"}]


def test_a_plant_nobody_has_looked_at_stops_the_build() -> None:
    import pytest

    from extract.reference_sites import apply_visual_check

    with pytest.raises(ValueError, match="C Solar"):
        apply_visual_check([{"name": "C Solar"}], {})
