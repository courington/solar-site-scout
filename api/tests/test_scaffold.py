"""Checks that the scaffold is wired: the package imports and the probe's pure helpers behave.

The probe helpers need the `extract` group, which CI doesn't install, so those tests
skip there and run locally after `make install`.
"""

import pytest

import sitescout


def test_package_imports() -> None:
    assert sitescout.__version__


def test_probe_dn_offset_by_baseline() -> None:
    pytest.importorskip("rasterio", reason="needs the extract group")
    from scripts.probe_major_tom import dn_offset, processing_baseline

    # Measured in Task 1: 04.00-05.xx carry +1000; 02.xx and N9999 carry none.
    assert dn_offset(400) == 1000
    assert dn_offset(509) == 1000
    assert dn_offset(211) == 0
    assert dn_offset(9999) == 0
    assert dn_offset(None) == 0
    assert processing_baseline("S2B_MSIL2A_20190603T173909_N9999_R098_T13SFD_20230504T045957") == 9999
    assert processing_baseline("not a product id") is None


def test_probe_shard_from_url() -> None:
    pytest.importorskip("rasterio", reason="needs the extract group")
    from scripts.probe_major_tom import shard_from_url

    url = "https://huggingface.co/datasets/Major-TOM/Core-DEM/resolve/main/images/part_02539.parquet"
    assert shard_from_url(url) == "images/part_02539.parquet"
    with pytest.raises(ValueError):
        shard_from_url("https://example.com/no-resolve-segment.parquet")
