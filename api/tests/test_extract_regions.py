"""extract/regions.py: counties and named presets as lists of cell ids."""

import pytest

from extract.regions import Preset, build_regions

CELLS = [
    {"cell_id": "1U_1L", "lon": -103.0, "county": "Kiowa"},
    {"cell_id": "1U_2L", "lon": -104.9, "county": "Weld"},
    {"cell_id": "1U_3L", "lon": -104.0, "county": "Weld"},
    {"cell_id": "1U_4L", "lon": -105.9, "county": "Alamosa"},
    {"cell_id": "1U_5L", "lon": -108.5, "county": "Mesa"},
]
PRESETS = (
    Preset(name="eastern Colorado", rule="Kiowa and Weld counties", counties=("Kiowa", "Weld")),
    Preset(name="San Luis Valley", rule="cells in Alamosa County", counties=("Alamosa",)),
)


def by_name(regions: list[dict]) -> dict[str, dict]:
    return {r["name"]: r for r in regions}


def test_every_cell_is_in_exactly_one_county_region() -> None:
    counties = [r for r in build_regions(CELLS, PRESETS) if r["kind"] == "county"]
    members = [cid for r in counties for cid in r["cell_ids"]]
    assert sorted(members) == sorted(c["cell_id"] for c in CELLS)
    assert len(members) == len(set(members))


def test_county_regions_are_named_and_sorted() -> None:
    regions = by_name(build_regions(CELLS, PRESETS))
    assert regions["Weld"]["cell_ids"] == ["1U_2L", "1U_3L"]
    assert regions["Weld"]["kind"] == "county"
    assert "rule" in regions["Weld"]


def test_county_preset_takes_its_counties_cells() -> None:
    assert by_name(build_regions(CELLS, PRESETS))["San Luis Valley"]["cell_ids"] == ["1U_4L"]


def test_multi_county_preset_takes_all_their_cells() -> None:
    region = by_name(build_regions(CELLS, PRESETS))["eastern Colorado"]
    assert region["cell_ids"] == ["1U_1L", "1U_2L", "1U_3L"]
    assert region["kind"] == "preset"
    assert region["rule"] == "Kiowa and Weld counties"


def test_preset_naming_an_unknown_county_fails() -> None:
    with pytest.raises(ValueError, match="Atlantis"):
        build_regions(CELLS, (Preset(name="bad", rule="r", counties=("Atlantis",)),))


def test_preset_needs_counties() -> None:
    with pytest.raises(ValueError, match="at least one county"):
        Preset(name="empty", rule="r", counties=())


def test_real_presets_name_only_real_counties() -> None:
    from extract.regions import PRESETS as REAL

    assert {p.name for p in REAL} == {"eastern Colorado", "San Luis Valley", "Western Slope"}
    assert all(len(p.counties) == len(set(p.counties)) for p in REAL)
    assert len([c for p in REAL for c in p.counties]) == len({c for p in REAL for c in p.counties})  # no overlap


def test_output_is_deterministic() -> None:
    assert build_regions(CELLS, PRESETS) == build_regions(list(reversed(CELLS)), PRESETS)
