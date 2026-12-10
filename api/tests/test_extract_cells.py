"""extract/cells.py on small synthetic index tables (no Major TOM data in the repo)."""

import itertools
import struct
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from extract.cells import (
    assign_counties,
    county_polygons,
    footprint_ring,
    load_colorado_cells,
    polygon_wkb,
)
from sitescout.geo import haversine_km


def write_index(tmp_path: Path, rows: list[dict]) -> Path:
    """A VIIRS INDEX.parquet with only the columns extraction reads."""
    path = tmp_path / "INDEX.parquet"
    pq.write_table(
        pa.table(
            {
                "id": [r["id"] for r in rows],
                "admin:state": [r["state"] for r in rows],
                "admin:district": [r["district"] for r in rows],
                "year": pa.array([r["year"] for r in rows], pa.uint16()),
            }
        ),
        path,
    )
    return path


def write_dem_meta(tmp_path: Path, rows: list[tuple[str, float, float]]) -> Path:
    path = tmp_path / "metadata.parquet"
    pq.write_table(
        pa.table(
            {
                "grid_cell": [r[0] for r in rows],
                "centre_lat": [r[1] for r in rows],
                "centre_lon": [r[2] for r in rows],
                "crs": ["EPSG:32613"] * len(rows),
            }
        ),
        path,
    )
    return path


# ---------------------------------------------------------------- selecting Colorado's cells


def test_keeps_colorado_and_normalizes_ids(tmp_path: Path) -> None:
    index = write_index(
        tmp_path,
        [
            {"id": "MT10_436U_896L", "state": "Colorado", "district": "Lincoln", "year": 2019},
            {"id": "MT10_460U_900L", "state": "Wyoming", "district": "Laramie", "year": 2020},
        ],
    )
    dem = write_dem_meta(tmp_path, [("436U_896L", 39.21, -103.73), ("460U_900L", 41.3, -104.8)])
    cells = load_colorado_cells(index, dem)
    assert [c["cell_id"] for c in cells] == ["436U_896L"]
    assert cells[0]["district"] == "Lincoln"
    assert (cells[0]["lat"], cells[0]["lon"]) == (39.21, -103.73)
    assert cells[0]["utm_crs"] == "EPSG:32613"


def test_a_cell_in_two_years_appears_once_with_the_later_year(tmp_path: Path) -> None:
    index = write_index(
        tmp_path,
        [
            {"id": "MT10_416U_948L", "state": "Colorado", "district": "Montezuma", "year": 2020},
            {"id": "MT10_416U_948L", "state": "Colorado", "district": "Montezuma", "year": 2022},
        ],
    )
    dem = write_dem_meta(tmp_path, [("416U_948L", 37.4, -108.6)])
    cells = load_colorado_cells(index, dem)
    assert len(cells) == 1
    assert cells[0]["viirs_year"] == 2022


def test_cells_are_sorted_by_id(tmp_path: Path) -> None:
    index = write_index(
        tmp_path,
        [
            {"id": "MT10_440U_900L", "state": "Colorado", "district": "Weld", "year": 2021},
            {"id": "MT10_420U_900L", "state": "Colorado", "district": "Otero", "year": 2021},
        ],
    )
    dem = write_dem_meta(tmp_path, [("440U_900L", 39.6, -104.0), ("420U_900L", 37.8, -104.0)])
    assert [c["cell_id"] for c in load_colorado_cells(index, dem)] == ["420U_900L", "440U_900L"]


def test_a_colorado_cell_missing_from_dem_metadata_fails_loudly(tmp_path: Path) -> None:
    index = write_index(tmp_path, [{"id": "MT10_436U_896L", "state": "Colorado", "district": "Lincoln", "year": 2019}])
    dem = write_dem_meta(tmp_path, [("999U_999L", 39.0, -104.0)])
    with pytest.raises(ValueError, match="436U_896L"):
        load_colorado_cells(index, dem)


# ---------------------------------------------------------------- counties

