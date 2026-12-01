# Changelog

## 0.2.0 (unreleased)

### Changed

- Require Python 3.13 or later and modernise package metadata and tooling.
- Use the endoflife.date v1 full-product feed for software lifecycle data.
- Replace Beautiful Soup and Soup Sieve with the standard-library HTML parser.
- Preserve software EOL status independently of its date, and distinguish hardware manufacturer support from service life.
- Normalise complete hardware dates to ISO 8601. Report unknown and custom values explicitly, logging original custom values and source URLs.
- Use installed package metadata as the authoritative version for the CLI and HTTP User-Agent.

### Fixed

- Validate source datasets and atomically replace the local SQLite cache only after successful retrieval and storage.
- Preserve the previous cache on failed updates and report missing or incompatible caches with refresh instructions.
- Correct hardware table parsing, including implicit cell closure, body headers, nested tables, repeated headers, inline text and declared encodings.
- Treat search terms as literal substrings, reject blank terms, handle cache path resolution correctly and display the cache modification time in UTC.
- Bound server-controlled Retry-After delays, reject non-HTTPS redirects before following them, and escape terminal control characters in upstream text.
- Report cache storage and invalid cached lifecycle values as operational errors.

- Escape Unicode format characters and literal backslashes, tolerate restricted terminal encodings, and report operational errors once.

### Qualification

- Exercise installed wheels on Ubuntu and Windows across Python 3.13, 3.14 and 3.15, including an exact locked runtime dependency check.
- Validate dependency consistency, vulnerability audits, static checks, distribution builds and full regression tests before publication.

### Upgrade note

The local cache schema has changed. After upgrading from 0.1.1, run `eolchecker --update` to regenerate the disposable cache. No migration is required.
