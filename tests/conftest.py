"""Shared pytest fixtures and path configuration for CS2 BUFF Monitor tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.storage import Storage  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    """Register custom markers locally within tests/."""
    config.addinivalue_line("markers", "live: marks tests that hit the live NetEase BUFF public API")


@pytest.fixture
def tmp_storage(tmp_path: Path) -> Storage:
    """Create an isolated Storage instance backed by temporary SQLite and JSON files."""
    return Storage(
        db_path=tmp_path / "test_market.db",
        config_path=tmp_path / "test_config.json",
    )
