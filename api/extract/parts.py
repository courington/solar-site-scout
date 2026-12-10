"""Resumable extraction: one Parquet part per unit of work, written atomically (plan, Architecture Decision 4).

A rerun skips units whose part exists; an interrupted unit left only a .tmp file, so it is redone.
"""

from collections.abc import Sequence
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def part_path(parts_dir: Path, key: str) -> Path:
    """'images/part_02539.parquet' -> <parts_dir>/part_02539.parquet; any key's last path part names it."""
    return parts_dir / (Path(key).stem + ".parquet")


def pending(keys: Sequence[str], parts_dir: Path) -> list[str]:
    return [k for k in keys if not part_path(parts_dir, k).exists()]


def write_part(table: pa.Table, parts_dir: Path, key: str) -> None:
    final = part_path(parts_dir, key)
    tmp = final.with_suffix(".tmp")
    pq.write_table(table, tmp)
    tmp.rename(final)


def combine_parts(
    parts_dir: Path, schema: pa.Schema, cell_ids: Sequence[str], sort_by: Sequence[str] = ("cell_id",)
) -> pa.Table:
    """All parts as one table, sorted; fails if any expected cell has no row."""
    table = pa.concat_tables([pq.read_table(p, schema=schema) for p in sorted(parts_dir.glob("*.parquet"))])
    table = table.sort_by([(c, "ascending") for c in sort_by])
    missing = sorted(set(cell_ids) - set(table.column("cell_id").to_pylist()))
    if missing:
        raise ValueError(f"{len(missing)} cells have no row in {parts_dir.name}: {missing[:10]}")
    return table
