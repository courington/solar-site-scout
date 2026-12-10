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

from sitescout.thresholds import CO_MAX_LAT, CO_MAX_LON, CO_MIN_LAT, CO_MIN_LON, STATE_LINE_TOLERANCE_DEG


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


@dataclass
class CellSets:
    """The cell sets made during one agent run. Ids are short and sequential: s1, s2, ..."""

    _sets: dict[str, CellSet] = field(default_factory=dict)

    def add(self, cell_ids: Sequence[str], parent_id: str | None, applied: str) -> CellSet:
        cell_set = CellSet(f"s{len(self._sets) + 1}", tuple(sorted(cell_ids)), parent_id, applied)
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


class Store:
    """Read-only access to a store directory (data/ in production, tests/fixtures/store/ in tests)."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._con = duckdb.connect()
        self._con.execute(f"create view cells as select * from read_parquet('{self.data_dir / 'cells.parquet'}')")
        self.regions: list[dict[str, Any]] = json.loads((self.data_dir / "regions.json").read_text())
        self._by_name = {_norm(r["name"]): r for r in self.regions}

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        # A cursor per query: DuckDB connections aren't safe to share across concurrent requests.
        return self._con.cursor().execute(sql, list(params)).fetchall()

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

    def cell_center(self, cell_id: str) -> tuple[float, float]:
        """(lat, lon) of a cell's center."""
        rows = self._query("select lat, lon from cells where cell_id = ?", (cell_id,))
        if not rows:
            raise StoreError(
                f"No Colorado cell {cell_id!r}. Use a cell_id returned by rank_cells, describe_cells or find_similar."
            )
        return float(rows[0][0]), float(rows[0][1])

    def field_stats(self, cell_ids: Sequence[str], fields: Sequence[str]) -> dict[str, float]:
        """min, median and max of each field over the cells, as '<field>_min' etc.; empty for no cells."""
        if not cell_ids:
            return {}
        cols = ", ".join(f"min({f}), median({f}), max({f})" for f in fields)
        (row,) = self._query(f"select {cols} from cells where cell_id in (select unnest(?))", (list(cell_ids),))
        names = [f"{f}_{s}" for f in fields for s in ("min", "median", "max")]
        return {n: round(float(v), 4) for n, v in zip(names, row, strict=True) if v is not None}
