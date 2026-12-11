"""Distances, bounding boxes and point-in-polygon on WGS84 coordinates. Pure: no I/O.

Conventions: points are given as separate lat/lon arguments; bounding boxes are
(min_lon, min_lat, max_lon, max_lat); polygon rings are sequences of (lon, lat), as in GeoJSON.
"""

import struct
from collections.abc import Sequence
from typing import overload

import numpy as np

# Mean Earth radius (IUGG), km. Haversine on a sphere is within about 0.5% of the ellipsoid.
EARTH_RADIUS_KM = 6371.0088

BBoxTuple = tuple[float, float, float, float]
Ring = Sequence[tuple[float, float]]
Polygon = Sequence[Ring]  # exterior ring first, then holes


def polygon_from_wkb(wkb: bytes) -> list[list[tuple[float, float]]]:
    """The rings of a WKB polygon (type 3, either byte order), each a list of (lon, lat)."""
    b = bytes(wkb)
    order = "<" if b[0] == 1 else ">"
    kind, n_rings = struct.unpack_from(order + "II", b, 1)
    if kind != 3:
        raise ValueError(f"expected a WKB polygon (type 3), got type {kind}")
    rings, offset = [], 9
    for _ in range(n_rings):
        (n,) = struct.unpack_from(order + "I", b, offset)
        offset += 4
        flat = struct.unpack_from(order + "d" * (2 * n), b, offset)
        offset += 16 * n
        rings.append([(flat[i], flat[i + 1]) for i in range(0, 2 * n, 2)])
    return rings


@overload
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float: ...
@overload
def haversine_km(lat1: float, lon1: float, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray: ...
def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km. Accepts floats or numpy arrays (broadcast)."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dlat = p2 - p1
    dlon = np.radians(lon2) - np.radians(lon1)
    h = np.sin(dlat / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlon / 2) ** 2
    d = 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))
    return float(d) if np.ndim(d) == 0 else d


def bbox_contains(bbox: BBoxTuple, lat: float, lon: float) -> bool:
    """True if the point is inside the box or on its edge."""
    min_lon, min_lat, max_lon, max_lat = bbox
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def bboxes_intersect(a: BBoxTuple, b: BBoxTuple) -> bool:
    """True if two boxes overlap or touch."""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _in_ring(lon: float, lat: float, ring: Ring) -> bool:
    """Even-odd ray casting. A repeated closing point is harmless (a zero-length edge)."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def point_in_polygon(lon: float, lat: float, polygon: Polygon) -> bool:
    """True if the point is inside the exterior ring and outside every hole.

    Points exactly on an edge may fall either way; cell centers are never exactly on a county line
    in practice, and a tie is resolved consistently for a given polygon.
    """
    if not polygon or not _in_ring(lon, lat, polygon[0]):
        return False
    return not any(_in_ring(lon, lat, hole) for hole in polygon[1:])


def point_in_multipolygon(lon: float, lat: float, polygons: Sequence[Polygon]) -> bool:
    """True if the point is inside any of the polygons."""
    return any(point_in_polygon(lon, lat, p) for p in polygons)


def nearest_km(lats: np.ndarray, lons: np.ndarray, target_lats: np.ndarray, target_lons: np.ndarray) -> np.ndarray:
    """For each point, the haversine distance in km to the nearest target; NaN when there are no targets."""
    out = np.full(len(lats), np.nan)
    if len(target_lats) == 0:
        return out
    for i, (lat, lon) in enumerate(zip(lats, lons, strict=True)):
        out[i] = haversine_km(float(lat), float(lon), target_lats, target_lons).min()
    return out
