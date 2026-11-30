"""The 'services only' scope filter (spec §1).

A notice is in scope if its main nature is services, OR at least one lot is services, OR its main
CPV is in divisions 50–98. A secondary (additional) services nature alone does NOT bring a notice
into scope (decision of 2026-11-30: e.g. supplies + maintenance are not wanted); such notices
get their own excluded_reason so the volume stays auditable.

Out-of-scope notices are kept in the database but flagged with an `excluded_reason`, so the
filter can be audited (spec §8) and changed without re-fetching. Notices with no nature and no
CPV at all are kept in scope: missing a relevant notice is worse than showing an irrelevant one.
"""

from dataclasses import dataclass

from veille.connectors.base import NormalizedNotice

SERVICES = "services"


@dataclass(frozen=True)
class ScopeDecision:
    in_scope: bool
    excluded_reason: str | None
    rule: str


def cpv_division(cpv: str | None) -> int | None:
    if not cpv:
        return None
    digits = cpv.strip()[:2]
    return int(digits) if digits.isdigit() else None


def decide_scope(notice: NormalizedNotice) -> ScopeDecision:
    natures = {n.lower() for n in notice.contract_nature}
    if SERVICES in natures:
        return ScopeDecision(True, None, "nature_services")
    if any((lot.nature or "").lower() == SERVICES for lot in notice.lots):
        return ScopeDecision(True, None, "lot_services")
    division = cpv_division(notice.cpv_main)
    if division is not None and 50 <= division <= 98:
        return ScopeDecision(True, None, "cpv_services_division")
    if not natures and division is None:
        return ScopeDecision(True, None, "unknown_kept")
    if natures:
        reason = "nature_" + "_".join(sorted(natures))
        if SERVICES in {n.lower() for n in notice.contract_nature_additional}:
            reason += "_with_additional_services"
        return ScopeDecision(False, reason, "excluded")
    return ScopeDecision(False, "cpv_out_of_range", "excluded")
