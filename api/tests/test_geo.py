"""geo.py: haversine distances, bounding boxes and point-in-polygon."""

import numpy as np
import pytest

from sitescout.geo import (
    bbox_contains,
    bboxes_intersect,
    haversine_km,
    point_in_multipolygon,
    point_in_polygon,
    polygon_from_wkb,
)

DENVER = (39.7392, -104.9903)  # city-center coordinates (lat, lon)
COLORADO_SPRINGS = (38.8339, -104.8214)

# ---------------------------------------------------------------- haversine


def test_denver_to_colorado_springs() -> None:
    assert haversine_km(*DENVER, *COLORADO_SPRINGS) == pytest.approx(101.7, abs=0.5)


def test_distance_is_symmetric_and_zero_to_itself() -> None:
    assert haversine_km(*DENVER, *COLORADO_SPRINGS) == pytest.approx(haversine_km(*COLORADO_SPRINGS, *DENVER))
    assert haversine_km(*DENVER, *DENVER) == 0.0


def test_one_degree_of_latitude() -> None:
    assert haversine_km(38.0, -104.0, 39.0, -104.0) == pytest.approx(111.2, abs=0.1)


def test_haversine_works_on_arrays() -> None:
    lats = np.array([COLORADO_SPRINGS[0], DENVER[0]])
    lons = np.array([COLORADO_SPRINGS[1], DENVER[1]])
    d = haversine_km(DENVER[0], DENVER[1], lats, lons)
    assert d.shape == (2,)
    assert d[0] == pytest.approx(101.7, abs=0.5)
    assert d[1] == 0.0


# ---------------------------------------------------------------- bounding boxes (min_lon, min_lat, max_lon, max_lat)

COLORADO = (-109.05, 37.0, -102.05, 41.0)


def test_bbox_contains_inside_edge_and_outside() -> None:
    assert bbox_contains(COLORADO, lat=DENVER[0], lon=DENVER[1])
    assert bbox_contains(COLORADO, lat=41.0, lon=-105.0)  # on the edge counts
    assert not bbox_contains(COLORADO, lat=41.14, lon=-104.82)  # Cheyenne


def test_bboxes_intersect() -> None:
    assert bboxes_intersect(COLORADO, (-105.0, 40.5, -104.0, 41.5))  # straddles the Wyoming line
    assert not bboxes_intersect(COLORADO, (-101.0, 37.0, -100.0, 38.0))  # Kansas


# ---------------------------------------------------------------- point in polygon (rings of (lon, lat))

SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
HOLE = [(4.0, 4.0), (6.0, 4.0), (6.0, 6.0), (4.0, 6.0)]
# A U shape: concave, open to the north between x=4 and x=6.
U_SHAPE = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (6.0, 10.0), (6.0, 4.0), (4.0, 4.0), (4.0, 10.0), (0.0, 10.0)]


def test_point_in_square() -> None:
    assert point_in_polygon(5.0, 5.0, [SQUARE])
    assert not point_in_polygon(15.0, 5.0, [SQUARE])


def test_point_in_hole_is_outside() -> None:
    assert not point_in_polygon(5.0, 5.0, [SQUARE, HOLE])
    assert point_in_polygon(2.0, 2.0, [SQUARE, HOLE])


def test_concave_polygon() -> None:
    assert point_in_polygon(2.0, 8.0, [U_SHAPE])
    assert not point_in_polygon(5.0, 8.0, [U_SHAPE])  # in the notch
    assert point_in_polygon(5.0, 2.0, [U_SHAPE])


def test_closed_ring_repeating_first_point_is_accepted() -> None:
    assert point_in_polygon(5.0, 5.0, [[*SQUARE, SQUARE[0]]])


def test_point_in_multipolygon() -> None:
    far_square = [(20.0, 20.0), (30.0, 20.0), (30.0, 30.0), (20.0, 30.0)]
    assert point_in_multipolygon(25.0, 25.0, [[SQUARE], [far_square]])
    assert not point_in_multipolygon(15.0, 15.0, [[SQUARE], [far_square]])


def test_state_line_county() -> None:
    # A county outline along the Colorado-Wyoming line (41 N): a cell center just north is outside it.
    larimer_like = [(-106.2, 40.25), (-105.0, 40.25), (-105.0, 41.0), (-106.2, 41.0)]
    assert point_in_polygon(-105.5, 40.95, [larimer_like])
    assert not point_in_polygon(-105.5, 41.05, [larimer_like])


# ---------------------------------------------------------------- nearest point


def test_nearest_km_finds_the_closest_target() -> None:
    from sitescout.geo import nearest_km

    targets_lat = np.array([COLORADO_SPRINGS[0], 40.0, DENVER[0]])
    targets_lon = np.array([COLORADO_SPRINGS[1], -103.0, DENVER[1] + 0.01])
    d = nearest_km(np.array([DENVER[0], 39.99]), np.array([DENVER[1], -103.0]), targets_lat, targets_lon)
    assert d[0] == pytest.approx(haversine_km(*DENVER, DENVER[0], DENVER[1] + 0.01))
    assert d[1] == pytest.approx(haversine_km(39.99, -103.0, 40.0, -103.0))


def test_nearest_km_with_no_targets_is_nan() -> None:
    from sitescout.geo import nearest_km

    d = nearest_km(np.array([39.0]), np.array([-104.0]), np.array([]), np.array([]))
    assert np.isnan(d[0])


def test_polygon_from_wkb_reads_both_byte_orders() -> None:
    import struct

    from extract.cells import polygon_wkb

    ring = [(-104.0, 39.0), (-103.9, 39.0), (-103.9, 39.1), (-104.0, 39.1)]
    assert polygon_from_wkb(polygon_wkb(ring)) == [[*ring, ring[0]]]
    big = struct.pack(">BIII", 0, 3, 1, 5) + b"".join(struct.pack(">dd", x, y) for x, y in [*ring, ring[0]])
    assert polygon_from_wkb(big) == [[*ring, ring[0]]]
    with pytest.raises(ValueError, match="type 1"):
        polygon_from_wkb(struct.pack("<BIdd", 1, 1, 0.0, 0.0))
