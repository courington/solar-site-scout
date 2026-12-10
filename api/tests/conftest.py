"""Shared test setup."""

import os

import pytest

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")  # keep test output to test results
# Logfire is configured by the API at startup; tests that check spans configure it through capfire
os.environ.setdefault("LOGFIRE_IGNORE_NO_CONFIG", "1")


@pytest.fixture
def anyio_backend() -> str:
    """Async tests (marked anyio) run on asyncio, as Pydantic AI and FastAPI do."""
    return "asyncio"
