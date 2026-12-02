# Changelog

## 0.2.0

### Added

- Report software EOL status independently of lifecycle dates.
- Distinguish hardware manufacturer support from service life.
- Preserve and display original non-standard hardware lifecycle values, with warnings for matching query results.
- Validate the SQLite cache schema version before querying.
- Report the cache file modification time in UTC.
- Qualify the exact locked runtime dependency set.

### Changed

- Require Python 3.13 or later and modernise Python syntax, type annotations, package metadata and tooling.
- Retrieve software lifecycle information using the endoflife.date v1 full-product feed.
- Replace Beautiful Soup and Soup Sieve with the standard-library HTML parser.
- Normalise complete hardware lifecycle dates to ISO 8601 and distinguish unknown values from lifecycle categories not provided by the source.
- Validate retrieved lifecycle records and atomically replace the SQLite cache only after successful retrieval and storage.
- Treat search terms as literal substrings.
- Use installed package metadata as the authoritative version for the CLI and HTTP User-Agent.
- Standardise operational exit codes and diagnostics.
- Strengthen distribution qualification and the PyPI publication workflow.
- Update documentation to describe supported functionality and operational limitations.

### Fixed

- Correct hardware table parsing, including implicit cell closure, body headers, nested tables, repeated headers, inline text, multi-row header selection and unsupported column spans.
- Improve hardware character encoding detection and decoding.
- Preserve the previous cache on failed refreshes and report missing, incompatible or invalid caches with refresh instructions.
- Handle cache storage failures and invalid cached lifecycle values as operational errors.
- Escape SQL wildcard characters in search terms and reject blank terms.
- Correct default cache path resolution and XDG compatibility.
- Reject HTTPS-to-HTTP redirects before following them.
- Bound server-controlled Retry-After delays.
- Escape terminal control characters, Unicode format characters, line separators and literal backslashes; tolerate restricted terminal encodings.
- Report operational errors once.
- Allow package imports when installed distribution metadata is unavailable.

### Removed

- Beautiful Soup, Soup Sieve and unnecessary runtime dependencies.
- Support for Python versions earlier than 3.13.
- Compatibility with previous SQLite cache schemas.
- Non-standard hardware lifecycle warnings during cache refresh.
- Obsolete configuration content.

### Testing and qualification

- Expand the regression suite to 159 tests.
- Exercise installed wheels on Ubuntu and Windows across Python 3.13, 3.14 and 3.15.
- Validate dependency consistency, vulnerability audits, static checks and distribution builds.
- Qualify installed wheels and source distributions in clean environments.
- Validate live retrieval from all ten configured data sources and verify lossless SQLite storage and retrieval of the resulting lifecycle records.

### Upgrade notes

Python 3.13 or later is required. Use a security-maintained Python interpreter.

The local SQLite database is a disposable cache. Older cache schemas are not supported or migrated. After upgrading, regenerate the cache:

```bash
eolchecker --update
```

Manual deletion is unnecessary. A successful refresh atomically replaces the old cache. A failed refresh preserves the previous cache; an incompatible cache remains unavailable for queries until a successful refresh.

## 0.1.1 - 2026-06-09

### Changed

- Update locked runtime dependencies:
  - certifi: 2023.7.22 to 2024.7.4.
  - idna: 3.3 to 3.15.
  - Requests: 2.31.0 to 2.32.4.
  - urllib3: 1.26.11 to 2.6.3.
- Update application version metadata, README and Git ignore configuration.

## 0.1.0 - 2023-10-16

Published on PyPI as version `0.1`.

### Added

- Automatically refresh the database on first use and after a seven-day expiry period.

### Changed

- Refactor the application architecture and implementation.
- Update locked Requests and certifi dependencies.
- Update usage documentation.

## 0.0.2.3 - 2022-12-08

### Added

- Early implementation of software and hardware lifecycle information retrieval and local querying.
- Python package distribution through PyPI.

### Status

- Yanked from PyPI and superseded by subsequent releases.
