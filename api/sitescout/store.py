"""The local store and the per-run cell-set registry. All of the backend's data I/O lives here.

Store: read-only DuckDB views over the store's Parquet files, plus regions.json. One per process.
CellSets: the cell sets one agent run has made, by id. One per run (SPEC.md, Agent and Tools: cell sets
by reference), so the model passes short ids around and never cell lists.

Errors meant for the model are AreaError or UnknownCellSet; their messages say what to do instead.
"""

import difflib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import logfire
import numpy as np

from sitescout.geo import haversine_km
from sitescout.thresholds import (
    CO_MAX_LAT,
    CO_MAX_LON,
    CO_MIN_LAT,
    CO_MIN_LON,
    FRAGMENT_REACH_KM,
    STATE_LINE_TOLERANCE_DEG,
)

# The cells.parquet columns that make up a cell's evidence (models.CellEvidence) and its rank terms
EVIDENCE_FIELDS = (
    "cell_id",
    "lat",
    "lon",
    "county",
    "slope_mean_deg",
    "slope_p90_deg",
    "flat_fraction",
    "south_fraction",
    "elevation_mean_m",
    "dev_distance_km",
    "radiance_mean",
    "lit_fraction",
    "viirs_year",
    "ndvi_median",
    "dense_veg_fraction",
    "clear_fraction",
    "imagery_date",
    "imagery_season",
    "snow_risk",
)


class StoreError(ValueError):
    """A request the store can't answer. The message is written for the model to read and act on."""


class AreaError(StoreError):
    pass


class UnknownCellSet(StoreError):
    pass


@dataclass(frozen=True)
class CellSet:
    cell_set_id: str
    cell_ids: tuple[str, ...]  # sorted
    parent_id: str | None
    applied: str
    # Set by find_similar and kept by later filters, so rank_cells can use a similarity term:
    # cell_id -> (cosine of the cell's best fragment, that fragment's id)
    similarity: dict[str, tuple[float, str]] | None = None
    similarity_reference: str | None = None


@dataclass(frozen=True)
class Embeddings:
    """The fragment matrix and what each row is. Rows are L2-normalized and sorted by fragment_id."""

    matrix: np.ndarray  # float32, fragments x dimensions
    fragment_ids: np.ndarray
    cell_ids: np.ndarray
    imagery_dates: np.ndarray
    lats: np.ndarray
    lons: np.ndarray
    row_of: dict[str, int]


@dataclass
class CellSets:
    """The cell sets made during one agent run. Ids are short and sequential: s1, s2, ..."""

    _sets: dict[str, CellSet] = field(default_factory=dict)

    def add(
        self,
        cell_ids: Sequence[str],
        parent_id: str | None,
        applied: str,
        similarity: dict[str, tuple[float, str]] | None = None,
        similarity_reference: str | None = None,
    ) -> CellSet:
        """A new set. Without similarity of its own, it keeps its parent's scores for the cells it holds."""
        parent = self._sets.get(parent_id) if parent_id else None
        if similarity is None and parent is not None and parent.similarity is not None:
            similarity = {c: parent.similarity[c] for c in cell_ids if c in parent.similarity}
            similarity_reference = parent.similarity_reference
        cell_set = CellSet(
            f"s{len(self._sets) + 1}", tuple(sorted(cell_ids)), parent_id, applied, similarity, similarity_reference
        )
        self._sets[cell_set.cell_set_id] = cell_set
        return cell_set

    def get(self, cell_set_id: str) -> CellSet:
        try:
            return self._sets[cell_set_id]
        except KeyError:
            known = ", ".join(self._sets) or "none yet"
            raise UnknownCellSet(
                f"No cell set {cell_set_id!r} in this run (sets so far: {known}). "
                "Use a cell_set_id returned by an earlier tool call, or call resolve_area to start a new set."
            ) from None


def _norm(name: str) -> str:
    """Case- and space-insensitive form of a region name; a trailing 'County' is ignored."""
    words = name.casefold().split()
    if len(words) > 1 and words[-1] == "county":
        words = words[:-1]
    return " ".join(words)


