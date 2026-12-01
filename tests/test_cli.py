from __future__ import annotations

import logging
import os
import sqlite3
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Self

import pytest

import eolchecker.eolchecker as cli
from eolchecker.models import HardwareLifecycle, SoftwareLifecycle
from eolchecker.tools import Database
from eolchecker.tools.downloader import SourceError


def test_no_arguments_prints_help_without_creating_cache(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache_path = tmp_path / "eol.db"

    exit_code = cli.main(["--cache-path", str(cache_path)])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "usage:" in captured.out
    assert not cache_path.exists()


def test_missing_cache_query_is_read_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache_path = tmp_path / "eol.db"

    exit_code = cli.main(["--cache-path", str(cache_path), "--software", "nginx"])

    captured = capsys.readouterr()
    assert exit_code == 3
    assert "--update" in captured.err
    assert "No software matches" not in captured.out
    assert not cache_path.exists()


def test_update_persists_downloaded_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_path = tmp_path / "eol.db"

    class StubDownloader:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def get_eol_software(self) -> list[SoftwareLifecycle]:
            return [SoftwareLifecycle("nginx", "1.26", "2026-04-23")]

        def get_eol_hardware(self) -> list[HardwareLifecycle]:
            return [HardwareLifecycle("Dell", "PowerEdge", "2030-01-01")]

    monkeypatch.setattr(cli, "Downloader", StubDownloader)

    exit_code = cli.main(["--cache-path", str(cache_path), "--update", "--software", "nginx"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert cache_path.is_file()
    assert "Updated lifecycle cache" in captured.out
    assert "nginx, 1.26: 2026-04-23" in captured.out


def test_update_failure_returns_operational_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingDownloader:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def get_eol_software(self) -> list[SoftwareLifecycle]:
            raise SourceError("upstream unavailable")

        def get_eol_hardware(self) -> list[HardwareLifecycle]:
            raise AssertionError("Hardware source must not be called after software failure")

    monkeypatch.setattr(cli, "Downloader", FailingDownloader)

    exit_code = cli.main(["--cache-path", str(tmp_path / "eol.db"), "--update"])

    captured = capsys.readouterr()
    assert exit_code == 3
    assert "ERROR: upstream unavailable" in captured.err


@pytest.mark.parametrize("option", ["--software", "--hardware"])
@pytest.mark.parametrize("term", ["", "  ", "\t"])
def test_blank_search_rejected(option: str, term: str, tmp_path: Path) -> None:
    cache_path = tmp_path / "eol.db"
    with pytest.raises(SystemExit) as exception:
        cli.main([option, term, "--cache-path", str(cache_path)])
    assert exception.value.code == 2
    assert not cache_path.exists()


@pytest.mark.parametrize("cache_home", [None, "", "relative"])
def test_default_cache_path_fallback(
    cache_home: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    if cache_home is None:
        monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_CACHE_HOME", cache_home)
    assert cli.default_cache_path() == tmp_path / ".cache" / "eolchecker" / "eol.db"


def test_absolute_cache_home_without_home_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable_home() -> Path:
        raise RuntimeError("home unavailable")

    monkeypatch.setattr(Path, "home", unavailable_home)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert cli.default_cache_path() == tmp_path / "eolchecker" / "eol.db"


def test_help_and_explicit_cache_without_home_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unavailable_home() -> Path:
        raise RuntimeError("home unavailable")

    monkeypatch.setattr(Path, "home", unavailable_home)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    with pytest.raises(SystemExit) as exception:
        cli.main(["--help"])
    assert exception.value.code == 0
    assert cli.main(["--software", "nginx", "--cache-path", str(tmp_path / "missing.db")]) == 3
    assert "--update" in capsys.readouterr().err
    assert cli.main(["--software", "nginx"]) == 3
    assert "Could not resolve cache path" in capsys.readouterr().err


def test_cache_timestamp_and_literal_no_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "eol.db"
    Database(path).save([SoftwareLifecycle("nginx", "1.0", "unknown")],
                        [HardwareLifecycle("Dell", "PowerEdge", "unknown")])
    timestamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC).timestamp()
    os.utime(path, (timestamp, timestamp))
    assert cli.main(["--cache-path", str(path), "--software", "absent"]) == 0
    output = capsys.readouterr().out
    assert "No software matches found." in output
    assert "2026-01-02T03:04:05+00:00" in output


def test_terminal_output_escapes_control_characters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "eol.db"
    unsafe = "test\x1b[31m\x07\x9b\x7f\n\t"
    Database(path).save([SoftwareLifecycle(unsafe, "1.0", "unknown")],
                        [HardwareLifecycle("Dell", unsafe, "unknown")])
    assert cli.main(["--cache-path", str(path), "--software", "test", "--hardware", "test"]) == 0
    output = capsys.readouterr().out
    assert r"test\x1b[31m\x07\x9b\x7f\x0a\x09" in output
    assert all(char not in output for char in "\x1b\x07\x9b\x7f\t")
    record = logging.LogRecord("test", logging.WARNING, "", 0, "%s", (unsafe,), None)
    assert cli._TerminalFormatter().format(record) == cli._safe_terminal(unsafe)


def test_version_matches_package_metadata() -> None:
    assert cli.APP_VERSION == version("eolchecker")
    assert cli.APP_VERSION in cli.build_parser().description  # type: ignore[operator]


def test_cli_displays_lifecycle_status_and_categories(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "eol.db"
    Database(path).save(
        [SoftwareLifecycle("nginx", "1", "unknown", True), SoftwareLifecycle("nginx", "2", "unknown", False)],
        [HardwareLifecycle("Dell", "A", "custom", None)],
    )
    assert cli.main(["--cache-path", str(path), "--software", "nginx", "--hardware", "Dell"]) == 0
    output = capsys.readouterr().out
    assert "nginx, 1: unknown (EOL: yes)" in output
    assert "nginx, 2: unknown (EOL: no)" in output
    assert "Dell, A: manufacturer support: custom; service life: not provided" in output


def test_cli_incompatible_cache_reports_refresh(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "eol.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE software (name text, version text, eol text)")
        connection.execute("CREATE TABLE hardware (manufacturer text, model text, eol text)")
        connection.execute("INSERT INTO software VALUES ('nginx', '1', 'unknown')")
        connection.execute("INSERT INTO hardware VALUES ('Dell', 'A', 'unknown')")
    connection.close()
    original = path.read_bytes()
    for option, name in (("--software", "nginx"), ("--hardware", "Dell")):
        assert cli.main(["--cache-path", str(path), option, name]) == 3
        captured = capsys.readouterr()
        assert "run --update" in captured.err
        assert "records found" not in captured.out
        assert path.read_bytes() == original
