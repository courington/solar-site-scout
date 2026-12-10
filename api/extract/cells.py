"""Extraction step 1: Colorado's cells, with centers, footprints and counties (SPEC.md, Extraction and the Local Store).

Run from api/:  uv run python -m extract.cells
Writes data/work/cells.parquet and data/work/cells.source.json.

Rules (accepted at Checkpoint 1):
- Colorado's cells are exactly those with admin:state = 'Colorado' in the VIIRS index.
- cell_id is the VIIRS id without its 'MT10_' prefix (it then equals DEM/S2L2A/SigLIP grid_cell).
- Centers come from Core-DEM metadata; the footprint is the DEM patch's 10.68 km UTM square.
- county is admin:district, except cells labeled with an out-of-state county, which take a Colorado
  county from the 2020 Census outlines: the one containing their center, or failing that the one holding
  most of their footprint.
"""

import json
import struct
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypedDict

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from extract.sources import REVISIONS, census_counties, hf_file, work_dir
from sitescout.geo import Polygon, point_in_multipolygon

# Core-DEM patch: 356 pixels x 30 m (SPEC.md, Probe Results).
PATCH_SIDE_M = 356 * 30.0


class CellRow(TypedDict):
    cell_id: str
    lat: float
    lon: float
    utm_crs: str
    district: str
    viirs_year: int


def load_colorado_cells(viirs_index: Path, dem_metadata: Path) -> list[CellRow]:
    """One row per Colorado cell, sorted by cell_id. A cell with two VIIRS years keeps the later one."""
    con = duckdb.connect()
    rows = con.sql(f"""
        with v as (
            select replace(id, 'MT10_', '') as cell_id,
                   arg_max("admin:district", year) as district,
                   max(year) as viirs_year
            from read_parquet('{viirs_index}')
            where "admin:state" = 'Colorado'
            group by 1
        )
        select v.cell_id, d.centre_lat, d.centre_lon, d.crs, v.district, v.viirs_year
        from v left join read_parquet('{dem_metadata}') d on d.grid_cell = v.cell_id
        order by v.cell_id
    """).fetchall()
    missing = [r[0] for r in rows if r[1] is None]
    if missing:
        raise ValueError(f"Colorado cells missing from DEM metadata: {missing[:10]}")
    return [
        CellRow(cell_id=r[0], lat=float(r[1]), lon=float(r[2]), utm_crs=r[3], district=r[4], viirs_year=int(r[5]))
        for r in rows
    ]


def county_polygons(geojson: dict[str, Any]) -> dict[str, list[Polygon]]:
    """County name (Census BASENAME) to its polygons, from a GeoJSON FeatureCollection."""
    out: dict[str, list[Polygon]] = {}
    for f in geojson["features"]:
        g = f["geometry"]
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        out.setdefault(f["properties"]["BASENAME"], []).extend(
            [[[(float(x), float(y)) for x, y in ring] for ring in poly] for poly in polys]
        )
    return out


def census_county(lat: float, lon: float, polygons: dict[str, list[Polygon]]) -> str | None:
    for name, polys in polygons.items():
        if point_in_multipolygon(lon, lat, polys):
            return name
    return None


