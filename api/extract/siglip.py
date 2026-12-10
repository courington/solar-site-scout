"""Extraction step 5: Colorado's SigLIP fragment embeddings, L2-normalized (SPEC.md, Extraction and the Local Store).

Run from api/ after extract.cells:  uv run python -m extract.siglip
Writes data/work/siglip_parts/<file>.parquet per Core-S2RGB-SigLIP file, then data/work/embeddings.parquet
and embeddings.source.json. A rerun skips finished files (plan, Architecture Decision 4).

SigLIP files follow S2L2A shard numbers, so Colorado's cells sit in the files covering its S2 shards. Each file is
one row group with no page index, so its embedding column is read whole (about 0.9 GB) and filtered in Arrow.
Some cells' 9 windows appear four times; one row per window is kept (the smallest unique_id). When a window's
copies hold different vectors under one date (440U_877L: two images, one label), there's no telling which matches
the cell's imagery, so the window is dropped. Fragments whose vector is found in SHARED_VECTOR_MIN_CELLS or more
cells are dropped too (see thresholds.py). Cells left with no fragment are listed in missing_cells.
"""

import json
from collections import Counter
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from extract.parts import combine_parts, part_path, pending, write_part
from extract.s2 import S2, imagery_date, imagery_season
from extract.sources import REVISIONS, hf_file, with_retries, work_dir
from sitescout.similarity import normalize
from sitescout.thresholds import SHARED_VECTOR_MIN_CELLS

SIGLIP = "Major-TOM/Core-S2RGB-SigLIP"
LIGHT = ["grid_cell", "timestamp", "product_id", "centre_lat", "centre_lon", "pixel_bbox", "unique_id"]
SAME_VECTOR_MIN_COSINE = 0.9999


def siglip_file(s2_shard_number: int) -> str:
    """The SigLIP file covering an S2L2A shard: part_03132 is in part_03101-03200."""
    lo = (s2_shard_number - 1) // 100 * 100 + 1
    return f"embeddings/part_{lo:05d}-{lo + 99:05d}.parquet"


def fragment_id(cell_id: str, pixel_bbox: list[int]) -> str:
    """'<cell_id>:<row offset>:<column offset>' in pixels; pixel_bbox is (x0, y0, x1, y1)."""
    return f"{cell_id}:{pixel_bbox[1]}:{pixel_bbox[0]}"


def schema(dim: int) -> pa.Schema:
    return pa.schema(
        [
            ("fragment_id", pa.string()),
            ("cell_id", pa.string()),
            ("unique_id", pa.string()),
            ("product_id", pa.string()),
            ("imagery_date", pa.string()),
            ("imagery_season", pa.string()),
            ("lat", pa.float64()),
            ("lon", pa.float64()),
            ("pixel_bbox", pa.list_(pa.int64())),
            ("embedding", pa.list_(pa.float32(), dim)),
        ]
    )


def colorado_fragments(table: pa.Table, cell_ids: set[str]) -> tuple[pa.Table, dict[str, int]]:
    """Colorado's rows of a SigLIP table, one per window, L2-normalized and sorted by fragment_id."""
    table = table.filter(pc.is_in(table["grid_cell"], value_set=pa.array(sorted(cell_ids))))
    n = table.num_rows
    vectors = normalize(np.asarray(pc.list_flatten(table["embedding"]), dtype=np.float32).reshape(n, -1))
    rows = table.drop_columns(["embedding"]).to_pylist()
    kept: dict[str, tuple[dict[str, Any], int]] = {}
    differing = 0
    ambiguous: set[str] = set()
    for i in sorted(range(n), key=lambda i: rows[i]["unique_id"]):
        fid = fragment_id(rows[i]["grid_cell"], rows[i]["pixel_bbox"])
        if fid in kept:
            if float(vectors[kept[fid][1]] @ vectors[i]) < SAME_VECTOR_MIN_COSINE:
                differing += 1
                ambiguous.add(fid)
            continue
        kept[fid] = (rows[i], i)
    out = []
    for fid in sorted(set(kept) - ambiguous):
        r, i = kept[fid]
        out.append(
            {
                "fragment_id": fid,
                "cell_id": r["grid_cell"],
                "unique_id": r["unique_id"],
                "product_id": r["product_id"],
                "imagery_date": imagery_date(r["timestamp"]),
                "imagery_season": imagery_season(r["timestamp"]),
                "lat": float(r["centre_lat"]),
                "lon": float(r["centre_lon"]),
                "pixel_bbox": list(r["pixel_bbox"]),
                "embedding": vectors[i].tolist(),
            }
        )
    report = {
        "rows_read": n,
        "duplicates_dropped": n - len(kept),
        "duplicates_differing": differing,
        "ambiguous_windows_dropped": len(ambiguous),
    }
    return pa.Table.from_pylist(out, schema=schema(vectors.shape[1])), report


