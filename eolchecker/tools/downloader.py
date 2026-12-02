from __future__ import annotations

import codecs
import json
import logging
from collections.abc import Mapping
from email.message import Message
from html.parser import HTMLParser
from typing import Any, Final, Self
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .. import __version__
from ..models import HardwareLifecycle, SoftwareLifecycle

logger = logging.getLogger(__name__)


class SourceError(RuntimeError):
    """Raised when an upstream source cannot provide a validated dataset."""


def _declared_charset(content_type: str) -> str | None:
    message = Message()
    message["Content-Type"] = content_type
    return message.get_content_charset()


class _CharsetParser(HTMLParser):
    """Read an explicit HTML charset declaration from the document prefix."""

    def __init__(self) -> None:
        super().__init__()
        self.charset: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta" or self.charset:
            return
        attributes = dict(attrs)
        self.charset = attributes.get("charset")
        if not self.charset and (attributes.get("http-equiv") or "").casefold() == "content-type":
            self.charset = _declared_charset(attributes.get("content") or "")


class _TableState:
    def __init__(self) -> None:
        self.headers: list[list[str]] = []
        self.spanning = False
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: str | None = None
        self.parts: list[str] = []
        self.section: str | None = None

    def flush_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.row.append(" ".join("".join(self.parts).split()))
        self.cell = None
        self.parts.clear()

    def flush_row(self) -> None:
        self.flush_cell()
        if self.row:
            if self.spanning:
                logger.debug("Skipping unsupported spanning hardware row")
            elif self.section == "thead":
                self.headers.append(self.row)
            else:
                self.rows.append(self.row)
        self.row = None
        self.spanning = False


