from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from eolchecker import __version__
from eolchecker.tools import CacheError, Database, Downloader, SourceError

APP_NAME = "eolchecker"
APP_VERSION = __version__
logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} {APP_VERSION}: query cached software and hardware lifecycle data."
    )
    parser.add_argument("--software", metavar="NAME", help="Search software lifecycle records by product name")
    parser.add_argument("--hardware", metavar="NAME", help="Search hardware lifecycle records by manufacturer or model")
    parser.add_argument(
        "-u",
        "--update",
        action="store_true",
        help="Fetch, validate, and atomically replace the local lifecycle cache before querying",
    )
    parser.add_argument(
        "--cache-path",
        type=Path,
        help=(
            "Path to the local SQLite cache "
            "(default: $XDG_CACHE_HOME/eolchecker/eol.db or ~/.cache/eolchecker/eol.db)"
        ),
    )
    parser.add_argument("--verbose", action="store_true", help="Enable diagnostic logging")
    return parser


def default_cache_path() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME")
    if cache_home and Path(cache_home).is_absolute():
        return Path(cache_home) / APP_NAME / "eol.db"
    return Path.home() / ".cache" / APP_NAME / "eol.db"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.update and args.software is None and args.hardware is None:
        parser.print_help()
        return 0

    for option in ("software", "hardware"):
        value = getattr(args, option)
        if value is not None and not value.strip():
            parser.error(f"--{option} requires a non-blank search term")

    configure_logging(args.verbose)

    try:
        try:
            cache_path = args.cache_path if args.cache_path is not None else default_cache_path()
            database = Database(cache_path)
        except (OSError, RuntimeError) as exception:
            raise CacheError(f"Could not resolve cache path: {exception}") from exception
        if args.update:
            print("Updating the lifecycle cache. This may take a moment.")
            with Downloader() as downloader:
                database.save(
                    software_list=downloader.get_eol_software(),
                    hardware_list=downloader.get_eol_hardware(),
                )
            print(_safe_terminal(f"Updated lifecycle cache: {cache_path}"))

        if args.software is not None:
            _print_software_results(database.search_software(args.software))
        if args.hardware is not None:
            _print_hardware_results(database.search_hardware(args.hardware))
        print(f"Last cache update (file modification time): {database.last_updated().isoformat(timespec='seconds')}")
    except (CacheError, SourceError) as exception:
        logger.error("Lifecycle operation failed: %s", exception)
        print(_safe_terminal(f"ERROR: {exception}"), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("Cancelled by user.", file=sys.stderr)
        return 130

    return 0


def configure_logging(verbose: bool) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_TerminalFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(handlers=[handler], level=logging.DEBUG if verbose else logging.INFO)


def _safe_terminal(value: str) -> str:
    """Escape C0, DEL and C1 control characters in untrusted terminal text."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", lambda match: f"\\x{ord(match[0]):02x}", value)


class _TerminalFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _safe_terminal(super().format(record))


def _print_software_results(records: Sequence[object]) -> None:
    if not records:
        print("No software matches found.")
        return
    print("Software, Version: EOL Date (EOL status)")
    print("***************************")
    for record in records:
        print(_safe_terminal(str(record)))
    print("***************************")
    print(f"Total {len(records)} software records found.")


def _print_hardware_results(records: Sequence[object]) -> None:
    if not records:
        print("No hardware matches found.")
        return
    print("Manufacturer, Model: Lifecycle Dates")
    print("*****************************")
    for record in records:
        print(_safe_terminal(str(record)))
    print("*****************************")
    print(f"Total {len(records)} hardware records found.")


if __name__ == "__main__":
    sys.exit(main())