def majority_county(ring: Sequence[tuple[float, float]], polygons: dict[str, list[Polygon]], n: int = 21) -> str | None:
    """The county holding the most of an n x n grid of points spread over a four-cornered footprint."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = ring[:4]  # SW, SE, NE, NW
    hits: dict[str, int] = {}
    for i in range(n):
        v = (i + 0.5) / n
        for j in range(n):
            u = (j + 0.5) / n
            # Bilinear interpolation between the corners.
            lon = (1 - v) * ((1 - u) * x0 + u * x1) + v * ((1 - u) * x3 + u * x2)
            lat = (1 - v) * ((1 - u) * y0 + u * y1) + v * ((1 - u) * y3 + u * y2)
            name = census_county(lat, lon, polygons)
            if name is not None:
                hits[name] = hits.get(name, 0) + 1
    return max(sorted(hits), key=hits.__getitem__) if hits else None


def assign_counties(
    cells: Sequence[CellRow],
    polygons: dict[str, list[Polygon]],
    footprint: Callable[[float, float, str], Sequence[tuple[float, float]]] | None = None,
) -> list[tuple[str, str]]:
    """(county, source) per cell.

    source is 'admin:district' when the index names a Colorado county; otherwise 'census' when the
    center lies in a Colorado county, or 'census-footprint' for the county holding most of the footprint
    (the six cells labeled with Wyoming counties have centers just north of the 41 N state line).
    """
    footprint = footprint or footprint_ring
    out = []
    for c in cells:
        if c["district"] in polygons:
            out.append((c["district"], "admin:district"))
            continue
        name = census_county(c["lat"], c["lon"], polygons)
        if name is not None:
            out.append((name, "census"))
            continue
        name = majority_county(footprint(c["lat"], c["lon"], c["utm_crs"]), polygons)
        if name is None:
            raise ValueError(f"cell {c['cell_id']} is labeled {c['district']!r} and touches no Colorado county")
        out.append((name, "census-footprint"))
    return out


def footprint_ring(lat: float, lon: float, utm_crs: str, side_m: float = PATCH_SIDE_M) -> list[tuple[float, float]]:
    """The DEM patch's square in its UTM zone, as a closed (lon, lat) ring, counter-clockwise from the south-west."""
    from rasterio.warp import transform  # extract group only

    (x,), (y,) = transform("EPSG:4326", utm_crs, [lon], [lat])
    h = side_m / 2
    xs = [x - h, x + h, x + h, x - h, x - h]
    ys = [y - h, y - h, y + h, y + h, y - h]
    lons, lats = transform(utm_crs, "EPSG:4326", xs, ys)
    return list(zip(lons, lats, strict=True))


def polygon_wkb(ring: Sequence[tuple[float, float]]) -> bytes:
    """Little-endian WKB for a one-ring polygon, closing the ring if needed."""
    pts = list(ring)
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    return struct.pack("<BIII", 1, 3, 1, len(pts)) + b"".join(struct.pack("<dd", x, y) for x, y in pts)


def write_cells(cells: Sequence[CellRow], counties: Sequence[tuple[str, str]], path: Path) -> None:
    table = pa.table(
        {
            "cell_id": [c["cell_id"] for c in cells],
            "lat": pa.array([c["lat"] for c in cells], pa.float64()),
            "lon": pa.array([c["lon"] for c in cells], pa.float64()),
            "utm_crs": [c["utm_crs"] for c in cells],
            "footprint": pa.array(
                [polygon_wkb(footprint_ring(c["lat"], c["lon"], c["utm_crs"])) for c in cells], pa.binary()
            ),
            "county": [county for county, _ in counties],
            "county_source": [source for _, source in counties],
            "viirs_year": pa.array([c["viirs_year"] for c in cells], pa.int16()),
        }
    )
    pq.write_table(table, path, compression="zstd")


def main() -> None:
    out = work_dir()
    cells = load_colorado_cells(
        hf_file("Major-TOM/Core-VIIRS-Nighttime-Light", "INDEX.parquet"),
        hf_file("Major-TOM/Core-DEM", "metadata.parquet"),
    )
    geojson, census_record = census_counties(out / "census_counties_co_2020.geojson")
    polygons = county_polygons(geojson)
    counties = assign_counties(cells, polygons)
    write_cells(cells, counties, out / "cells.parquet")

    # A check, not a rule: how often the index's county agrees with the Census outline at the cell center.
    disagree = [
        (c["cell_id"], c["district"], census_county(c["lat"], c["lon"], polygons))
        for c in cells
        if census_county(c["lat"], c["lon"], polygons) != c["district"]
    ]
    record = {
        "revisions": {k: REVISIONS[k] for k in ("Major-TOM/Core-VIIRS-Nighttime-Light", "Major-TOM/Core-DEM")},
        "census": census_record,
        "cells": len(cells),
        "counties": len({c for c, _ in counties}),
        "county_from_census": [
            c["cell_id"] for c, (_, s) in zip(cells, counties, strict=True) if s != "admin:district"
        ],
        "index_county_disagrees_with_census_at_center": len(disagree),
        "disagreement_examples": disagree[:10],
    }
    (out / "cells.source.json").write_text(json.dumps(record, indent=2))
    print(json.dumps({k: v for k, v in record.items() if k != "revisions"}, indent=2))


if __name__ == "__main__":
    main()
