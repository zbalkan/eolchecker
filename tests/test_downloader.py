from __future__ import annotations

import json
from importlib.metadata import version
from typing import Any
from unittest.mock import patch

import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3.response import HTTPResponse

from eolchecker.models import HardwareLifecycle, SoftwareLifecycle
from eolchecker.tools.downloader import Downloader, SourceError


class FakeResponse:
    def __init__(self, payload: object, content_type: str = "application/json") -> None:
        self._payload = payload
        self.headers = {"Content-Type": content_type}
        self.content = b"unused"

    def json(self) -> object:
        return self._payload

    def raise_for_status(self) -> None:
        return None


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.urls: list[str] = []

    def get(self, url: str, timeout: tuple[float, float], **kwargs: object) -> FakeResponse:
        self.urls.append(url)
        return self.response


def test_software_download_maps_v1_product_releases() -> None:
    session = FakeSession(
        FakeResponse(
            {
                "schema_version": "1.2.1",
                "result": [
                    {
                        "name": "nginx",
                        "releases": [
                            {"name": "1.26", "eolFrom": "2026-04-23", "isEol": True},
                            {"name": "1.25", "eolFrom": None, "isEol": False},
                        ],
                    }
                ],
            }
        )
    )
    downloader = Downloader(session=session)  # type: ignore[arg-type]

    records = downloader.get_eol_software()

    assert session.urls == ["https://endoflife.date/api/v1/products/full"]
    assert records == [
        SoftwareLifecycle(name="nginx", version="1.26", eol="2026-04-23", is_eol=True),
        SoftwareLifecycle(name="nginx", version="1.25", eol="unknown", is_eol=False),
    ]


def test_software_download_rejects_non_json_responses() -> None:
    downloader = Downloader(session=FakeSession(FakeResponse({}, "text/html")))  # type: ignore[arg-type]

    with pytest.raises(SourceError, match="unexpected content type"):
        downloader.get_eol_software()


def test_hardware_parser_skips_short_and_invalid_rows() -> None:
    html = b"""
        <table>
          <thead><tr>
            <th>Manuf.</th><th>Model</th>
            <th>End of manufacturer support (some dates may be estimated)</th>
          </tr></thead>
          <tbody>
            <tr><td>Dell</td><td>PowerEdge R740</td><td>2030-01-01</td></tr>
            <tr><td>Dell</td><td>short row</td></tr>
            <tr><td>Dell</td><td></td><td>2030-01-01</td></tr>
          </tbody>
        </table>
    """
    downloader = Downloader(session=FakeSession(FakeResponse({})))  # type: ignore[arg-type]

    records = downloader._parse_hardware_page(html, "fixture")
    serialized = json.loads(downloader.html_to_json(html))

    assert records == [
        HardwareLifecycle(manufacturer="Dell", model="PowerEdge R740", end_of_manufacturer_support="2030-01-01")
    ]
    assert serialized == [
        {
            "manufacturer": "Dell",
            "model": "PowerEdge R740",
            "end_of_manufacturer_support": "2030-01-01",
        }
    ]


def test_software_download_rejects_products_without_releases() -> None:
    payload: dict[str, Any] = {"result": [{"name": "nginx", "releases": "not-a-list"}]}
    downloader = Downloader(session=FakeSession(FakeResponse(payload)))  # type: ignore[arg-type]

    with pytest.raises(SourceError, match="no release list"):
        downloader.get_eol_software()


def test_hardware_parser_nested_markup_and_entities() -> None:
    html = b"""
        <table><thead><tr><th>Manuf.</th><th>Model</th><th>End-of-service-life</th></tr></thead>
        <tbody><tr><td><a>Dell &amp; EMC</a></td><td>PowerEdge <b>R740</b></td>
        <td>2030-01-01</td></tr></tbody></table>
    """
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell & EMC", "model": "PowerEdge R740", "end_of_service_life": "2030-01-01"}
        ]


def test_hardware_parser_rejects_duplicate_headers() -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>Model</th>"
        b"<th>End-of-service-life</th></tr></thead>"
        b"<tr><td>Dell</td><td>A</td><td>B</td><td>unknown</td></tr></table>"
    )
    with Downloader() as downloader, pytest.raises(SourceError, match="no recognized data rows"):
        downloader.html_to_json(html)


@pytest.mark.parametrize("ending", [b"</table>", b""])
def test_hardware_parser_implicit_row_and_table_end(ending: bytes) -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        b"<tr><td>Dell</td><td>A</td><td>unknown</td><tr><td>Dell</td><td>B</td><td>unknown</td>" + ending
    )
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell", "model": "A", "end_of_service_life": "unknown"},
            {"manufacturer": "Dell", "model": "B", "end_of_service_life": "unknown"},
        ]