# Two toy "counties" split at 105 W, inside Colorado's latitude range.
CENSUS = {
    "type": "FeatureCollection",
    "features": [
        {
            "properties": {"BASENAME": "Larimer"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[-106.2, 40.25], [-105.0, 40.25], [-105.0, 41.0], [-106.2, 41.0], [-106.2, 40.25]]],
            },
        },
        {
            "properties": {"BASENAME": "Weld"},
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": [[[[-105.0, 40.0], [-104.0, 40.0], [-104.0, 41.0], [-105.0, 41.0], [-105.0, 40.0]]]],
            },
        },
    ],
}


def cell(cell_id: str, lat: float, lon: float, district: str) -> dict:
    return {
        "cell_id": cell_id,
        "lat": lat,
        "lon": lon,
        "utm_crs": "EPSG:32613",
        "district": district,
        "viirs_year": 2020,
    }


def test_county_polygons_reads_polygon_and_multipolygon() -> None:
    polygons = county_polygons(CENSUS)
    assert set(polygons) == {"Larimer", "Weld"}
    assert len(polygons["Weld"]) == 1


def test_colorado_district_is_kept() -> None:
    result = assign_counties([cell("a", 40.5, -104.5, "Weld")], county_polygons(CENSUS))
    assert result == [("Weld", "admin:district")]


def test_wyoming_labeled_cell_gets_its_colorado_county_from_census() -> None:
    result = assign_counties([cell("b", 40.9, -105.5, "Laramie")], county_polygons(CENSUS))
    assert result == [("Larimer", "census")]


def square(lat: float, lon: float, _crs: str, half_deg: float = 0.05) -> list[tuple[float, float]]:
    """A stand-in footprint: a small lon/lat square around the center."""
    return [
        (lon - half_deg, lat - half_deg),
        (lon + half_deg, lat - half_deg),
        (lon + half_deg, lat + half_deg),
        (lon - half_deg, lat + half_deg),
        (lon - half_deg, lat - half_deg),
    ]


def test_center_across_the_state_line_takes_the_county_with_most_of_the_footprint() -> None:
    # Center 0.02 deg north of Colorado; the footprint's southern part is in Larimer (west of 105 W) and a
    # sliver in Weld (east of 105 W): most of the in-Colorado part is Larimer.
    result = assign_counties([cell("c", 41.02, -105.03, "Laramie")], county_polygons(CENSUS), footprint=square)
    assert result == [("Larimer", "census-footprint")]


def test_out_of_state_label_with_no_census_county_fails_loudly() -> None:
    with pytest.raises(ValueError, match="far"):
        assign_counties([cell("far", 38.0, -107.0, "Sweetwater")], county_polygons(CENSUS), footprint=square)


# ---------------------------------------------------------------- footprints


def test_polygon_wkb_encodes_a_closed_ring() -> None:
    ring = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    wkb = polygon_wkb(ring)
    byte_order, geom_type, n_rings, n_points = struct.unpack("<BIII", wkb[:13])
    assert (byte_order, geom_type, n_rings, n_points) == (1, 3, 1, 5)
    assert struct.unpack("<10d", wkb[13:]) == (0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 0.0)


def test_polygon_wkb_closes_an_open_ring() -> None:
    wkb = polygon_wkb([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])
    assert struct.unpack("<I", wkb[9:13]) == (4,)


def test_footprint_is_the_dem_patch_square() -> None:
    pytest.importorskip("rasterio", reason="needs the extract group")
    lat, lon = 39.2108, -103.7276
    ring = footprint_ring(lat, lon, "EPSG:32613")
    assert len(ring) == 5 and ring[0] == ring[-1]
    sides = [haversine_km(a[1], a[0], b[1], b[0]) for a, b in itertools.pairwise(ring)]
    assert all(s == pytest.approx(10.68, abs=0.03) for s in sides)  # 356 px x 30 m, slightly off-scale in UTM
    centre_lon = sum(p[0] for p in ring[:4]) / 4
    centre_lat = sum(p[1] for p in ring[:4]) / 4
    assert haversine_km(lat, lon, centre_lat, centre_lon) < 0.05
