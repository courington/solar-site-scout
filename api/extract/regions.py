"""Extraction step 1b: data/regions.json, the named areas `resolve_area` matches (SPEC.md, The Local Store).

Run from api/ after extract.cells:  uv run python -m extract.regions

Each region is {name, kind, rule, cell_ids}: one per county that contains a cell center, plus the presets
below. Presets are county lists so a user can check them against a county map.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pyarrow.parquet as pq

from extract.sources import data_dir, work_dir


@dataclass(frozen=True)
class Preset:
    name: str
    rule: str
    counties: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.counties:
            raise ValueError(f"preset {self.name!r} needs at least one county")


# Source: project choice (Task 5), approved by the owner 2026-12-10. The 16 counties usually called the Eastern Plains,
# plus Weld, Pueblo and Las Animas, whose land is mostly plains east of the Front Range urban corridor.
# Leaves out the metro counties (Adams, Arapahoe, Boulder, Denver, Douglas, El Paso, Larimer).
EASTERN_COLORADO = (
    "Baca", "Bent", "Cheyenne", "Crowley", "Elbert", "Kiowa", "Kit Carson", "Las Animas", "Lincoln", "Logan",
    "Morgan", "Otero", "Phillips", "Prowers", "Pueblo", "Sedgwick", "Washington", "Weld", "Yuma",
)  # fmt: skip

# Source: project choice (Task 5), approved by the owner 2026-12-10. The five counties on the valley floor.
# Mineral is left out: it is almost all mountains and national forest.
SAN_LUIS_VALLEY = ("Alamosa", "Conejos", "Costilla", "Rio Grande", "Saguache")

# Source: project choice (Task 5), approved by the owner 2026-12-10. Counties wholly or mostly in the Colorado River
# basin, west of the Continental Divide.
# Jackson (North Park) drains to the North Platte, so it is left out despite often being grouped with the Slope.
WESTERN_SLOPE = (
    "Archuleta", "Delta", "Dolores", "Eagle", "Garfield", "Grand", "Gunnison", "Hinsdale", "La Plata", "Mesa",
    "Moffat", "Montezuma", "Montrose", "Ouray", "Pitkin", "Rio Blanco", "Routt", "San Juan", "San Miguel", "Summit",
)  # fmt: skip

PRESETS = (
    Preset("eastern Colorado", f"{len(EASTERN_COLORADO)} counties east of the Front Range urban corridor", EASTERN_COLORADO),
    Preset("San Luis Valley", f"the valley's {len(SAN_LUIS_VALLEY)} counties", SAN_LUIS_VALLEY),
    Preset("Western Slope", f"{len(WESTERN_SLOPE)} counties west of the Continental Divide", WESTERN_SLOPE),
)  # fmt: skip


def build_regions(cells: Iterable[Mapping[str, Any]], presets: Sequence[Preset] = PRESETS) -> list[dict[str, Any]]:
    """Counties (alphabetical) then presets (in the order given), each with sorted cell ids."""
    by_county: dict[str, list[str]] = {}
    for c in cells:
        by_county.setdefault(c["county"], []).append(c["cell_id"])
    regions: list[dict[str, Any]] = [
        {"name": name, "kind": "county", "rule": f"cells whose center is in {name} County", "cell_ids": sorted(ids)}
        for name, ids in sorted(by_county.items())
    ]
    for p in presets:
        unknown = [c for c in p.counties if c not in by_county]
        if unknown:
            raise ValueError(f"preset {p.name!r} names counties with no cells: {unknown}")
        ids = sorted(cid for county in p.counties for cid in by_county[county])
        regions.append({"name": p.name, "kind": "preset", "rule": p.rule, "cell_ids": ids})
    return regions


def main() -> None:
    cells = pq.read_table(work_dir() / "cells.parquet", columns=["cell_id", "county"]).to_pylist()
    regions = build_regions(cells)
    path = data_dir() / "regions.json"
    path.write_text(json.dumps(regions, indent=1) + "\n")
    counties = [r for r in regions if r["kind"] == "county"]
    print(f"{path}: {len(regions)} regions ({len(counties)} counties)")
    for r in regions:
        if r["kind"] == "preset":
            print(f"  {r['name']}: {len(r['cell_ids'])} cells, {r['rule']}")


if __name__ == "__main__":
    main()
