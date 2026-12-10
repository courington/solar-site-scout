"""extract/siglip.py: file lookup, fragment ids, duplicate rows and the normalized fragment table."""

from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from extract.siglip import colorado_fragments, fragment_id, siglip_file

RECORDED = Path(__file__).parent / "fixtures" / "recorded" / "siglip_436U_896L.parquet"
PRODUCT = "S2B_MSIL2A_20190603T173909_N9999_R098_T13SFD_20230504T045957"


def raw(rows: list[dict]) -> pa.Table:
    base = {"timestamp": "20190603T173909", "product_id": PRODUCT, "centre_lat": 39.2, "centre_lon": -103.7}
    return pa.Table.from_pylist([base | r for r in rows])


def test_siglip_files_follow_s2_shard_numbers() -> None:
    assert siglip_file(3001) == "embeddings/part_03001-03100.parquet"
    assert siglip_file(3100) == "embeddings/part_03001-03100.parquet"
    assert siglip_file(3132) == "embeddings/part_03101-03200.parquet"


def test_fragment_id_is_cell_then_row_and_column_offsets() -> None:
    # pixel_bbox is (x0, y0, x1, y1): the second fragment of a cell sits 342 px south of the first
    assert fragment_id("436U_896L", [0, 342, 384, 726]) == "436U_896L:342:0"


def test_fragments_are_filtered_normalized_and_sorted() -> None:
    table = raw(
        [
            {"grid_cell": "436U_896L", "pixel_bbox": [342, 0, 726, 384], "unique_id": "u2", "embedding": [0.0, 2.0]},
            {"grid_cell": "999U_999L", "pixel_bbox": [0, 0, 384, 384], "unique_id": "u9", "embedding": [1.0, 0.0]},
            {"grid_cell": "436U_896L", "pixel_bbox": [0, 0, 384, 384], "unique_id": "u1", "embedding": [3.0, 4.0]},
        ]
    )
    out, report = colorado_fragments(table, {"436U_896L"})
    assert out.column("fragment_id").to_pylist() == ["436U_896L:0:0", "436U_896L:0:342"]
    assert out.column("embedding").to_pylist()[0] == pytest.approx([0.6, 0.8])
    assert out.column("imagery_date").to_pylist() == ["2019-06-03", "2019-06-03"]
    assert out.column("imagery_season").to_pylist() == ["summer", "summer"]
    assert out.schema.field("embedding").type == pa.list_(pa.float32(), 2)
    assert report == {
        "rows_read": 2,
        "duplicates_dropped": 0,
        "duplicates_differing": 0,
        "ambiguous_windows_dropped": 0,
    }


def test_duplicate_windows_keep_one_row() -> None:
    # Core-S2RGB-SigLIP repeats some cells' 9 windows four times
    rows = [
        {"grid_cell": "448U_880L", "pixel_bbox": [0, 0, 384, 384], "unique_id": u, "embedding": e}
        for u, e in (("b", [1.0, 0.0]), ("a", [1.0, 0.0]), ("c", [2.0, 0.0]))
    ]
    out, report = colorado_fragments(raw(rows), {"448U_880L"})
    assert out.column("unique_id").to_pylist() == ["a"]  # the smallest unique_id is kept
    assert report == {
        "rows_read": 3,
        "duplicates_dropped": 2,
        "duplicates_differing": 0,
        "ambiguous_windows_dropped": 0,
    }


def test_duplicates_that_disagree_drop_the_window() -> None:
    # 440U_877L's copies hold two different vectors under one date: which image each came from is unknown
    rows = [
        {"grid_cell": "440U_877L", "pixel_bbox": [0, 0, 384, 384], "unique_id": u, "embedding": e}
        for u, e in (("a", [1.0, 0.0]), ("b", [0.0, 1.0]), ("c", [1.0, 0.0]))
    ]
    rows.append({"grid_cell": "440U_877L", "pixel_bbox": [342, 0, 726, 384], "unique_id": "d", "embedding": [1.0, 1.0]})
    out, report = colorado_fragments(raw(rows), {"440U_877L"})
    assert out.column("fragment_id").to_pylist() == ["440U_877L:0:342"]
    assert report == {
        "rows_read": 4,
        "duplicates_dropped": 2,
        "duplicates_differing": 1,
        "ambiguous_windows_dropped": 1,
    }


@pytest.mark.skipif(not RECORDED.exists(), reason="recorded fixtures not present")
def test_recorded_rows_become_nine_unit_fragments() -> None:
    import pyarrow.parquet as pq

    out, report = colorado_fragments(pq.read_table(RECORDED), {"436U_896L"})
    assert out.num_rows == 9 and report["duplicates_dropped"] == 0
    norms = np.linalg.norm(np.array(out.column("embedding").to_pylist()), axis=1)
    assert norms == pytest.approx(np.ones(9), abs=1e-5)
    assert out.column("fragment_id").to_pylist()[:3] == ["436U_896L:0:0", "436U_896L:0:342", "436U_896L:0:684"]


def test_vectors_shared_across_cells_are_flagged() -> None:
    from extract.siglip import shared_vector_rows

    blank = [0.6, 0.8, 0.0]
    matrix = np.array([blank, blank, [1, 0, 0], blank, [0, 1, 0], blank, [0, 0, 1], [0, 0, 1]], dtype=np.float32)
    cells = np.array(["a", "a", "a", "b", "b", "c", "d", "d"])
    # blank is in 3 cells: flagged everywhere; [0, 0, 1] repeats only inside cell d: kept
    assert shared_vector_rows(matrix, cells, min_cells=3).tolist() == [
        True,
        True,
        False,
        True,
        False,
        True,
        False,
        False,
    ]
    assert not shared_vector_rows(matrix, cells, min_cells=4).any()
