"""Shared test setup."""

import os

import pytest

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")  # keep test output to test results


@pytest.fixture
def anyio_backend() -> str:
    """Async tests (marked anyio) run on asyncio, as Pydantic AI and FastAPI do."""
    return "asyncio"