def test_hardware_parser_nested_table_and_first_header() -> None:
    html = (
        b"<table><tr><td><table><thead><tr><th>Manufacturer (Manuf.)</th><th>Model</th>"
        b"<th>End of Service Life (EOSL)</th></tr></thead>"
        b"<thead><tr><th>Ignored</th></tr></thead><tr><td>HP</td><td>A</td><td>unknown</td></tr>"
        b"</table></td></tr></table>"
    )
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "HP", "model": "A", "end_of_service_life": "unknown"}
        ]


def test_hardware_parser_non_utf8() -> None:
    html = (
        "<meta charset='iso-8859-1'><table><thead><tr><th>Manufacturer</th><th>Model</th>"
        "<th>End-of-service-life</th></tr></thead>"
        "<tr><td>Dell</td><td>Café</td><td>unknown</td></tr></table>"
    ).encode("iso-8859-1")
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell", "model": "Café", "end_of_service_life": "unknown"}
        ]


def test_hardware_parser_ignores_unknown_columns_without_shifting_values() -> None:
    html = b"""
        <table><thead><tr><th></th><th>Manufacturer</th><th>HW24 Support Till (minimum)</th>
        <th>Model</th><th>End of Service Life (EOSL)</th><th></th></tr></thead>
        <tr><td>offer</td><td>HP</td><td>2040</td><td>A</td><td>2030</td><td>link</td></tr>
        <tr><td>offer</td><td>HP</td><td>A</td><td>2030</td><td>link</td></tr></table>
    """
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "HP", "model": "A", "end_of_service_life": "2030"}
        ]


def test_hardware_parser_rejects_missing_eol_column() -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th></tr></thead>"
        b"<tr><td>Dell</td><td>A</td></tr></table>"
    )
    with Downloader() as downloader, pytest.raises(SourceError, match="no recognized data rows"):
        downloader.html_to_json(html)


def test_hardware_parser_promotes_valid_first_data_row() -> None:
    html = b"""
        <table><thead><tr><th></th><th></th><th></th><th></th></tr></thead>
        <tbody><tr><td>Manufacturer (Manuf.)</td><td>Model</td>
        <td>End of Service Life (EOSL)</td><td>HW24 Support Till (minimum)</td></tr>
        <tr><td>HP</td><td>ProLiant</td><td>unknown</td><td>+7 years</td></tr></tbody></table>
    """
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "HP", "model": "ProLiant", "end_of_service_life": "unknown"}
        ]


def test_retry_after_is_bounded_and_version_is_current() -> None:
    with Downloader() as downloader:
        adapter = downloader._session.get_adapter("https://example.test")
        assert isinstance(adapter, HTTPAdapter)
        retry = adapter.max_retries
        assert retry.get_retry_after(HTTPResponse(headers={"Retry-After": "86400"})) == 30
        assert retry.get_retry_after(HTTPResponse(headers={"Retry-After": "5"})) == 5
        assert downloader._session.headers["User-Agent"] == f"eolchecker/{version('eolchecker')}"


