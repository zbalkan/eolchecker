from __future__ import annotations

import sqlite3
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import pytest

from eolchecker.models import HardwareLifecycle, SoftwareLifecycle
from eolchecker.tools.database import CacheError, Database


def software(name: str = "nginx") -> SoftwareLifecycle:
    return SoftwareLifecycle(name=name, version="1.0", eol="2030-01-01")


def hardware(model: str = "PowerEdge") -> HardwareLifecycle:
    return HardwareLifecycle(manufacturer="Dell", model=model, end_of_manufacturer_support="2030-01-01")


def test_empty_refresh_is_rejected_and_preserves_active_cache(tmp_path: Path) -> None:
    cache_path = tmp_path / "eol.db"
    database = Database(cache_path)
    database.save([software()], [hardware()])

    with pytest.raises(CacheError, match="empty software"):
        database.save([], [hardware("Replacement")])

    assert database.search_software("nginx") == [software()]
    assert database.search_hardware("PowerEdge") == [hardware()]


def test_failed_generation_build_preserves_active_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_path = tmp_path / "eol.db"
    database = Database(cache_path)
    database.save([software()], [hardware()])

    def fail_build(*_: object) -> None:
        raise sqlite3.OperationalError("simulated disk failure")

    monkeypatch.setattr(database, "_build_generation", fail_build)

    with pytest.raises(CacheError, match="simulated disk failure"):
        database.save([software("replacement")], [hardware("replacement")])

    assert database.search_software("nginx") == [software()]
    assert database.search_hardware("PowerEdge") == [hardware()]


def test_searching_a_missing_cache_raises_operational_error(tmp_path: Path) -> None:
    path = tmp_path / "missing.db"
    database = Database(path)

    with pytest.raises(CacheError, match="run --update"):
        database.search_software("nginx")
    with pytest.raises(CacheError, match="run --update"):
        database.search_hardware("PowerEdge")
    assert not path.exists()


def test_successful_refresh_replaces_the_whole_generation(tmp_path: Path) -> None:
    database = Database(tmp_path / "eol.db")
    database.save([software("old")], [hardware("old")])

    database.save([software("new")], [hardware("new")])

    assert database.search_software("old") == []
    assert database.search_hardware("old") == []
    assert database.search_software("new") == [software("new")]
    assert database.search_hardware("new") == [hardware("new")]


def test_generation_connection_is_closed_before_cache_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import eolchecker.tools.database as database_module

    original_connect = sqlite3.connect
    connections: list[TrackingConnection] = []

    class TrackingConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection
            self.closed = False

        def __getattr__(self, name: str) -> object:
            return getattr(self._connection, name)

        def __enter__(self) -> Self:
            self._connection.__enter__()
            return self

        def __exit__(
            self,
            exception_type: type[BaseException] | None,
            exception: BaseException | None,
            traceback: TracebackType | None,
        ) -> bool | None:
            return self._connection.__exit__(exception_type, exception, traceback)

        def close(self) -> None:
            self.closed = True
            self._connection.close()

    def tracking_connect(*arguments: Any, **keywords: Any) -> TrackingConnection:
        connection = TrackingConnection(
            original_connect(*arguments, **keywords)  # type: ignore[call-overload]
        )
        connections.append(connection)
        return connection

    monkeypatch.setattr(database_module.sqlite3, "connect", tracking_connect)

    Database(tmp_path / "eol.db").save([software()], [hardware()])

    assert len(connections) == 1
    assert connections[0].closed


@pytest.mark.parametrize("term", ["%", "_", "!"])
def test_search_metacharacters_are_literal(tmp_path: Path, term: str) -> None:
    database = Database(tmp_path / "eol.db")
    matching_software = software(f"literal{term}value")
    matching_hardware = hardware(f"literal{term}value")
    manufacturer_match = HardwareLifecycle(f"vendor{term}name", "model", "unknown")
    database.save([matching_software, software("literalXvalue")],
                  [matching_hardware, manufacturer_match, hardware("literalXvalue")])
    assert database.search_software(term) == [matching_software]
    assert database.search_hardware(term) == [matching_hardware, manufacturer_match]
    assert len(database.search_software("")) == 2
    assert len(database.search_hardware("")) == 3


def test_lifecycle_fields_round_trip(tmp_path: Path) -> None:
    database = Database(tmp_path / "eol.db")
    software_records = [
        SoftwareLifecycle("nginx", "1", "unknown", True),
        SoftwareLifecycle("nginx", "2", "unknown", False),
        SoftwareLifecycle("nginx", "3", "2028-12-01", None),
    ]
    hardware_records = [
        HardwareLifecycle("Dell", "A", "unknown", "2028-12-01"),
        HardwareLifecycle("Dell", "B", "custom", "custom", "Estimated 2015", "legacy"),
        HardwareLifecycle("Dell", "C", "2028-12-01", None),
    ]
    database.save(software_records, hardware_records)
    assert database.search_software("nginx") == software_records
    assert database.search_hardware("Dell") == hardware_records


def test_incompatible_cache_requires_refresh(tmp_path: Path) -> None:
    path = tmp_path / "eol.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE software (name TEXT, version TEXT, eol TEXT)")
        connection.execute("CREATE TABLE hardware (manufacturer TEXT, model TEXT, eol TEXT)")
        connection.execute("INSERT INTO software VALUES ('nginx', '1', 'unknown')")
        connection.execute("INSERT INTO hardware VALUES ('Dell', 'A', 'unknown')")
    connection.close()
    original = path.read_bytes()
    database = Database(path)
    with pytest.raises(CacheError, match="run --update"):
        database.search_software("nginx")
    with pytest.raises(CacheError, match="run --update"):
        database.search_hardware("Dell")
    assert path.read_bytes() == original
    database.save([software()], [hardware()])
    assert database.search_software("nginx") == [software()]
    assert database.search_hardware("Dell") == [hardware()]


@pytest.mark.parametrize(
    ("statement", "table"),
    [
        ("UPDATE software SET eol = 'invalid-date'", "software"),
        ("UPDATE software SET is_eol = 2", "software"),
        ("UPDATE hardware SET end_of_manufacturer_support = 'invalid-date'", "hardware"),
    ],
)
def test_invalid_cached_lifecycle_value_requires_refresh(tmp_path: Path, statement: str, table: str) -> None:
    path = tmp_path / "eol.db"
    database = Database(path)
    database.save([software()], [hardware()])
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA ignore_check_constraints = ON")
        connection.execute(statement)
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(CacheError, match="run --update"):
        if table == "software":
            database.search_software("nginx")
        else:
            database.search_hardware("Dell")


@pytest.mark.parametrize("schema_version", [0, 2, 99])
def test_cache_version_mismatch(tmp_path: Path, schema_version: int) -> None:
    path = tmp_path / "eol.db"
    database = Database(path)
    database.save([software()], [hardware()])
    connection = sqlite3.connect(path)
    try:
        connection.execute(f"PRAGMA user_version = {schema_version}")
        connection.commit()
    finally:
        connection.close()
    original = path.read_bytes()
    with pytest.raises(CacheError, match="run --update"):
        database.search_software("nginx")
    with pytest.raises(CacheError, match="run --update"):
        database.search_hardware("Dell")
    assert path.read_bytes() == original
    database.save([software()], [hardware()])
    assert database.search_hardware("Dell") == [hardware()]
