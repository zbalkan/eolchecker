# EOL checker

EOL Checker retrieves software and hardware lifecycle information, stores it in a local SQLite cache, and provides command-line search. A refresh validates complete source datasets before atomically replacing the active cache, so an unsuccessful update leaves the prior cache intact.

## Installation

Install from PyPI with `pip` or, preferably for a command-line application, [`pipx`](https://pypa.github.io/pipx/):

```bash
pipx install eolchecker
```

The package supports Python 3.13 or later.

## Usage

Refresh is explicit. Run it before the first query and whenever current source data is required:

```bash
eolchecker --update
```

Search the cached data:

```bash
eolchecker --software nginx
eolchecker --hardware PowerEdge
```

Update and query in one command:

```bash
eolchecker --update --software nginx
```

The default cache path is `$XDG_CACHE_HOME/eolchecker/eol.db`, or `~/.cache/eolchecker/eol.db` when `XDG_CACHE_HOME` is unset, empty or relative. Use `--cache-path` to select another location:

```bash
eolchecker --cache-path /srv/eolchecker/eol.db --software nginx
```

Search terms are literal substrings and must not be blank. A missing cache produces an operational error with a refresh instruction; an existing cache with no matches is not an error. Successful operations display the cache file modification time in UTC as an approximation of its last update.

Run `eolchecker --help` for all command options. Invoking the command without an operation displays help and does not access the network or create cache files.

## Data sources

Software lifecycle data is retrieved from the [endoflife.date v1 API](https://endoflife.date/docs/api/v1/). Hardware lifecycle data is parsed from the [Hardware Wartung website](https://www.hardwarewartung.com/en/). Upstream source changes or outages cause the update command to fail safely without replacing the active cache.

Software results show the EOL date and the upstream EOL status separately. The status reflects the dataset at refresh time, not a local inference from the date. Hardware results distinguish the end of manufacturer support from the end of service life. Complete dates are shown in ISO 8601 format (YYYY-MM-DD); `unknown` indicates an unspecified value and `not provided` indicates an absent source column. Non-standard or qualified hardware values are represented as `custom`; the update logs the original value and source URL for consultation.

Caches from earlier versions that lack the new lifecycle fields must be refreshed with `eolchecker --update`. No cache migration is necessary. A failed refresh preserves the existing cache.
