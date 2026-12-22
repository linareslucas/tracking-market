from datetime import UTC, datetime
from decimal import Decimal

import pytest

from veille.parsers.common import (
    clean_text,
    department_from_postcode,
    normalize_cpv,
    normalize_department,
    normalize_siret,
    parse_decimal,
    parse_eforms_datetime,
    parse_iso_datetime,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("20006001000085", "20006001000085"),  # Mauges Communauté (real BOAMP sample)
        ("200 060 010 00085", "20006001000085"),
        ("20006001000086", None),  # bad Luhn
        ("30215", None),  # eForms CompanyID that is not a SIRET (real TED sample)
        ("130005481127096", None),  # 15 digits
        ("35600000000001", "35600000000001"),  # La Poste: sum of digits % 5 == 0
        (None, None),
    ],
)
def test_normalize_siret(value, expected):
    assert normalize_siret(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("79411000", "79411000"),
        ("79411000-8", "79411000"),
        (" 45233140 ", "45233140"),
        ("7941100", None),
        ("abc", None),
        (None, None),
    ],
)
def test_normalize_cpv(value, expected):
    assert normalize_cpv(value) == expected


@pytest.mark.parametrize(
    ("postcode", "dep"),
    [
        ("49602", "49"),
        ("20000", "2A"),
        ("20200", "2B"),
        ("97400", "974"),
        ("97600", "976"),
        ("75001", "75"),
        ("1234", None),
        (None, None),
    ],
)
def test_department_from_postcode(postcode, dep):
    assert department_from_postcode(postcode) == dep


def test_normalize_department():
    assert [normalize_department(x) for x in ["1", "01", "2a", "976", "XX"]] == [
        "01",
        "01",
        "2A",
        "976",
        None,
    ]


def test_clean_text():
    assert clean_text("<p>Prestations&nbsp;de <b>conseil</b></p><br/>Lot 1") == (
        "Prestations de conseil\n\nLot 1"
    )
    assert clean_text("   ") is None


def test_parse_decimal():
    assert parse_decimal("1 440 858,50") == Decimal("1440858.50")
    assert parse_decimal("680560") == Decimal("680560.00")
    assert parse_decimal("-5") is None
    assert parse_decimal("n/a") is None


def test_eforms_datetime_uses_offsets():
    # Real TED sample: EndDate 2027-01-12+01:00, EndTime 12:00:00+01:00
    assert parse_eforms_datetime("2027-01-12+01:00", "12:00:00+01:00") == datetime(
        2027, 1, 12, 11, 0, tzinfo=UTC
    )
    assert parse_eforms_datetime("2026-07-01Z") == datetime(2026, 7, 1, tzinfo=UTC)
    assert parse_eforms_datetime(None) is None


def test_iso_datetime_naive_is_paris():
    assert parse_iso_datetime("2026-11-27") == datetime(2026, 11, 26, 23, 0, tzinfo=UTC)
    assert parse_iso_datetime("2026-12-14T11:00:00+00:00") == datetime(
        2026, 12, 14, 11, 0, tzinfo=UTC
    )


def test_clean_text_strips_control_characters():
    assert clean_text("mise en \x9cuvre\x07 du plan") == "mise en œuvre du plan"
    assert clean_text("l\x92acheteur \x96 lot 1 \x80") == "l’acheteur – lot 1 €"
    assert clean_text("a\x81b") == "ab"  # undefined in cp1252: dropped
    assert clean_text("ligne 1\nligne 2\tfin") == "ligne 1\nligne 2 fin"