@pytest.mark.parametrize(
    "redirect_chain",
    [
        ("http://example.test/plain",),
        ("HTTP://example.test/plain",),
        ("https://other.example.test/next", "http://example.test/plain"),
    ],
)
def test_redirect_downgrade_blocked_before_request(redirect_chain: tuple[str, ...]) -> None:
    urls: list[str] = []

    def send(request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
        assert request.url is not None
        urls.append(request.url)
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = 302
        response.headers["Location"] = redirect_chain[len(urls) - 1]
        response._content = b""
        assert response.content == b""
        return response

    with Downloader() as downloader, patch.object(HTTPAdapter, "send", side_effect=send):
        with pytest.raises(SourceError, match="non-HTTPS") as exception:
            downloader._get_response("https://example.test/start")
        assert urls[-1] in str(exception.value)
    assert urls == ["https://example.test/start", *redirect_chain[:-1]]


@pytest.mark.parametrize("final_location", ["https://other.example.test/final", "/final", "//other.example.test/final"])
def test_https_redirect_preserved(final_location: str) -> None:
    urls: list[str] = []

    def send(request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
        assert request.url is not None
        urls.append(request.url)
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = 302 if len(urls) == 1 else 200
        if response.status_code == 302:
            response.headers["Location"] = final_location
        response._content = b""
        assert response.content == b""
        return response

    with Downloader() as downloader, patch.object(HTTPAdapter, "send", side_effect=send):
        assert downloader._get_response("https://example.test/start").status_code == 200
    assert len(urls) == 2
    assert all(url.startswith("https://") for url in urls)


@pytest.mark.parametrize(
    "html",
    [
        b"<table><thead><tr><th>Manufacturer<th>Model<th>End-of-service-life</thead>"
        b"<tbody><tr><td>Dell<td>A<td>unknown<tr><td>Dell<td>B<td>unknown</tbody></table>",
        b"<table><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr>"
        b"<tr><th>Dell</th><td>A</td><td>unknown</td></tr>"
        b"<tr><th>Dell</th><td>B</td><td>unknown</td></tr></table>",
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        b"<tbody><tr><th>Dell</th><td>A</td><td>unknown</td></tr>"
        b"<tr><td>Dell</td><th>B</th><td>unknown</td></tr></tbody></table>",
    ],
    ids=["implicit-cells", "outside-thead", "body-th"],
)
def test_hardware_parser_row_boundaries(html: bytes) -> None:
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell", "model": "A", "end_of_service_life": "unknown"},
            {"manufacturer": "Dell", "model": "B", "end_of_service_life": "unknown"},
        ]


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ("Power<b>Edge</b>", "PowerEdge"),
        ("Power<!-- comment -->Edge", "PowerEdge"),
        ("Power<b> </b>Edge", "Power Edge"),
        ("Power<br>Edge", "Power Edge"),
        ("Power<div>Edge</div>R740", "Power Edge R740"),
        ("Power<b>Edge</b>   R740", "PowerEdge R740"),
    ],
)
def test_hardware_parser_inline_text(markup: str, expected: str) -> None:
    html = (
        "<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        f"<tr><td>Dell</td><td>{markup}</td><td>unknown</td></tr></table>"
    ).encode()
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html))[0]["model"] == expected


def test_hardware_parser_explicit_http_charset() -> None:
    response = FakeResponse({}, "text/html; charset=windows-1252")
    response.content = (
        "<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        "<tr><td>Dell</td><td>Model Ã©</td><td>unknown</td></tr></table>"
    ).encode("cp1252")
    with Downloader(session=FakeSession(response)) as downloader:  # type: ignore[arg-type]
        assert all(record.model == "Model Ã©" for record in downloader.get_eol_hardware())


def test_hardware_parser_explicit_meta_charset() -> None:
    html = (
        "<meta charset='windows-1252'><table><thead><tr><th>Manufacturer</th><th>Model</th>"
        "<th>End-of-service-life</th></tr></thead>"
        "<tr><td>Dell</td><td>Model Ã©</td><td>unknown</td></tr></table>"
    ).encode("cp1252")
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html))[0]["model"] == "Model Ã©"


def test_hardware_parser_implicit_section_and_eof() -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer<th>Model<th>End-of-service-life"
        b"<tbody><tr><td>Dell<td>A<td>unknown"
    )
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell", "model": "A", "end_of_service_life": "unknown"}
        ]


@pytest.mark.parametrize(
    ("prefix", "encoding", "charset", "expected"),
    [
        ("<meta charset='windows-1252'>", "utf-8-sig", "windows-1252", "Model é"),
        ("<meta charset='utf-8'>", "cp1252", "windows-1252", "Model Ã©"),
        ("<meta http-equiv='Content-Type' content='text/html; charset=windows-1252'>",
         "cp1252", None, "Model Ã©"),
        ("", "utf-8", None, "Model é"),
    ],
)
def test_hardware_parser_charset_precedence(
    prefix: str, encoding: str, charset: str | None, expected: str,
) -> None:
    html = (
        prefix + "<table><thead><tr><th>Manufacturer</th><th>Model</th>"
        "<th>End-of-service-life</th></tr></thead>"
        f"<tr><td>Dell</td><td>{expected}</td><td>unknown</td></tr></table>"
    ).encode(encoding)
    with Downloader() as downloader:
        assert downloader._extract_hardware_rows(html, "fixture", charset)[0]["model"] == expected


def test_hardware_parser_invalid_declared_charset() -> None:
    with Downloader() as downloader, pytest.raises(SourceError, match="Could not decode hardware source fixture"):
        downloader._extract_hardware_rows(b"<table></table>", "fixture", "not-a-real-charset")


def test_hardware_parser_nested_table_preserves_outer_text() -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        b"<tr><td>Dell</td><td>Power<table><tr><td>unrelated</td></tr></table>Edge</td>"
        b"<td>unknown</td></tr></table>"
    )
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell", "model": "Power Edge", "end_of_service_life": "unknown"}
        ]


