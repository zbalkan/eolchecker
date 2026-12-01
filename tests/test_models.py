from __future__ import annotations

import pytest

from eolchecker.models import HardwareLifecycle, SoftwareLifecycle


@pytest.mark.parametrize("status", [True, False])
@pytest.mark.parametrize("date_value", ["2028-12-01", None])
def test_software_status_independent_of_date(status: bool, date_value: str | None) -> None:
    record = SoftwareLifecycle.from_v1_release("nginx", {"name": "1", "isEol": status, "eolFrom": date_value})
    assert record.is_eol is status
    assert record.eol == (date_value or "unknown")


@pytest.mark.parametrize("bad_status", [None, "false", 0, 1, [], {}])
def test_invalid_software_status(bad_status: object) -> None:
    with pytest.raises(ValueError, match="Boolean"):
        SoftwareLifecycle.from_v1_release("nginx", {"name": "1", "isEol": bad_status, "eolFrom": None})


@pytest.mark.parametrize("bad_date", ["", "unknown", "2028-02-30", "20281201", "2028-W01-1", False, 123])
def test_invalid_software_date(bad_date: object) -> None:
    with pytest.raises(ValueError):
        SoftwareLifecycle.from_v1_release("nginx", {"name": "1", "isEol": True, "eolFrom": bad_date})


@pytest.mark.parametrize("release", [{"name": "1", "eolFrom": None}, {"name": "1", "isEol": False}])
def test_missing_software_lifecycle_fields(release: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        SoftwareLifecycle.from_v1_release("nginx", release)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("01.12.2028", "2028-12-01"),
        ("1.2.2028", "2028-02-01"),
        ("2028-12-01", "2028-12-01"),
        (" UNKNOWN ", "unknown"),
        ("noch unbekannt", "unknown"),
        ("unbekannt", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
        ("Best Effort until 01.12.2028", "custom"),
        ("Estimated 2015", "custom"),
        ("Februar 2024", "custom"),
        ("31.02.2028", "custom"),
        ("31.11.2026", "custom"),
        ("31.11.2028", "custom"),
        ("2028-02-30", "custom"),
        ("20281201", "custom"),
    ],
)
def test_hardware_value_normalisation(raw: object, expected: str, caplog: pytest.LogCaptureFixture) -> None:
    source = "https://example.test/vendor"
    record = HardwareLifecycle.from_dict(
        {"manufacturer": "Dell", "model": "A", "end_of_manufacturer_support": raw}, source,
    )
    assert record.end_of_manufacturer_support == expected
    assert record.end_of_service_life is None
    assert record.manufacturer_support_custom == (raw if expected == "custom" else None)
    assert not caplog.records


def test_hardware_preserves_both_lifecycle_fields() -> None:
    record = HardwareLifecycle.from_dict({
        "manufacturer": "Dell", "model": "A",
        "end_of_manufacturer_support": "",
        "end_of_service_life": "01.12.2028",
        "hw24_support": "01.12.2035",
    })
    assert record.end_of_manufacturer_support == "unknown"
    assert record.end_of_service_life == "2028-12-01"
    assert "manufacturer support: unknown" in str(record)
    assert "service life: 2028-12-01" in str(record)


@pytest.mark.parametrize("value,custom", [("custom", None), ("custom", ""), ("unknown", "legacy"), (None, "legacy")])
def test_custom_value_consistency(value: str | None, custom: str | None) -> None:
    with pytest.raises(ValueError):
        HardwareLifecycle("Dell", "A", value, "unknown", custom)
