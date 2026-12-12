"""Manual check 3 (similarity): render each reference site's fragment beside its 5 most similar cells.

Run from api/ after make extract:  uv run python -m scripts.similarity_check
Writes data/work/similarity_check.png and data/work/similarity_check.md (git-ignored: derived from the datasets).

One row per reference site in reference_sites.json: first the site's own fragment in true color with the plant's
center marked (the first half of the check: does the fragment show the plant?), then the best fragment of each
of the 5 most similar cells across Colorado, best first, leaving out the reference's own cell (the second half:
do they look like the reference?). The ranking is the one find_similar uses (similarity.top_k_cells over the
store's normalized embeddings), so the check sees what the agent sees. The markdown lists each tile's cell,
county, cosine, imagery date and season, in the same order. Imagery is read from Core-S2L2A at the pinned
revision (B04, B03, B02, at SigLIP's x2.5 brightness), so this needs the extract group and a network connection.
"""

import json

import duckdb
import numpy as np

from extract.s2 import S2, dn_offset, processing_baseline, read_band
from extract.sources import data_dir, hf_file, read_rows, shard_from_url, with_retries, work_dir
from sitescout.similarity import top_k_cells
from sitescout.store import Store

TOP = 5
TILE = 384  # a SigLIP fragment window
GAP = 8
MARK = [[[255]], [[0]], [[255]]]  # magenta, as in reference_sites.png


def fragment_rgb(fragment: dict, mark: tuple[float, float] | None, meta: duckdb.DuckDBPyConnection) -> np.ndarray:
    """A fragment's true-color window, with a cross at (lon, lat) if given."""
    from rasterio.transform import rowcol
    from rasterio.warp import transform

    url, row = meta.execute(
        f"select parquet_url, parquet_row from read_parquet('{hf_file(S2, 'metadata.parquet')}') "
        "where grid_cell = ? and product_id = ?",
        [fragment["cell_id"], fragment["product_id"]],
    ).fetchone()
    rec = with_retries(lambda: read_rows(S2, shard_from_url(url), [int(row)], ["B04", "B03", "B02"]))[0]
    x0, y0, x1, y1 = fragment["pixel_bbox"]
    offset = dn_offset(processing_baseline(fragment["product_id"]))
    bands, profile = [], None
    for b in ("B04", "B03", "B02"):
        arr, profile = read_band(rec[b])
        bands.append((arr[y0:y1, x0:x1].astype(np.float64) - offset) / 10000.0)
    rgb = (np.clip(np.stack(bands) * 2.5, 0, 1) * 255).astype(np.uint8)
    if mark is not None:
        xs, ys = transform("EPSG:4326", profile["crs"], [mark[0]], [mark[1]])
        r, c = rowcol(profile["transform"], xs[0], ys[0])
        r, c = r - y0, c - x0
        if 0 <= r < rgb.shape[1] and 0 <= c < rgb.shape[2]:
            rgb[:, max(r - 12, 0) : r + 13, max(c - 1, 0) : c + 2] = MARK
            rgb[:, max(r - 1, 0) : r + 2, max(c - 12, 0) : c + 13] = MARK
    return rgb


def main() -> None:
    import rasterio

    store = Store(data_dir())
    emb = store.embeddings()
    sites = json.loads((data_dir() / "reference_sites.json").read_text())
    con = duckdb.connect()
    fragments = {
        r[0]: dict(
            zip(
                ["fragment_id", "cell_id", "product_id", "imagery_date", "imagery_season", "pixel_bbox"], r, strict=True
            )
        )
        for r in con.execute(
            "select fragment_id, cell_id, product_id, imagery_date, imagery_season, pixel_bbox "
            f"from read_parquet('{data_dir() / 'embeddings.parquet'}')"
        ).fetchall()
    }
    counties = dict(
        con.execute(f"select cell_id, county from read_parquet('{data_dir() / 'cells.parquet'}')").fetchall()
    )
    meta = duckdb.connect()

    size = TILE + GAP
    sheet = np.full((3, len(sites) * size, (TOP + 1) * size + GAP * 2), 255, np.uint8)
    lines = [
        "Rows are reference sites; the first tile is the site's fragment (plant center marked in magenta), then the",
        f"{TOP} most similar cells across Colorado, best first, each shown by its best fragment.",
        "",
        "| Site | Tile | Cell | County | Cosine | Imagery |",
        "|---|---|---|---|---|---|",
    ]
    for i, site in enumerate(sites):
        row, name = store.site_reference_row(site["name"])
        best = top_k_cells(emb.matrix, emb.matrix[row], emb.cell_ids, allowed=None, k=TOP + 1)
        best = [b for b in best if b[0] != site["cell_id"]][:TOP]
        ref = fragments[site["fragment_id"]]
        tiles = [(ref, (site["lon"], site["lat"]), 1.0, "reference")]
        tiles += [
            (fragments[str(emb.fragment_ids[r])], None, score, f"#{n}") for n, (_, r, score) in enumerate(best, 1)
        ]
        for j, (frag, mark, score, label) in enumerate(tiles):
            rgb = fragment_rgb(frag, mark, meta)
            x = j * size + (GAP * 2 if j else 0)  # a wider gap after the reference
            sheet[:, i * size : i * size + rgb.shape[1], x : x + rgb.shape[2]] = rgb
            lines.append(
                f"| {name if j == 0 else ''} | {label} | {frag['cell_id']} | {counties.get(frag['cell_id'], '?')} | "
                f"{score:.4f} | {frag['imagery_date']} {frag['imagery_season']} |"
            )
            print(lines[-1])
    out = work_dir() / "similarity_check.png"
    with rasterio.open(
        out, "w", driver="PNG", width=sheet.shape[2], height=sheet.shape[1], count=3, dtype="uint8"
    ) as ds:
        ds.write(sheet)
    (work_dir() / "similarity_check.md").write_text("\n".join(lines) + "\n")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
