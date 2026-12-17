"""Shared pytest fixtures."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from sqlite_workbench.core.database import Database

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
sys.path.insert(0, str(EXAMPLES))

from create_sample_db import create_sample_db  # noqa: E402


@pytest.fixture
def db() -> Iterator[Database]:
    """An in-memory database with a small table, closed after the test."""
    database = Database()
    database.open_memory()
    database.execute("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT NOT NULL, age INTEGER)")
    database.executemany(
        "INSERT INTO people (name, age) VALUES (?, ?)",
        [("Ada", 36), ("Linus", 54), ("Grace", None)],
    )
    database.commit()
    yield database
    database.close()


@pytest.fixture
def file_db(tmp_path: Path) -> Iterator[Database]:
    """The bookstore sample database, created fresh in a temporary folder."""
    path = create_sample_db(tmp_path / "bookstore.db", customers=30, orders=60)
    database = Database()
    database.open(path)
    yield database
    database.close()
