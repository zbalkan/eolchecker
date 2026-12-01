from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Self


@dataclass(frozen=True, slots=True)
class SoftwareLifecycle:
    """A validated software release lifecycle record."""

    name: str
    version: str
    eol: str
    is_eol: bool | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Software lifecycle name must not be empty")
        if not self.version.strip():
            raise ValueError("Software lifecycle version must not be empty")
        if self.eol != "unknown" and date.fromisoformat(self.eol).isoformat() != self.eol:
            raise ValueError("Software lifecycle EOL date must be ISO 8601")
        if self.is_eol is not None and not isinstance(self.is_eol, bool):
            raise ValueError("Software lifecycle EOL status must be Boolean or unknown")

    def __str__(self) -> str:
        status = "unknown" if self.is_eol is None else "yes" if self.is_eol else "no"
        return f"{self.name}, {self.version}: {self.eol} (EOL: {status})"

    @classmethod
    def from_v1_release(cls, product_name: str, release: Mapping[str, object]) -> Self:
        """Create a lifecycle record from an endoflife.date v1 release object."""
        version = release.get("name")
        if not isinstance(version, str) or not version.strip():
            raise ValueError("Software release name must be a non-empty string")
        status = release.get("isEol")
        if not isinstance(status, bool):
            raise ValueError("Software source is missing a Boolean isEol status")
        if "eolFrom" not in release:
            raise ValueError("Software source is missing eolFrom")
        eol_value = release["eolFrom"]
        if eol_value is None:
            eol = "unknown"
        elif isinstance(eol_value, str) and eol_value != "unknown":
            eol = eol_value
        else:
            raise ValueError("Software source eolFrom must be a date or null")
        return cls(name=product_name.strip(), version=version.strip(), eol=eol, is_eol=status)
