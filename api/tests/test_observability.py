"""Where configure() looks for the Logfire project credential (no network, no token read)."""

from pathlib import Path

import pytest

from sitescout.observability import REPO_CREDENTIALS_DIR, credentials_dir


def test_credentials_default_to_the_repo_root_not_api() -> None:
    assert REPO_CREDENTIALS_DIR.name == ".logfire"
    assert (REPO_CREDENTIALS_DIR.parent / "api" / "sitescout" / "observability.py").is_file()


def test_credentials_dir_follows_the_sdk_env_var(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LOGFIRE_CREDENTIALS_DIR", raising=False)
    assert credentials_dir() == REPO_CREDENTIALS_DIR
    monkeypatch.setenv("LOGFIRE_CREDENTIALS_DIR", str(tmp_path))
    assert credentials_dir() == tmp_path
