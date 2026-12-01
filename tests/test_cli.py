from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from importlib.util import find_spec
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
        [HardwareLifecycle("Dell", "A", "custom", None, "Estimated 2015")],
    )
    assert cli.main(["--cache-path", str(path), "--software", "nginx", "--hardware", "Dell"]) == 0
    output = capsys.readouterr().out
    assert "nginx, 1: unknown (EOL: yes)" in output
    assert "nginx, 2: unknown (EOL: no)" in output
    assert "Dell, A: manufacturer support: custom (Estimated 2015); service life: not provided" in output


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


def test_terminal_escape_is_unambiguous() -> None:
    assert cli._safe_terminal("\\x1b\x1b\u202e\u200d\u2028\u2029\U000e0001") == (
        r"\\x1b\x1b\u202e\u200d\u2028\u2029\U000e0001"
    )


def test_cli_restricted_output_encoding(tmp_path: Path) -> None:
    path = tmp_path / "eol.db"
    Database(path).save(
        [SoftwareLifecycle("nginx→中文\u202e", "1", "unknown")],
        [HardwareLifecycle("Dell", "A", "unknown")],
    )
    result = subprocess.run(
        [sys.executable, "-m", "eolchecker.eolchecker", "--cache-path", str(path), "--software", "nginx"],
        cwd=tmp_path, env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"},
        capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert rb"nginx\u2192\u4e2d\u6587\u202e" in result.stdout


def test_cli_single_operational_diagnostic(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "eolchecker.eolchecker", "--cache-path", str(tmp_path / "missing.db"),
         "--software", "nginx"],
        cwd=tmp_path, capture_output=True, check=False,
    )
    assert result.returncode == 3
    assert len(result.stderr.splitlines()) == 1
    assert b"ERROR:" in result.stderr
    assert b"--update" in result.stderr


def test_cli_logging_formatter_in_subprocess(tmp_path: Path) -> None:
    script = (
        "import logging; from eolchecker.eolchecker import configure_logging; "
        "configure_logging(False); logging.warning('source\\n\\u202e\\u200b')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, capture_output=True, check=False,
    )
    assert result.returncode == 0
    assert len(result.stderr.splitlines()) == 1
    assert rb"source\x0a\u202e\u200b" in result.stderr


def test_uninstalled_package_metadata_fallback(tmp_path: Path) -> None:
    spec = find_spec("eolchecker")
    assert spec is not None and spec.origin is not None
    package = tmp_path / "eolchecker"
    package.mkdir()
    (package / "__init__.py").write_bytes(Path(spec.origin).read_bytes())
    result = subprocess.run(
        [sys.executable, "-S", "-c", "import eolchecker; print(eolchecker.__version__)"],
        cwd=tmp_path, capture_output=True, check=False,
        env={**os.environ, "PYTHONPATH": ""},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == b"0+unknown"


def test_custom_warnings_only_for_matching_queries(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "eol.db"
    Database(path).save(
        [SoftwareLifecycle("nginx", "1", "unknown")],
        [HardwareLifecycle("Dell", "A", "custom", "custom", "Estimated 2015", "legacy\u202e"),
         HardwareLifecycle("HP", "B", "custom", None, "unmatched")],
    )
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
    result = subprocess.run(
        [sys.executable, "-m", "eolchecker.eolchecker", "--cache-path", str(path), "--hardware", "Dell"],
        cwd=tmp_path, capture_output=True, check=False,
    )
    assert result.returncode == 0
    assert b"custom (Estimated 2015)" in result.stdout
    assert rb"custom (legacy\u202e)" in result.stdout
    assert result.stderr.count(b"WARNING") == 2
    assert rb"legacy\u202e" in result.stderr
    assert b"unmatched" not in result.stderr
