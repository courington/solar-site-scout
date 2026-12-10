"""Synthetic DEMs with known slope and aspect, for testing terrain.py.

Rasters are north-up: row 0 is the northern edge and columns run west to east,
like the UTM-projected Core-DEM patches.
"""

import math

import numpy as np


def plane(
    slope_deg: float, aspect_deg: float, size: int = 64, pixel_m: float = 30.0, base_m: float = 1500.0
) -> np.ndarray:
    """A plane that falls at `slope_deg` toward compass `aspect_deg` (0 = north, 90 = east)."""
    rows, cols = np.mgrid[0:size, 0:size].astype("float64")
    east_m = cols * pixel_m
    north_m = -rows * pixel_m
    a = math.radians(aspect_deg)
    # Height drops along the downslope direction (sin a, cos a) in (east, north).
    return base_m - math.tan(math.radians(slope_deg)) * (east_m * math.sin(a) + north_m * math.cos(a))


def cone(slope_deg: float, size: int = 201, pixel_m: float = 30.0, top_m: float = 3000.0) -> np.ndarray:
    """A cone whose sides fall at `slope_deg` in every direction from the center."""
    rows, cols = np.mgrid[0:size, 0:size].astype("float64")
    c = (size - 1) / 2
    dist_m = np.hypot(rows - c, cols - c) * pixel_m
    return top_m - math.tan(math.radians(slope_deg)) * dist_m


def angle_diff_deg(a: float, b: float) -> float:
    """Smallest difference between two compass angles."""
    return abs((a - b + 180.0) % 360.0 - 180.0)