def shared_vector_rows(matrix: np.ndarray, cell_ids: np.ndarray, min_cells: int) -> np.ndarray:
    """Rows whose vector (to 4 decimals) is found in at least min_cells different cells."""
    keys = [bytes(r) for r in np.round(matrix, 4)]
    cells_with: dict[bytes, set[str]] = {}
    for key, cell in zip(keys, cell_ids.tolist(), strict=True):
        cells_with.setdefault(key, set()).add(cell)
    return np.array([len(cells_with[k]) >= min_cells for k in keys], dtype=bool)


def read_file(path: str, cell_ids: set[str]) -> tuple[pa.Table, dict[str, int]]:
    """One SigLIP file's Colorado fragments, filtering in Arrow before anything becomes Python objects."""
    from huggingface_hub import HfFileSystem  # extract group only

    with HfFileSystem().open(f"datasets/{SIGLIP}@{REVISIONS[SIGLIP]}/{path}", "rb", block_size=8 << 20) as f:
        pf = pq.ParquetFile(f)
        light = pf.read(columns=LIGHT)
        mask = pc.is_in(light["grid_cell"], value_set=pa.array(sorted(cell_ids)))
        embedding = pf.read(columns=["embedding"])["embedding"].filter(mask)
    return colorado_fragments(light.filter(mask).append_column("embedding", embedding), cell_ids)


def main() -> None:
    out = work_dir()
    parts_dir = out / "siglip_parts"
    parts_dir.mkdir(exist_ok=True)
    cells = duckdb.sql(f"""
        select distinct c.cell_id, cast(regexp_extract(m.parquet_url, 'part_(\\d+)', 1) as integer) as shard
        from read_parquet('{out / "cells.parquet"}') c
        join read_parquet('{hf_file(S2, "metadata.parquet")}') m on m.grid_cell = c.cell_id
    """).fetchall()
    cell_ids = {c for c, _ in cells}
    files = sorted({siglip_file(s) for _, s in cells})
    reports = {}
    for path in pending(files, parts_dir):
        table, report = with_retries(lambda p=path: read_file(p, cell_ids))
        write_part(table, parts_dir, path)
        part_path(parts_dir, path).with_suffix(".json").write_text(json.dumps(report))
        print(f"  {path}: {table.num_rows} fragments {report}", flush=True)
    for path in files:
        reports[path] = json.loads(part_path(parts_dir, path).with_suffix(".json").read_text())

    dim = pq.read_schema(part_path(parts_dir, files[0])).field("embedding").type.list_size
    table = combine_parts(parts_dir, schema(dim), [], sort_by=("fragment_id",))  # cells can be missing: see below
    matrix = pc.list_flatten(table["embedding"]).to_numpy().reshape(table.num_rows, dim)
    shared = shared_vector_rows(matrix, np.array(table.column("cell_id").to_pylist()), SHARED_VECTOR_MIN_CELLS)
    table = table.filter(pa.array(~shared))
    pq.write_table(table, out / "embeddings.parquet", compression="zstd")
    per_cell = Counter(table.column("cell_id").to_pylist())
    record = {
        "revision": {SIGLIP: REVISIONS[SIGLIP]},
        "files": reports,
        "shared_vector_fragments_dropped": int(shared.sum()),
        "fragments": table.num_rows,
        "cells": len(per_cell),
        "missing_cells": sorted(cell_ids - set(per_cell)),  # no fragment left: no similarity for these cells
        "fragments_per_cell": {str(n): k for n, k in sorted(Counter(per_cell.values()).items())},
        "embedding_dim": dim,
        "matrix_MB_float32": round(table.num_rows * dim * 4 / 1e6, 1),
    }
    (out / "embeddings.source.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
