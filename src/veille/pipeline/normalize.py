"""Connector-independent normalization applied to every parsed notice before storage."""

from veille.connectors.base import NormalizedNotice
from veille.parsers.common import department_from_postcode, normalize_department
from veille.referentials import department_of_nuts, departments, is_valid_cpv


def normalize_notice(n: NormalizedNotice) -> NormalizedNotice:
    # CPV: keep only codes from the official CPV 2008 list; keep rejected values for audit.
    invalid = []
    if n.cpv_main and not is_valid_cpv(n.cpv_main):
        invalid.append(n.cpv_main)
        n.cpv_main = None
    valid_additional = []
    for code in n.cpv_additional:
        (valid_additional if is_valid_cpv(code) else invalid).append(code)
    n.cpv_additional = [c for c in dict.fromkeys(valid_additional) if c != n.cpv_main]
    if n.cpv_main is None and n.cpv_additional:
        n.cpv_main = n.cpv_additional.pop(0)
        n.payload["cpv_main_promoted"] = True
    for lot in n.lots:
        if lot.cpv_main and not is_valid_cpv(lot.cpv_main):
            invalid.append(lot.cpv_main)
            lot.cpv_main = None
    if invalid:
        n.payload["cpv_invalid"] = sorted(set(invalid))

    # Départements: explicit ones, plus those derived from NUTS3 and performance postcodes.
    known = departments()
    deps = {d for d in (normalize_department(x) for x in n.departments) if d in known}
    deps |= {d for d in (department_of_nuts(c) for c in n.nuts_codes) if d}
    deps |= {d for d in (department_from_postcode(p) for p in n.postcodes) if d in known}
    n.departments = sorted(deps)
    n.nuts_codes = sorted({c.upper() for c in n.nuts_codes})
    if n.currency:
        n.currency = n.currency.upper()[:3]
    return n
