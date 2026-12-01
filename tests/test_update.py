from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

import eolchecker.tools.database as database_module
from eolchecker.eolchecker import main
from eolchecker.models import HardwareLifecycle, SoftwareLifecycle
from eolchecker.tools import Database, Downloader

SOFTWARE_URL = "https://endoflife.date/api/v1/products/full"
HARDWARE_URLS = tuple(
    f"{Downloader.HARDWARE_EOL_URL}/{manufacturer}" for manufacturer in Downloader.HARDWARE_MANUFACTURERS
)
SOURCE_URLS = (SOFTWARE_URL, *HARDWARE_URLS)
NEW_SOFTWARE = SoftwareLifecycle("nginx", "1.26", "2026-04-23", True)
OLD_SOFTWARE = SoftwareLifecycle("legacy-software", "1.0", "unknown")
OLD_HARDWARE = HardwareLifecycle("legacy-manufacturer", "legacy-model", "unknown")

SOFTWARE_PAYLOAD = {
    "result": [{"name": "nginx", "releases": [{"name": "1.26", "eolFrom": "2026-04-23", "isEol": True}]}]
}


def hardware_record(index: int) -> HardwareLifecycle:
    return HardwareLifecycle("HP", f"ProLiant {index}", end_of_service_life="unknown")


def source_response(url: str, **kwargs: object) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response.url = url
    if url == SOFTWARE_URL:
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps(SOFTWARE_PAYLOAD).encode("utf-8")
    else:
        index = HARDWARE_URLS.index(url)
        response.headers["Content-Type"] = "text/html"
        response._content = f"""
            <table><thead><tr><th></th><th></th><th></th></tr></thead>
            <tbody><tr><td>Manufacturer (Manuf.)</td><td>Model</td>
            <td>End of Service Life (EOSL)</td></tr>
            <tr><td>HP</td><td>ProLiant {index}</td><td>unknown</td></tr></tbody></table>
        """.encode()
    return response


def prepare_cache(path: Path, existing_cache: bool) -> bytes | None:
    if not existing_cache:
        return None
    Database(path).save([OLD_SOFTWARE], [OLD_HARDWARE])
    return path.read_bytes()


def assert_preserved(path: Path, original: bytes | None) -> None:
    if original is None:
        assert not path.exists()
        assert list(path.parent.iterdir()) == []
    else:
        assert path.read_bytes() == original
        database = Database(path)
        assert database.search_software("") == [OLD_SOFTWARE]
        assert database.search_hardware("") == [OLD_HARDWARE]
        assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("existing_cache", [False, True])