# The files a running Store and the API open: what make upload-data puts in the Modal Volume. Extraction's
# work/ and lit_blocks.parquet stay local; examples.json, written by make examples, is optional.
STORE_FILES = ("manifest.json", "cells.parquet", "embeddings.parquet", "regions.json", "reference_sites.json")


class Store:
    """Read-only access to a store directory (data/ in production, tests/fixtures/store/ in tests)."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._con = duckdb.connect()
        self._con.execute(f"create view cells as select * from read_parquet('{self.data_dir / 'cells.parquet'}')")
        self.regions: list[dict[str, Any]] = json.loads((self.data_dir / "regions.json").read_text())
        self._by_name = {_norm(r["name"]): r for r in self.regions}
        self._embeddings: Embeddings | None = None

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        # A cursor per query: DuckDB connections aren't safe to share across concurrent requests.
        # A span per query (SPEC.md, Observability); the SQL is ours, the parameters stay out of the span.
        with logfire.span("duckdb query", sql=" ".join(sql.split())[:500]) as span:
            rows = self._con.cursor().execute(sql, list(params)).fetchall()
            span.set_attribute("rows", len(rows))
        return rows

    # ------------------------------------------------------------ areas

    def preset_names(self) -> list[str]:
        return [r["name"] for r in self.regions if r["kind"] == "preset"]

    def region(self, name: str, county_only: bool = False) -> dict[str, Any]:
        """A regions.json entry by name. county_only restricts the match to counties."""
        found = self._by_name.get(_norm(name))
        if found is not None and (found["kind"] == "county" or not county_only):
            return found
        if found is not None:
            raise AreaError(f"{found['name']!r} is a preset region, not a county: use kind='region'.")
        close = difflib.get_close_matches(_norm(name), list(self._by_name), n=3, cutoff=0.6)
        suggestion = f" Closest names: {', '.join(self._by_name[c]['name'] for c in close)}." if close else ""
        raise AreaError(
            f"No region or county named {name!r}.{suggestion} Preset regions: {', '.join(self.preset_names())}. "
            "Counties use their Colorado county name, such as 'Weld'. For anywhere else in Colorado, use kind='bbox'."
        )

    def all_cell_ids(self) -> list[str]:
        return [r[0] for r in self._query("select cell_id from cells order by cell_id")]

    def bbox_cell_ids(self, min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> list[str]:
        """Cells whose center is inside the box or on its edge.

        An edge on one of Colorado's bounds reaches STATE_LINE_TOLERANCE_DEG past it, so a box up to the
        state line keeps the border cells whose centers sit just outside it.
        """
        tol = STATE_LINE_TOLERANCE_DEG
        min_lon = min_lon - tol if min_lon <= CO_MIN_LON else min_lon
        max_lon = max_lon + tol if max_lon >= CO_MAX_LON else max_lon
        min_lat = min_lat - tol if min_lat <= CO_MIN_LAT else min_lat
        max_lat = max_lat + tol if max_lat >= CO_MAX_LAT else max_lat
        return [
            r[0]
            for r in self._query(
                "select cell_id from cells where lon between ? and ? and lat between ? and ? order by cell_id",
                (min_lon, max_lon, min_lat, max_lat),
            )
        ]

    def center_extent(self, cell_ids: Sequence[str]) -> dict[str, float]:
        """min/max lat and lon of the cells' centers; empty for no cells."""
        if not cell_ids:
            return {}
        (row,) = self._query(
            "select min(lat), max(lat), min(lon), max(lon) from cells where cell_id in (select unnest(?))",
            (list(cell_ids),),
        )
        return dict(zip(("min_lat", "max_lat", "min_lon", "max_lon"), map(float, row), strict=True))

    # ------------------------------------------------------------ filters

    def filter_terrain(
        self,
        cell_ids: Sequence[str],
        max_slope_p90_deg: float,
        min_flat_fraction: float,
        min_south_fraction: float | None = None,
    ) -> tuple[list[str], int]:
        """(kept cell ids, cells dropped for having no terrain statistics)."""
        rows = self._query(
            """
            select cell_id,
                   slope_p90_deg is null as no_data,
                   coalesce(
                       slope_p90_deg <= $2 and flat_fraction >= $3 and ($4 is null or south_fraction >= $4), false
                   ) as keep
            from cells where cell_id in (select unnest($1))
            order by cell_id
            """,
            (list(cell_ids), max_slope_p90_deg, min_flat_fraction, min_south_fraction),
        )
        return [r[0] for r in rows if r[2]], sum(1 for r in rows if r[1])

    def filter_vegetation(
        self, cell_ids: Sequence[str], max_dense_veg_fraction: float
    ) -> tuple[list[str], int, int, int]:
        """(kept cell ids, cells dropped for null vegetation, kept with winter imagery, kept with snow risk)."""
        rows = self._query(
            """
            select cell_id,
                   dense_veg_fraction is null as no_data,
                   coalesce(dense_veg_fraction <= $2, false) as keep,
                   imagery_season = 'winter' as winter,
                   coalesce(snow_risk, false) as snow
            from cells where cell_id in (select unnest($1))
            order by cell_id
            """,
            (list(cell_ids), max_dense_veg_fraction),
        )
        kept = [r for r in rows if r[2]]
        winter = sum(1 for r in kept if r[3])
        return [r[0] for r in kept], sum(1 for r in rows if r[1]), winter, sum(1 for r in kept if r[4])

    def filter_development(
        self, cell_ids: Sequence[str], max_distance_km: float, min_distance_km: float = 0.0
    ) -> tuple[list[str], int]:
        """(kept cell ids, cells dropped for having no development data)."""
        rows = self._query(
            """
            select cell_id,
                   dev_distance_km is null as no_data,
                   coalesce(dev_distance_km <= $2 and dev_distance_km >= $3, false) as keep
            from cells where cell_id in (select unnest($1))
            order by cell_id
            """,
            (list(cell_ids), max_distance_km, min_distance_km),
        )
        return [r[0] for r in rows if r[2]], sum(1 for r in rows if r[1])

    # ------------------------------------------------------------ single cells

    def cell_rows(self, cell_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Each known cell's evidence fields by cell_id; unknown ids are left out."""
        if not cell_ids:
            return {}
        rows = self._query(
            f"select {', '.join(EVIDENCE_FIELDS)} from cells where cell_id in (select unnest(?)) order by cell_id",
            (list(cell_ids),),
        )
        return {r[0]: dict(zip(EVIDENCE_FIELDS, r, strict=True)) for r in rows}

    def footprints(self, cell_ids: Sequence[str] | None = None) -> dict[str, bytes]:
        """Each cell's footprint as WKB, by cell_id: the given cells (unknown ids left out) or every cell."""
        if cell_ids is None:
            rows = self._query("select cell_id, footprint from cells order by cell_id")
        else:
            rows = self._query(
                "select cell_id, footprint from cells where cell_id in (select unnest(?)) order by cell_id",
                (list(cell_ids),),
            )
        return {r[0]: bytes(r[1]) for r in rows}

    def cells_within(
        self, cell_ids: Sequence[str], max_values: dict[str, float], min_values: dict[str, float]
    ) -> list[str]:
        """The cells, in cell_id order, whose values are within every limit; a missing value fails a limit."""
        unknown = sorted((set(max_values) | set(min_values)) - set(EVIDENCE_FIELDS))
        if unknown:
            raise StoreError(f"Unknown field {', '.join(unknown)}.")
        where = [f" and {f} <= ?" for f in max_values] + [f" and {f} >= ?" for f in min_values]
        sql = "select cell_id from cells where cell_id in (select unnest(?))" + "".join(where) + " order by cell_id"
        return [r[0] for r in self._query(sql, (list(cell_ids), *max_values.values(), *min_values.values()))]

    def fragment_imagery_date(self, fragment_id: str) -> str:
        emb = self.embeddings()
        return str(emb.imagery_dates[emb.row_of[fragment_id]])

    def cell_center(self, cell_id: str) -> tuple[float, float]:
        """(lat, lon) of a cell's center."""
        rows = self._query("select lat, lon from cells where cell_id = ?", (cell_id,))
        if not rows:
            raise StoreError(
                f"No Colorado cell {cell_id!r}. Use a cell_id returned by rank_cells, describe_cells or find_similar."
            )
        return float(rows[0][0]), float(rows[0][1])

    # ------------------------------------------------------------ embeddings

    def embeddings(self) -> Embeddings:
        """The fragment matrix, read once per process (about 111 MB for Colorado)."""
        if self._embeddings is None:
            import pyarrow.compute as pc
            import pyarrow.parquet as pq

            path = self.data_dir / "embeddings.parquet"
            if not path.exists():
                raise StoreError("Similarity search isn't available: this store has no embeddings.")
            t = pq.read_table(path, columns=["fragment_id", "cell_id", "imagery_date", "lat", "lon", "embedding"])
            n = t.num_rows
            matrix = pc.list_flatten(t["embedding"]).to_numpy().astype(np.float32).reshape(n, -1)
            fragment_ids = np.array(t.column("fragment_id").to_pylist())
            self._embeddings = Embeddings(
                matrix=matrix,
                fragment_ids=fragment_ids,
                cell_ids=np.array(t.column("cell_id").to_pylist()),
                imagery_dates=np.array(t.column("imagery_date").to_pylist()),
                lats=t.column("lat").to_numpy(),
                lons=t.column("lon").to_numpy(),
                row_of={f: i for i, f in enumerate(fragment_ids.tolist())},
            )
        return self._embeddings

    def reference_site(self, name: str) -> dict[str, Any]:
        """A reference solar plant from reference_sites.json, by name (case-insensitive)."""
        path = self.data_dir / "reference_sites.json"
        sites = json.loads(path.read_text()) if path.exists() else []
        for site in sites:
            if site["name"].casefold() == name.strip().casefold():
                return site
        known = "; ".join(s["name"] for s in sites) or "none in this store"
        raise StoreError(
            f"No reference site named {name!r}. Known sites: {known}. Or use reference_cell or reference_point."
        )

    def site_reference_row(self, name: str) -> tuple[int, str]:
        """(row of a reference site's fragment, the site's name as stored)."""
        site = self.reference_site(name)
        row = self.embeddings().row_of.get(site["fragment_id"])
        if row is None:
            raise StoreError(f"Reference site {site['name']}'s fragment has no embedding; use another reference.")
        return row, site["name"]

    def cell_reference_row(self, cell_id: str) -> int:
        """The row of a cell's most central fragment (ties go to the first fragment_id)."""
        lat, lon = self.cell_center(cell_id)
        emb = self.embeddings()
        rows = np.flatnonzero(emb.cell_ids == cell_id)
        if rows.size == 0:
            raise StoreError(f"Cell {cell_id} has no imagery embeddings; choose another reference cell.")
        km = haversine_km(lat, lon, emb.lats[rows], emb.lons[rows])
        return int(rows[np.argmin(np.round(km, 6))])

    def point_reference_row(self, lat: float, lon: float) -> int:
        """The row of the fragment whose center is nearest a point, if the point is inside its window."""
        emb = self.embeddings()
        km = haversine_km(lat, lon, emb.lats, emb.lons)
        row = int(np.argmin(km))
        if km[row] > FRAGMENT_REACH_KM:
            raise StoreError(
                f"No imagery fragment covers {lat:.4f}, {lon:.4f} (the nearest center is {km[row]:.1f} km away, "
                f"in cell {emb.cell_ids[row]}). Give a point inside Colorado's cells, or use reference_cell."
            )
        return row

    def field_stats(self, cell_ids: Sequence[str], fields: Sequence[str]) -> dict[str, float]:
        """min, median and max of each field over the cells, as '<field>_min' etc.; empty for no cells."""
        if not cell_ids:
            return {}
        cols = ", ".join(f"min({f}), median({f}), max({f})" for f in fields)
        (row,) = self._query(f"select {cols} from cells where cell_id in (select unnest(?))", (list(cell_ids),))
        names = [f"{f}_{s}" for f in fields for s in ("min", "median", "max")]
        return {n: round(float(v), 4) for n, v in zip(names, row, strict=True) if v is not None}
