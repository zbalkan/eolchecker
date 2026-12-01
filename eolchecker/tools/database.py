from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..models import HardwareLifecycle, SoftwareLifecycle

logger = logging.getLogger(__name__)
CACHE_SCHEMA_VERSION = 1


class CacheError(RuntimeError):
    """Raised when the lifecycle cache cannot be read or safely replaced."""


class Database:
    """A SQLite-backed lifecycle cache with atomic refresh semantics."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).expanduser()

    def save(
        self,
        software_list: Sequence[SoftwareLifecycle],
        hardware_list: Sequence[HardwareLifecycle],
    ) -> bool:
        """Persist a complete validated generation without risking the active cache.

        A new database is built alongside the active cache and then atomically
        substituted only after both datasets have been written successfully.
        """
        software_records = list(software_list)
        hardware_records = list(hardware_list)
        self._validate_records(software_records, hardware_records)

        temporary_path: Path | None = None
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                dir=self._path.parent,
                prefix=f".{self._path.name}.",
                suffix=".tmp",
            )
            temporary_path = Path(temporary_name)
            os.close(descriptor)
            self._build_generation(temporary_path, software_records, hardware_records)
            os.replace(temporary_path, self._path)
            logger.info(
                "Replaced lifecycle cache at %s with %s software and %s hardware records",
                self._path,
                len(software_records),
                len(hardware_records),
            )
            return True
        except (OSError, sqlite3.Error) as exception:
            raise CacheError(f"Could not safely replace cache at {self._path}: {exception}") from exception
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError as exception:
                    logger.warning("Could not remove temporary cache file %s: %s", temporary_path, exception)

    def search_software(self, software_name: str) -> list[SoftwareLifecycle]:
        """Search literal substrings; an empty term enumerates all software records."""
        query = self._normalized_query(software_name)
        rows = self._fetch_all(
            "SELECT name, version, eol, is_eol FROM software WHERE name LIKE ? ESCAPE '!' ORDER BY name, version",
            (query,),
        )
        try:
            records: list[SoftwareLifecycle] = []
            for name, version, eol, status in rows:
                if status not in (None, 0, 1):
                    raise ValueError("Invalid cached EOL status")
                records.append(SoftwareLifecycle(name, version, eol, None if status is None else bool(status)))
            return records
        except (ValueError, TypeError, AttributeError) as exception:
            raise CacheError(
                f"Invalid software cache at {self._path}; run --update to rebuild the cache"
            ) from exception

    def search_hardware(self, hardware_name: str) -> list[HardwareLifecycle]:
        """Search literal substrings; an empty term enumerates all hardware records."""
        query = self._normalized_query(hardware_name)
        rows = self._fetch_all(
            """
            SELECT manufacturer, model, end_of_manufacturer_support, end_of_service_life,
                   manufacturer_support_custom, service_life_custom
            FROM hardware
            WHERE manufacturer LIKE ? ESCAPE '!' OR model LIKE ? ESCAPE '!'
            ORDER BY manufacturer, model
            """,
            (query, query),
        )
        try:
            return [HardwareLifecycle(*row) for row in rows]
        except (ValueError, TypeError, AttributeError) as exception:
            raise CacheError(
                f"Invalid hardware cache at {self._path}; run --update to rebuild the cache"
            ) from exception

    def last_updated(self) -> datetime:
        """Return the cache file modification time in UTC."""
        try:
            return datetime.fromtimestamp(self._path.stat().st_mtime, UTC)
        except OSError as exception:
            raise CacheError(f"Could not read cache timestamp at {self._path}: {exception}") from exception

    def close(self) -> None:
        """Retain the previous public API; connections are scoped per operation."""

    @staticmethod
    def _validate_records(
        software_records: Sequence[SoftwareLifecycle], hardware_records: Sequence[HardwareLifecycle]
    ) -> None:
        if not software_records:
            raise CacheError("Refusing to replace the cache with an empty software dataset")
        if not hardware_records:
            raise CacheError("Refusing to replace the cache with an empty hardware dataset")
        if not all(isinstance(record, SoftwareLifecycle) for record in software_records):
            raise CacheError("Software dataset contains an invalid record")
        if not all(isinstance(record, HardwareLifecycle) for record in hardware_records):
            raise CacheError("Hardware dataset contains an invalid record")

    @staticmethod
    def _build_generation(
        path: Path,
        software_records: Sequence[SoftwareLifecycle],
        hardware_records: Sequence[HardwareLifecycle],
    ) -> None:
        connection = sqlite3.connect(path)
        try:
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute(f"PRAGMA user_version = {CACHE_SCHEMA_VERSION}")
            connection.execute(
                "CREATE TABLE software (name TEXT NOT NULL, version TEXT NOT NULL, eol TEXT NOT NULL, "
                "is_eol INTEGER CHECK (is_eol IN (0, 1)))"
            )
            connection.execute(
                "CREATE TABLE hardware (manufacturer TEXT NOT NULL, model TEXT NOT NULL, "
                "end_of_manufacturer_support TEXT, end_of_service_life TEXT, "
                "manufacturer_support_custom TEXT, service_life_custom TEXT, "
                "CHECK (end_of_manufacturer_support IS NOT NULL OR end_of_service_life IS NOT NULL))"
            )
            connection.executemany(
                "INSERT INTO software (name, version, eol, is_eol) VALUES (?, ?, ?, ?)",
                [(record.name, record.version, record.eol, record.is_eol) for record in software_records],
            )
            connection.executemany(
                "INSERT INTO hardware (manufacturer, model, end_of_manufacturer_support, end_of_service_life, "
                "manufacturer_support_custom, service_life_custom) VALUES (?, ?, ?, ?, ?, ?)",
                [(record.manufacturer, record.model, record.end_of_manufacturer_support, record.end_of_service_life,
                  record.manufacturer_support_custom, record.service_life_custom)
                 for record in hardware_records],
            )
            # Leading-wildcard searches scan these indexes, but they assist ORDER BY.
            connection.execute("CREATE INDEX software_name_index ON software(name)")
            connection.execute("CREATE INDEX hardware_lookup_index ON hardware(manufacturer, model)")
            software_count = connection.execute("SELECT COUNT(*) FROM software").fetchone()[0]
            hardware_count = connection.execute("SELECT COUNT(*) FROM hardware").fetchone()[0]
            if software_count != len(software_records) or hardware_count != len(hardware_records):
                raise CacheError("Cache validation failed after writing the refreshed datasets")
            connection.commit()
        finally:
            connection.close()

    def _fetch_all(self, statement: str, parameters: tuple[str, ...]) -> list[tuple[Any, ...]]:
        if not self._path.is_file():
            raise CacheError(f"Cache not found at {self._path}; run --update first")
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(f"{self._path.resolve().as_uri()}?mode=ro", uri=True)
            schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if schema_version != CACHE_SCHEMA_VERSION:
                raise CacheError(
                    f"Unsupported cache format {schema_version} at {self._path}; "
                    f"expected {CACHE_SCHEMA_VERSION}; run --update to rebuild the cache"
                )
            return connection.execute(statement, parameters).fetchall()
        except sqlite3.Error as exception:
            raise CacheError(
                f"Could not read cache at {self._path}: {exception}; run --update to rebuild the cache"
            ) from exception
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _normalized_query(value: str) -> str:
        escaped = value.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        return f"%{escaped}%"