def test_update_cache(tmp_path: Path, existing_cache: bool, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "eol.db"
    prepare_cache(path, existing_cache)

    with patch("requests.Session.get", side_effect=source_response) as mock_get:
        result = main(["--update", "--cache-path", str(path)])

    assert result == 0
    captured = capsys.readouterr()
    assert "Updated lifecycle cache:" in captured.out
    assert captured.err == ""
    assert [call.args[0] for call in mock_get.call_args_list] == list(SOURCE_URLS)
    assert path.is_file()
    database = Database(path)
    assert database.search_software("") == [NEW_SOFTWARE]
    assert database.search_hardware("") == [hardware_record(index) for index in range(len(HARDWARE_URLS))]
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("existing_cache", [False, True])
@pytest.mark.parametrize(
    ("failure", "failed_url", "error"),
    [
        ("connection", SOFTWARE_URL, "Could not retrieve source"),
        ("connection", HARDWARE_URLS[0], "Could not retrieve source"),
        ("connection", HARDWARE_URLS[-1], "Could not retrieve source"),
        ("software_schema", SOFTWARE_URL, "does not contain a product result list"),
        ("software_json", SOFTWARE_URL, "returned invalid JSON"),
        ("software_status", SOFTWARE_URL, "contains an invalid release"),
        ("hardware_schema", HARDWARE_URLS[0], "contains no recognized data rows"),
        ("hardware_schema", HARDWARE_URLS[-1], "contains no recognized data rows"),
    ],
)
def test_source_failure_preserves_cache(
    tmp_path: Path,
    existing_cache: bool,
    failure: str,
    failed_url: str,
    error: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "eol.db"
    original = prepare_cache(path, existing_cache)

    def fake_get(url: str, **kwargs: object) -> requests.Response:
        if url == failed_url and failure == "connection":
            raise requests.ConnectionError("Simulated source failure")
        response = source_response(url, **kwargs)
        if url == failed_url:
            if failure == "software_schema":
                response._content = b"{}"
            elif failure == "software_json":
                response._content = b"{"
            elif failure == "software_status":
                response._content = json.dumps({"result": [{"name": "nginx", "releases": [
                    {"name": "1", "eolFrom": None, "isEol": "false"}
                ]}]}).encode()
            elif failure == "hardware_schema":
                response._content = b"<table><tr><td>Unrecognised schema</td></tr></table>"
        return response

    with patch("requests.Session.get", side_effect=fake_get) as mock_get:
        result = main(["--update", "--cache-path", str(path)])

    assert result == 3
    captured = capsys.readouterr()
    assert error in captured.err
    assert "Updated lifecycle cache:" not in captured.out
    assert [call.args[0] for call in mock_get.call_args_list] == list(
        SOURCE_URLS[: SOURCE_URLS.index(failed_url) + 1]
    )
    assert_preserved(path, original)


@pytest.mark.parametrize("existing_cache", [False, True])
@pytest.mark.parametrize("failure", ["allocation", "generation", "replacement"])
def test_storage_failure_preserves_cache(
    tmp_path: Path,
    existing_cache: bool,
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "eol.db"
    original = prepare_cache(path, existing_cache)
    temporary_paths: list[Path] = []

    def fail_generation(
        temporary_path: Path, software_records: object, hardware_records: object
    ) -> None:
        assert temporary_path.parent == path.parent
        temporary_paths.append(temporary_path)
        temporary_path.write_bytes(b"partial generation")
        raise sqlite3.OperationalError("simulated generation failure")

    def fail_replacement(source: Path, destination: Path) -> None:
        assert destination == path
        assert source.parent == path.parent
        temporary_paths.append(source)
        assert Database(source).search_software("") == [NEW_SOFTWARE]
        assert Database(source).search_hardware("") == [
            hardware_record(index) for index in range(len(HARDWARE_URLS))
        ]
        raise OSError("simulated replacement failure")

    def fail_allocation(**_: object) -> tuple[int, str]:
        raise OSError("simulated allocation failure")

    if failure == "allocation":
        monkeypatch.setattr(database_module.tempfile, "mkstemp", fail_allocation)
    elif failure == "generation":
        monkeypatch.setattr(Database, "_build_generation", staticmethod(fail_generation))
    else:
        monkeypatch.setattr(database_module.os, "replace", fail_replacement)

    with patch("requests.Session.get", side_effect=source_response) as mock_get:
        result = main(["--update", "--cache-path", str(path)])

    assert result == 3
    captured = capsys.readouterr()
    assert f"simulated {failure} failure" in captured.err
    assert "Updated lifecycle cache:" not in captured.out
    assert [call.args[0] for call in mock_get.call_args_list] == list(SOURCE_URLS)
    if failure == "allocation":
        assert not temporary_paths
    else:
        assert len(temporary_paths) == 1
        assert not temporary_paths[0].exists()
    assert_preserved(path, original)


def test_invalid_cache_parent_returns_operational_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    parent = tmp_path / "not-a-directory"
    parent.write_text("existing file", encoding="utf-8")
    with patch("requests.Session.get", side_effect=source_response):
        assert main(["--update", "--cache-path", str(parent / "eol.db")]) == 3
    assert "Could not safely replace cache" in capsys.readouterr().err
    assert parent.read_text(encoding="utf-8") == "existing file"
