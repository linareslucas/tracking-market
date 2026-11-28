"""Reference data (CPV 2008, NUTS, French départements/régions) shipped as small CSV extracts.

Source of CPV and NUTS: the official code lists of the Publications Office, as published in the
eForms SDK (`codelists/cpv.gc`, `codelists/nuts.gc`). `veille refs refresh` regenerates the CSVs;
`veille refs load` copies them into the database tables used by SQL-side filters.
"""

import csv
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data"


@dataclass(frozen=True)
class Cpv:
    code: str
    parent: str | None
    label_fr: str
    label_en: str

    @property
    def division(self) -> str:
        return self.code[:2]


@dataclass(frozen=True)
class Nuts:
    code: str
    parent: str | None
    label: str
    level: int
    department: str | None


def _read(name: str) -> list[dict[str, str]]:
    with (DATA / name).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


@lru_cache
def cpv_codes() -> dict[str, Cpv]:
    return {
        r["code"]: Cpv(r["code"], r["parent"] or None, r["label_fr"], r["label_en"])
        for r in _read("cpv.csv")
    }


@lru_cache
def nuts_codes() -> dict[str, Nuts]:
    return {
        r["code"]: Nuts(
            r["code"], r["parent"] or None, r["label"], int(r["level"]), r["department"] or None
        )
        for r in _read("nuts.csv")
    }


@lru_cache
def departments() -> dict[str, dict[str, str]]:
    return {r["code"]: r for r in _read("departments.csv")}


def is_valid_cpv(code: str | None) -> bool:
    return bool(code) and code in cpv_codes()


def cpv_ancestors(code: str) -> list[str]:
    """Parents from the closest to the division (hierarchical search, spec §6)."""
    out, seen = [], set()
    current = cpv_codes().get(code)
    while current and current.parent and current.parent not in seen:
        seen.add(current.parent)
        out.append(current.parent)
        current = cpv_codes().get(current.parent)
    return out


def department_of_nuts(code: str | None) -> str | None:
    """French NUTS3 code (e.g. FR101) → département code (75). Shorter codes give None."""
    if not code:
        return None
    nuts = nuts_codes().get(code.upper())
    return nuts.department if nuts else None


def normalize_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    for ch in "-'’ ":
        text = text.replace(ch, "")
    return text


def cpv_level(code: str) -> int:
    """CPV hierarchy depth: 2 = division (XX000000), 3 = group, 4 = class, 5+ = category."""
    stripped = code.rstrip("0")
    return max(len(stripped), 2)
