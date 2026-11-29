"""Regenerate data/cpv.csv and data/nuts.csv from the official eForms SDK code lists."""

import csv
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from veille.referentials import DATA, departments, normalize_name

SDK_RAW = "https://raw.githubusercontent.com/OP-TED/eForms-SDK/{ref}/codelists/{name}.gc"
DEFAULT_REF = "develop"


def _rows(content: bytes) -> list[dict[str, str]]:
    root = ET.fromstring(content)
    out = []
    for row in root.iter("Row"):
        out.append(
            {v.get("ColumnRef"): (v.findtext("SimpleValue") or "") for v in row.iter("Value")}
        )
    return out


def build_cpv(content: bytes, dest: Path) -> int:
    rows = sorted(_rows(content), key=lambda r: r["code"])
    with dest.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["code", "parent", "label_fr", "label_en"])
        for r in rows:
            w.writerow(
                [r["code"], r.get("parentCode", ""), r.get("fra_label", ""), r.get("Name", "")]
            )
    return len(rows)


def build_nuts(content: bytes, dest: Path) -> tuple[int, list[str]]:
    """Keep every NUTS code; French level-3 codes get their département by label matching."""
    by_name = {normalize_name(d["name"]): code for code, d in departments().items()}
    rows = sorted(_rows(content), key=lambda r: r["code"])
    unmatched = []
    matched = set()
    with dest.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["code", "parent", "label", "level", "department"])
        for r in rows:
            code = r["code"]
            level = max(len(code) - 2, 0)
            label = r.get("fra_label") or r.get("Name", "")
            dep = ""
            if code.startswith("FR") and level == 3 and not code.endswith("ZZZ"):
                dep = by_name.get(normalize_name(label), "")
                if dep:
                    matched.add(dep)
                else:
                    unmatched.append(f"{code} {label}")
            w.writerow([code, r.get("parentCode", ""), label, level, dep])
    with_nuts = {c for c, d in departments().items() if d["region_code"] != "COM"}
    missing = sorted(with_nuts - matched)
    return len(rows), unmatched + [f"département without NUTS3: {m}" for m in missing]


def refresh(ref: str = DEFAULT_REF) -> dict[str, object]:
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        cpv = client.get(SDK_RAW.format(ref=ref, name="cpv"))
        cpv.raise_for_status()
        nuts = client.get(SDK_RAW.format(ref=ref, name="nuts"))
        nuts.raise_for_status()
    n_cpv = build_cpv(cpv.content, DATA / "cpv.csv")
    n_nuts, problems = build_nuts(nuts.content, DATA / "nuts.csv")
    return {"cpv": n_cpv, "nuts": n_nuts, "problems": problems}