class _TableParser(HTMLParser):
    """Extract tables independently, including nested tables, without duplicating rows."""

    _SECTIONS = frozenset({"thead", "tbody", "tfoot"})
    _TEXT_BREAKS = frozenset({"br", "div", "p", "li", "ul", "ol", "hr"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[tuple[list[list[str]], list[list[str]]]] = []
        self._stack: list[_TableState] = []
        self._ignored: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "template"}:
            self._ignored.append(tag)
            return
        if self._ignored:
            return
        if tag == "table":
            self.handle_data(" ")
            self._stack.append(_TableState())
            return
        if not self._stack:
            return
        state = self._stack[-1]
        if tag in self._SECTIONS:
            state.flush_row()
            state.section = tag
        elif tag == "tr":
            state.flush_row()
            state.row = []
        elif tag in {"th", "td"} and state.row is not None:
            state.flush_cell()
            state.cell = tag
            colspan = dict(attrs).get("colspan")
            if colspan is not None and colspan.strip() != "1":
                state.spanning = True
        elif tag in self._TEXT_BREAKS:
            self.handle_data(" ")

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
            return
        if not self._stack:
            return
        state = self._stack[-1]
        if tag == state.cell:
            state.flush_cell()
        elif tag == "tr":
            state.flush_row()
        elif tag in self._SECTIONS and tag == state.section:
            state.flush_row()
            state.section = None
        elif tag == "table":
            self._flush_table()
            self.handle_data(" ")
        elif tag in self._TEXT_BREAKS:
            self.handle_data(" ")

    def handle_data(self, data: str) -> None:
        if self._stack and not self._ignored:
            state = self._stack[-1]
            if state.cell is not None:
                state.parts.append(data)

    def _flush_table(self) -> None:
        state = self._stack.pop()
        state.flush_row()
        self.tables.append((state.headers, state.rows))

    def close(self) -> None:
        super().close()
        while self._stack:
            self._flush_table()
        self._ignored.clear()


class Downloader:
    """Retrieve and validate lifecycle records from their upstream sources."""

    SOFTWARE_EOL_API: Final[str] = "https://endoflife.date/api/v1"
    HARDWARE_EOL_URL: Final[str] = "https://www.hardwarewartung.com/en"
    HARDWARE_MANUFACTURERS: Final[tuple[str, ...]] = (
        "hp-end-of-life-en",
        "ibm-end-of-life-en",
        "dell-end-of-life-en",
        "fujitsu-end-of-life-en",
        "netapp-end-of-life-en",
        "emc-end-of-life-en",
        "cisco-end-of-life-en",
        "sun-end-of-life-en",
        "hitachi-end-of-life-en",
    )
    _REQUIRED_HARDWARE_COLUMNS: Final[frozenset[str]] = frozenset({"manufacturer", "model"})

    _HARDWARE_EOL_COLUMNS = frozenset({
        "end_of_manufacturer_support",
        "end_of_service_life",
    })

    def __init__(
        self,
        session: requests.Session | None = None,
        timeout: tuple[float, float] = (5.0, 30.0),
    ) -> None:
        self._session = session or self._new_session()
        self._owns_session = session is None
        self._timeout = timeout

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_session:
            self._session.close()

    def get_eol_software(self) -> list[SoftwareLifecycle]:
        """Retrieve all release cycles from the endoflife.date v1 full-product feed."""
        payload = self._get_json(f"{self.SOFTWARE_EOL_API}/products/full")
        products = payload.get("result")
        if not isinstance(products, list):
            raise SourceError("Software source response does not contain a product result list")

        records: list[SoftwareLifecycle] = []
        for product in products:
            if not isinstance(product, Mapping):
                raise SourceError("Software source contains a non-object product")
            product_name = product.get("name")
            releases = product.get("releases")
            if not isinstance(product_name, str) or not product_name.strip():
                raise SourceError("Software source contains a product without a name")
            if not isinstance(releases, list):
                raise SourceError(f"Software source product {product_name!r} has no release list")
            for release in releases:
                if not isinstance(release, Mapping):
                    raise SourceError(f"Software source product {product_name!r} has an invalid release")
                try:
                    records.append(SoftwareLifecycle.from_v1_release(product_name, release))
                except ValueError as exception:
                    raise SourceError(
                        f"Software source product {product_name!r} contains an invalid release"
                    ) from exception

        if not records:
            raise SourceError("Software source returned no lifecycle records")
        logger.info("Retrieved %s software lifecycle records", len(records))
        return records

    def get_eol_hardware(self) -> list[HardwareLifecycle]:
        """Retrieve lifecycle records from all configured hardware source pages."""
        records: list[HardwareLifecycle] = []
        for manufacturer_path in self.HARDWARE_MANUFACTURERS:
            url = f"{self.HARDWARE_EOL_URL}/{manufacturer_path}"
            response = self._get_response(url)
            charset = _declared_charset(response.headers.get("Content-Type", ""))
            page_records = self._parse_hardware_page(response.content, url, charset)
            if not page_records:
                raise SourceError(f"Hardware source {url} returned no valid lifecycle records")
            records.extend(page_records)

        if not records:
            raise SourceError("Hardware source returned no lifecycle records")
        logger.info("Retrieved %s hardware lifecycle records", len(records))
        return records

    def html_to_json(self, content: bytes, indent: int | None = None) -> str:
        """Return validated, normalized hardware rows as JSON for compatibility."""
        rows = self._extract_hardware_rows(content, "provided HTML")
        return json.dumps(rows, indent=indent)

    def _get_json(self, url: str) -> Mapping[str, Any]:
        response = self._get_response(url)
        content_type = response.headers.get("Content-Type", "")
        if "json" not in content_type.casefold():
            raise SourceError(f"Source {url} returned unexpected content type {content_type!r}")
        try:
            payload = response.json()
        except ValueError as exception:
            raise SourceError(f"Source {url} returned invalid JSON") from exception
        if not isinstance(payload, Mapping):
            raise SourceError(f"Source {url} returned a non-object JSON document")
        return payload

    def _get_response(self, url: str) -> requests.Response:
        try:
            response = self._session.get(url, timeout=self._timeout, hooks={"response": [self._require_https_redirect]})
            response.raise_for_status()
            return response
        except requests.RequestException as exception:
            raise SourceError(f"Could not retrieve source {url}: {exception}") from exception

    @staticmethod
    def _require_https_redirect(response: requests.Response, **_: Any) -> None:
        # Requests invokes response hooks before following each redirect.
        if response.is_redirect:
            try:
                scheme = urlsplit(response.headers["Location"].lstrip()).scheme
            except ValueError as exception:
                response.close()
                raise SourceError(f"Source {response.url} returned an invalid redirect URL") from exception
            if scheme and scheme != "https":
                response.close()
                raise SourceError(f"Source {response.url} attempted a redirect to a non-HTTPS URL")

    def _parse_hardware_page(
        self, content: bytes, source: str, charset: str | None = None,
    ) -> list[HardwareLifecycle]:
        rows = self._extract_hardware_rows(content, source, charset)
        records: list[HardwareLifecycle] = []
        for row in rows:
            try:
                records.append(HardwareLifecycle.from_dict(row, source))
            except ValueError as exception:
                logger.warning("Skipping invalid hardware row from %s: %s", source, exception)
        return records

    @staticmethod
    def _decode_hardware_html(content: bytes, source: str, charset: str | None) -> str:
        # A UTF-8 BOM takes precedence over declarations. Do not treat the
        # implicit HTTP text/* default as an explicit charset.
        if content.startswith(b"\xef\xbb\xbf"):
            charset = "utf-8-sig"
        try:
            if not charset:
                declaration = _CharsetParser()
                declaration.feed(content[:1024].decode("latin-1"))
                declaration.close()
                charset = declaration.charset
                if charset and codecs.lookup(charset).name in {"utf-16", "utf-16-le", "utf-16-be"}:
                    # An ASCII-compatible HTML meta declaration cannot select UTF-16.
                    charset = "utf-8"
            if charset:
                return content.decode(charset)
            try:
                return content.decode("utf-8-sig")
            except UnicodeDecodeError:
                response = requests.Response()
                response._content = content
                return content.decode(response.apparent_encoding or "cp1252")
        except (UnicodeError, LookupError) as exception:
            raise SourceError(f"Could not decode hardware source {source}: {exception}") from exception

    def _extract_hardware_rows(
        self, content: bytes, source: str, charset: str | None = None,
    ) -> list[dict[str, str]]:
        parser = _TableParser()
        decoded = self._decode_hardware_html(content, source, charset)
        parser.feed(decoded)
        parser.close()
        rows: list[dict[str, str]] = []
        tables = parser.tables
        if not tables:
            raise SourceError(f"Hardware source {source} contains no tables")
        logger.debug("Source: %s", source)
        logger.debug("Extracted tables: %d", len(tables))

        for table_index, (header_rows, table_rows) in enumerate(tables, start=1):
            headers: list[str | None] = []
            for raw_headers in header_rows:
                candidate = [self._normalize_hardware_header(header) for header in raw_headers]
                if self._valid_hardware_schema(candidate):
                    headers = candidate
                    break
            logger.debug("Processing table %d", table_index)
            logger.debug("Extracted rows: %d", len(table_rows))

            # Some sources render empty TH elements and put actual headers in
            # the first TD row. Promote that row only after schema validation.
            if not self._valid_hardware_schema(headers) and table_rows:
                candidate = [self._normalize_hardware_header(cell) for cell in table_rows[0]]
                if self._valid_hardware_schema(candidate):
                    logger.debug("Table %d: using first row as headers: %r", table_index, table_rows[0])
                    headers = candidate
                    table_rows = table_rows[1:]

            if not self._valid_hardware_schema(headers):
                logger.debug("Rejected table %d: invalid hardware schema: %r", table_index, headers)
                continue

            logger.debug("Effective headers: %r", headers)

            accepted_rows = 0

            for row_index, cells in enumerate(table_rows, start=1):
                if len(cells) != len(headers):
                    logger.warning(
                        "Skipping malformed hardware row from %s: table %d, row %d, expected %d cells, received %d",
                        source,
                        table_index,
                        row_index,
                        len(headers),
                        len(cells),
                    )
                    logger.debug("Rejected row content: %r", cells)
                    continue

                # Repeated header rows can appear inside the table body.
                if [self._normalize_hardware_header(cell) for cell in cells] == headers:
                    logger.debug("Skipping repeated header in table %d, row %d", table_index, row_index)
                    continue

                values = {
                    header: cell for header, cell in zip(headers, cells, strict=True) if header is not None
                }

                blank = [column for column in self._REQUIRED_HARDWARE_COLUMNS if not values[column]]

                if blank:
                    logger.warning(
                        "Skipping hardware row from %s: table %d, row %d, blank required columns %r",
                        source,
                        table_index,
                        row_index,
                        blank,
                    )
                    logger.debug("Rejected row content: %r", values)
                    continue

                rows.append(values)
                accepted_rows += 1

            logger.debug(
                "Table %d: accepted %d of %d rows",
                table_index,
                accepted_rows,
                len(table_rows),
            )

        logger.debug("Total accepted hardware rows from %s: %d", source, len(rows))

        if not rows:
            raise SourceError(f"Hardware source {source} contains no recognized data rows")

        return rows

    @classmethod
    def _valid_hardware_schema(cls, headers: list[str | None]) -> bool:
        recognized = [header for header in headers if header is not None]
        return (
            cls._REQUIRED_HARDWARE_COLUMNS.issubset(recognized)
            and not cls._HARDWARE_EOL_COLUMNS.isdisjoint(recognized)
            and len(set(recognized)) == len(recognized)
        )

    @staticmethod
    def _normalize_hardware_header(value: str) -> str | None:
        normalized = " ".join(value.casefold().split())
        aliases = {
            "manuf.": "manufacturer",
            "manufacturer": "manufacturer",
            "manufacturer (manuf.)": "manufacturer",
            "end of service life (eosl)": "end_of_service_life",
            "model": "model",
            "end of manufacturer support (some dates may be estimated)": "end_of_manufacturer_support",
            "end-of-service-life": "end_of_service_life",
        }
        return aliases.get(normalized)

    @staticmethod
    def _new_session() -> requests.Session:
        retry = Retry(
            total=3,
            connect=3,
            read=3,
            status=3,
            allowed_methods=frozenset({"GET"}),
            status_forcelist=(429, 500, 502, 503, 504),
            backoff_factor=0.5,
            respect_retry_after_header=True,
            retry_after_max=30,
            raise_on_status=False,
        )
        session = requests.Session()
        session.headers.update({"User-Agent": f"eolchecker/{__version__}"})
        session.mount("https://", HTTPAdapter(max_retries=retry))
        return session
