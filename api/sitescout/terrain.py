"""Slope, aspect and per-cell terrain statistics from a DEM patch (SPEC.md, Definitions).

Pure: no I/O and no dataset knowledge. Inputs are north-up rasters in a projected grid
(Core-DEM patches are 30 m UTM), so pixel size is uniform and no geodesic correction applies.
"""

from typing import TypedDict

import numpy as np

from sitescout.thresholds import (
    DEM_NODATA,
    FLAT_MAX_DEG,
    SOUTH_ASPECT_MAX_DEG,
    SOUTH_ASPECT_MIN_DEG,
    SOUTH_MIN_SLOPE_DEG,
)


class TerrainStats(TypedDict):
    slope_mean_deg: float
    slope_p90_deg: float
    flat_fraction: float
    south_fraction: float
    elevation_mean_m: float
    valid_fraction: float


def horn_slope_aspect(
    dem_m: np.ndarray, pixel_m: float = 30.0, nodata: float = DEM_NODATA
) -> tuple[np.ndarray, np.ndarray]:
    """Horn's 3x3 slope and aspect, in degrees, for a north-up DEM.

    Aspect is the compass direction the slope faces (downslope): 0 north, 90 east.
    Edge pixels, nodata pixels, pixels with a nodata neighbor, and aspect on perfectly flat
    ground are NaN.
    """
    z = dem_m.astype("float64")
    valid = z != nodata
    z = np.where(valid, z, np.nan)
    rows, cols = z.shape
    slope = np.full((rows, cols), np.nan)
    aspect = np.full((rows, cols), np.nan)
    if rows < 3 or cols < 3:
        return slope, aspect

    # Window positions: a b c / d e f / g h i, row 0 to the north.
    a, b, c = z[:-2, :-2], z[:-2, 1:-1], z[:-2, 2:]
    d, f = z[1:-1, :-2], z[1:-1, 2:]
    g, h, i = z[2:, :-2], z[2:, 1:-1], z[2:, 2:]
    dz_east = ((c + 2 * f + i) - (a + 2 * d + g)) / (8 * pixel_m)
    dz_north = ((a + 2 * b + c) - (g + 2 * h + i)) / (8 * pixel_m)  # NaN wherever any neighbor is nodata

    inner_slope = np.degrees(np.arctan(np.hypot(dz_east, dz_north)))
    # Downslope is the negative gradient; compass angle = atan2(east, north).
    inner_aspect = np.degrees(np.arctan2(-dz_east, -dz_north)) % 360.0
    inner_aspect[(dz_east == 0) & (dz_north == 0)] = np.nan
    # Horn's kernel skips the center pixel, so void it explicitly when it is nodata itself.
    center_missing = ~valid[1:-1, 1:-1]
    inner_slope[center_missing] = np.nan
    inner_aspect[center_missing] = np.nan

    slope[1:-1, 1:-1] = inner_slope
    aspect[1:-1, 1:-1] = inner_aspect
    return slope, aspect


def slope_stats(
    dem_m: np.ndarray,
    pixel_m: float = 30.0,
    flat_max_deg: float = FLAT_MAX_DEG,
    nodata: float = DEM_NODATA,
) -> TerrainStats:
    """Per-cell terrain statistics over pixels with a valid slope.

    valid_fraction is the share of interior (non-edge) pixels with a valid slope, so a
    complete patch scores 1.0. elevation_mean_m averages every non-nodata pixel.
    With no valid pixels, every statistic but valid_fraction is NaN.
    """
    slope, aspect = horn_slope_aspect(dem_m, pixel_m=pixel_m, nodata=nodata)
    interior = slope[1:-1, 1:-1]
    interior_aspect = aspect[1:-1, 1:-1]
    ok = ~np.isnan(interior)
    n_interior = interior.size
    n_valid = int(ok.sum())

    elevations = dem_m[dem_m != nodata]
    elevation_mean = float(elevations.mean()) if elevations.size else float("nan")
    if n_valid == 0:
        nan = float("nan")
        return TerrainStats(
            slope_mean_deg=nan,
            slope_p90_deg=nan,
            flat_fraction=nan,
            south_fraction=nan,
            elevation_mean_m=elevation_mean,
            valid_fraction=0.0,
        )

    s = interior[ok]
    asp = interior_aspect[ok]
    south = (s >= SOUTH_MIN_SLOPE_DEG) & (asp >= SOUTH_ASPECT_MIN_DEG) & (asp <= SOUTH_ASPECT_MAX_DEG)
    return TerrainStats(
        slope_mean_deg=float(s.mean()),
        slope_p90_deg=float(np.percentile(s, 90)),
        flat_fraction=float((s <= flat_max_deg).mean()),
        south_fraction=float(south.mean()),
        elevation_mean_m=elevation_mean,
        valid_fraction=n_valid / n_interior if n_interior else 0.0,
    )
