"""Normalization helpers shared by all parsers (text, dates, identifiers, codes)."""

import html
import re
import unicodedata
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")

_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"<\s*(br|/p|/div|/li)\s*/?>", re.IGNORECASE)
_WS_RE = re.compile(r"[ \t\r\f\v ]+")
_NL_RE = re.compile(r"\n\s*\n+")
# C1 characters U+0080-U+009F are Windows-1252 text decoded as Latin-1 at the source (BOAMP
# titles show U+009C where "œ" was meant): map them back to cp1252 ("œ", "’", "–", "€"...).
_C1_FIX = {
    cp: (bytes([cp]).decode("cp1252", errors="ignore") or None) for cp in range(0x80, 0xA0)
}
# Remaining control characters, except tab and newline.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: Any) -> str | None:
    """HTML → plain text, whitespace normalized. Returns None for empty values."""
    if value is None:
        return None
    text = str(value)
    if "<" in text:
        text = _BR_RE.sub("\n", text)
        text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = text.translate(_C1_FIX)
    text = _CONTROL_RE.sub("", text)
    text = _WS_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _NL_RE.sub("\n\n", text).strip()
    return text or None


# --- identifiers -------------------------------------------------------------------------

_LA_POSTE_SIREN = "356000000"


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def normalize_siret(value: Any) -> str | None:
    """Return a valid 14-digit SIRET or None. La Poste establishments use a sum-mod-5 rule."""
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    if len(digits) != 14:
        return None
    if digits.startswith(_LA_POSTE_SIREN):
        return digits if sum(int(c) for c in digits) % 5 == 0 else None
    return digits if luhn_ok(digits) else None


def siren_of(siret: str | None) -> str | None:
    return siret[:9] if siret else None


_CPV_RE = re.compile(r"^(\d{8})(?:-\d)?$")


def normalize_cpv(value: Any) -> str | None:
    """'79411000-8' / '79411000' → '79411000'. Returns None if not a CPV-shaped code."""
    if value is None:
        return None
    m = _CPV_RE.match(str(value).strip())
    return m.group(1) if m else None


def department_from_postcode(postcode: Any) -> str | None:
    """French département from a postcode (handles Corsica and overseas)."""
    if postcode is None:
        return None
    pc = re.sub(r"\D", "", str(postcode))
    if len(pc) != 5:
        return None
    if pc.startswith("97") or pc.startswith("98"):
        return pc[:3]
    if pc.startswith("20"):
        return "2A" if int(pc) < 20200 else "2B"
    return pc[:2]


def normalize_department(value: Any) -> str | None:
    if value is None:
        return None
    v = str(value).strip().upper()
    if re.fullmatch(r"\d{1,2}", v):
        return v.zfill(2)
    if re.fullmatch(r"2[AB]|97\d|98\d", v):
        return v
    return None


# --- amounts -----------------------------------------------------------------------------


def parse_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    text = str(value).strip().replace(" ", "").replace(" ", "")
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        d = Decimal(text)
    except InvalidOperation:
        return None
    if not d.is_finite() or d < 0 or d >= Decimal("1e16"):
        return None
    return d.quantize(Decimal("0.01"))


# --- dates -------------------------------------------------------------------------------

_OFFSET_RE = re.compile(r"(Z|[+-]\d{2}:\d{2})$")


def _split_offset(text: str) -> tuple[str, timezone | None]:
    m = _OFFSET_RE.search(text)
    if not m:
        return text, None
    off = m.group(1)
    body = text[: m.start()]
    if off == "Z":
        return body, UTC
    sign = 1 if off[0] == "+" else -1
    hours, minutes = int(off[1:3]), int(off[4:6])
    return body, timezone(sign * timedelta(hours=hours, minutes=minutes))


def parse_eforms_datetime(
    date_value: Any, time_value: Any = None, *, default_time: time = time(0, 0)
) -> datetime | None:
    """Combine eForms `xs:date` (with offset) and optional `xs:time` into an aware UTC datetime.
    Without explicit offset, Europe/Paris is assumed."""
    if not date_value:
        return None
    d_text, d_tz = _split_offset(str(date_value).strip())
    try:
        d = date.fromisoformat(d_text[:10])
    except ValueError:
        return None
    t, t_tz = default_time, None
    if time_value:
        t_text, t_tz = _split_offset(str(time_value).strip())
        try:
            t = time.fromisoformat(t_text)
        except ValueError:
            t = default_time
    tz = t_tz or d_tz
    local = datetime.combine(d, t, tzinfo=tz) if tz else datetime.combine(d, t, tzinfo=PARIS)
    return local.astimezone(UTC)


def parse_iso_datetime(value: Any, *, default_time: time = time(0, 0)) -> datetime | None:
    """Parse ISO date or datetime strings; naive values are interpreted as Europe/Paris."""
    if not value:
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), default_time, PARIS).astimezone(UTC)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=PARIS)
    return dt.astimezone(UTC)


def as_list(value: Any) -> list[Any]:
    """xmltodict yields a dict for one child and a list for several: always get a list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# --- organization names ---------------------------------------------------------------

_LEGAL_WORDS = re.compile(
    r"\b(commune|ville|mairie|de|du|des|la|le|les|l|d|et|sa|sas|sarl|cedex|departement|"
    r"departemental|conseil)\b"
)


def normalize_org_name(name: str | None) -> str:
    if not name:
        return ""
    value_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    value_ = re.sub(r"[^a-z0-9]+", " ", value_)
    value_ = _LEGAL_WORDS.sub(" ", value_)
    return re.sub(r"\s+", " ", value_).strip()
