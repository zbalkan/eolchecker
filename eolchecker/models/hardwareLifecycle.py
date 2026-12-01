from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Self


@dataclass(frozen=True, slots=True)
class HardwareLifecycle:
    """Hardware lifecycle dates, with absent columns distinguished from unknown values."""

    manufacturer: str
    model: str
    end_of_manufacturer_support: str | None = None
    end_of_service_life: str | None = None
    manufacturer_support_custom: str | None = None
    service_life_custom: str | None = None

    def __post_init__(self) -> None:
        if not self.manufacturer.strip():
            raise ValueError("Hardware manufacturer must not be empty")
        if not self.model.strip():
            raise ValueError("Hardware model must not be empty")
        if self.end_of_manufacturer_support is None and self.end_of_service_life is None:
            raise ValueError("Hardware lifecycle must contain at least one lifecycle field")
        for value, custom in (
            (self.end_of_manufacturer_support, self.manufacturer_support_custom),
            (self.end_of_service_life, self.service_life_custom),
        ):
            if value == "custom":
                if not isinstance(custom, str) or not custom.strip():
                    raise ValueError("Custom lifecycle value requires source text")
            elif custom is not None:
                raise ValueError("Unexpected custom lifecycle text")
            if value is not None and value not in {"unknown", "custom"}:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError("Hardware lifecycle date must be ISO 8601")

    def __str__(self) -> str:
        support = self.end_of_manufacturer_support or "not provided"
        service = self.end_of_service_life or "not provided"
        if self.manufacturer_support_custom is not None:
            support = f"custom ({self.manufacturer_support_custom})"
        if self.service_life_custom is not None:
            service = f"custom ({self.service_life_custom})"
        return f"{self.manufacturer}, {self.model}: manufacturer support: {support}; service life: {service}"

    @classmethod
    def from_dict(cls, values: Mapping[str, object], source: str = "provided hardware data") -> Self:
        """Create a record from normalized or legacy hardware source columns."""
        manufacturer = cls._required_value(values, "manufacturer", "manuf.")
        model = cls._required_value(values, "model")
        support, support_custom = cls._lifecycle_value(
            values, "end_of_manufacturer_support",
            "end of manufacturer support (some dates may be estimated)",
        )
        service, service_custom = cls._lifecycle_value(
            values, "end_of_service_life", "end-of-service-life", "end of service life (eosl)",
        )
        return cls(manufacturer, model, support, service, support_custom, service_custom)

    @staticmethod
    def _required_value(values: Mapping[str, object], *keys: str) -> str:
        for key in keys:
            value = values.get(key)
            if isinstance(value, str) and value.strip() and value.strip().casefold() != "unknown":
                return value.strip()
        raise ValueError(f"Hardware source is missing required field {keys[0]!r}")

    @staticmethod
    def _lifecycle_value(values: Mapping[str, object], *keys: str) -> tuple[str | None, str | None]:
        for key in keys:
            if key not in values:
                continue
            raw = values[key]
            if raw is None:
                return "unknown", None
            value = str(raw).strip()
            if value.casefold() in {"", "unknown", "noch unbekannt", "unbekannt"}:
                return "unknown", None
            try:
                if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                    return date.fromisoformat(value).isoformat(), None
                # Hardware Wartung uses German day-month-year order.
                if re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}", value):
                    return datetime.strptime(value, "%d.%m.%Y").date().isoformat(), None
            except ValueError:
                pass
            return "custom", str(raw)
        return None, None