def test_hardware_parser_skips_repeated_body_headers() -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th>"
        b"<th>Offer</th></tr></thead>"
        b"<tbody><tr><th>Manuf.</th><th>Model</th><th>End of Service Life (EOSL)</th><th></th></tr>"
        b"<tr><td>Dell</td><td>Model</td><td>unknown</td><td>link</td></tr>"
        b"<tr><td>Manufacturer</td><td>Model</td><td>End-of-service-life</td><td>Offer</td></tr>"
        b"<tr><th>Dell</th><td>A</td><td>unknown</td><td>link</td></tr></tbody></table>"
    )
    with Downloader() as downloader:
        assert json.loads(downloader.html_to_json(html)) == [
            {"manufacturer": "Dell", "model": "Model", "end_of_service_life": "unknown"},
            {"manufacturer": "Dell", "model": "A", "end_of_service_life": "unknown"},
        ]


def test_hardware_custom_values_preserved_without_warning(caplog: pytest.LogCaptureFixture) -> None:
    url = "https://example.test/vendor"
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        b"<tr><td>Dell</td><td>A</td><td>Best Effort until 01.12.2028</td></tr></table>"
    )
    with Downloader() as downloader:
        records = downloader._parse_hardware_page(html, url)
    assert records == [HardwareLifecycle("Dell", "A", end_of_service_life="custom",
                                        service_life_custom="Best Effort until 01.12.2028")]
    assert not caplog.records


@pytest.mark.parametrize("heading", [b"<th>Product family</th>", b"<th colspan='3'>Product family</th>"])
def test_hardware_parser_selects_valid_header(heading: bytes) -> None:
    html = (
        b"<table><thead><tr>" + heading + b"</tr>"
        b"<tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        b"<tr><td>Dell</td><td>A</td><td>unknown</td></tr></table>"
    )
    with Downloader() as downloader:
        assert downloader._parse_hardware_page(html, "fixture") == [
            HardwareLifecycle("Dell", "A", end_of_service_life="unknown")
        ]


def test_hardware_parser_skips_spanning_body_row() -> None:
    html = (
        b"<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        b"<tr><td colspan='2'>Group</td><td>A</td><td>unknown</td></tr>"
        b"<tr><td>Dell</td><td>B</td><td>unknown</td></tr></table>"
    )
    with Downloader() as downloader:
        assert downloader._parse_hardware_page(html, "fixture") == [
            HardwareLifecycle("Dell", "B", end_of_service_life="unknown")
        ]


def test_hardware_parser_rejects_spanning_header() -> None:
    html = (
        b"<table><thead><tr><th colspan='2'>Manufacturer</th><th>Model</th>"
        b"<th>End-of-service-life</th></tr></thead>"
        b"<tr><td>Dell</td><td>A</td><td>unknown</td></tr></table>"
    )
    with Downloader() as downloader, pytest.raises(SourceError, match="no recognized data rows"):
        downloader._parse_hardware_page(html, "fixture")


@pytest.mark.parametrize("charset", ["utf-16", "utf-16le", "utf-16be"])
def test_hardware_parser_utf16_meta_in_utf8_document(charset: str) -> None:
    html = (
        f"<meta charset='{charset}'><table><thead><tr><th>Manufacturer</th><th>Model</th>"
        "<th>End-of-service-life</th></tr></thead>"
        "<tr><td>Dell</td><td>Café</td><td>unknown</td></tr></table>"
    ).encode()
    with Downloader() as downloader:
        assert downloader._parse_hardware_page(html, "fixture")[0].model == "Café"


@pytest.mark.parametrize("charset", ["base64_codec", "hex_codec", "utf-16"])
def test_hardware_parser_invalid_encoding_is_source_error(charset: str) -> None:
    with Downloader() as downloader, pytest.raises(SourceError, match="Could not decode hardware source fixture"):
        downloader._decode_hardware_html(b"<table>", "fixture", charset)


def test_hardware_parser_mismatched_utf16_rejects_non_html() -> None:
    with Downloader() as downloader, pytest.raises(SourceError, match="contains no tables"):
        downloader._parse_hardware_page(b"<table>x", "fixture", "utf-16")


def test_hardware_parser_explicit_utf16() -> None:
    html = (
        "<table><thead><tr><th>Manufacturer</th><th>Model</th><th>End-of-service-life</th></tr></thead>"
        "<tr><td>Dell</td><td>Café</td><td>unknown</td></tr></table>"
    ).encode("utf-16")
    with Downloader() as downloader:
        assert downloader._parse_hardware_page(html, "fixture", "utf-16")[0].model == "Café"
