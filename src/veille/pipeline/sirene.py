"""SIRENE enrichment through the public "Recherche d'entreprises" API (no key).

Only a whitelist of fields is stored: managers (`dirigeants`) and elected officials listed in
`complements` are personal data and are never persisted (GDPR, spec §11).
Rate limit: the API allows ~7 requests/second; we stay under it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, or_, select
from sqlalchemy.orm import Session

from veille.connectors.http import HttpClient
from veille.logging import get_logger
from veille.models import Organization
from veille.parsers.common import department_from_postcode

log = get_logger(__name__)

API = "https://recherche-entreprises.api.gouv.fr/search"
REFRESH_AFTER = timedelta(days=180)
UNIT_FIELDS = (
    "siren",
    "nom_complet",
    "nom_raison_sociale",
    "sigle",
    "activite_principale",
    "categorie_entreprise",
    "nature_juridique",
    "etat_administratif",
    "date_creation",
    "date_fermeture",
    "tranche_effectif_salarie",
    "section_activite_principale",
    "nombre_etablissements_ouverts",
)
ESTABLISHMENT_FIELDS = (
    "siret",
    "adresse",
    "code_postal",
    "commune",
    "libelle_commune",
    "departement",
    "region",
    "activite_principale",
    "etat_administratif",
    "est_siege",
    "liste_enseignes",
    "date_creation",
    "date_fermeture",
)
COMPLEMENT_FLAGS = (
    "est_service_public",
    "est_administration",
    "est_association",
    "est_ess",
    "est_siae",
    "est_rge",
    "est_qualiopi",
    "est_entrepreneur_individuel",
)


def extract(payload: dict[str, Any], siret: str) -> dict[str, Any] | None:
    """Whitelisted view of the API answer for one SIRET, or None if not found."""
    for unit in payload.get("results") or []:
        establishments = unit.get("matching_etablissements") or []
        siege = unit.get("siege") or {}
        est = next((e for e in establishments if e.get("siret") == siret), None)
        if est is None and siege.get("siret") == siret:
            est = siege
        if est is None:
            continue
        complements = unit.get("complements") or {}
        return {
            "unit": {k: unit.get(k) for k in UNIT_FIELDS},
            "establishment": {k: est.get(k) for k in ESTABLISHMENT_FIELDS},
            "flags": {k: complements.get(k) for k in COMPLEMENT_FLAGS if k in complements},
        }
    return None


def apply(org: Organization, data: dict[str, Any] | None) -> None:
    org.sirene_fetched_at = datetime.now(UTC)
    if data is None:
        org.sirene_status = "not_found"
        return
    unit, est = data["unit"], data["establishment"]
    org.sirene_status = "ok" if est.get("etat_administratif") != "F" else "closed"
    org.sirene_json = data
    org.legal_form = unit.get("nature_juridique")
    org.naf = est.get("activite_principale") or unit.get("activite_principale")
    org.postcode = est.get("code_postal") or org.postcode
    org.city = est.get("libelle_commune") or org.city
    org.department = est.get("departement") or department_from_postcode(org.postcode)
    org.address = {"line": est.get("adresse"), "commune_code": est.get("commune")}
    if unit.get("nom_complet") and (not org.name or org.name == org.siret):
        org.name = unit["nom_complet"]


def enrich_organizations(
    engine: Engine, *, limit: int = 1000, http: HttpClient | None = None
) -> dict[str, int]:
    http = http or HttpClient(min_interval_s=0.2)
    stats = {"checked": 0, "ok": 0, "not_found": 0, "errors": 0}
    stale = datetime.now(UTC) - REFRESH_AFTER
    with Session(engine) as session:
        orgs = session.scalars(
            select(Organization)
            .where(
                Organization.siret.is_not(None),
                or_(
                    Organization.sirene_fetched_at.is_(None), Organization.sirene_fetched_at < stale
                ),
            )
            .order_by(Organization.kind != "buyer", Organization.id)  # buyers first
            .limit(limit)
        ).all()
        for org in orgs:
            stats["checked"] += 1
            try:
                payload = http.get(API, params={"q": org.siret, "page": 1, "per_page": 1}).json()
            except Exception as exc:
                stats["errors"] += 1
                log.warning("sirene.error", siret=org.siret, error=str(exc))
                continue
            data = extract(payload, org.siret)
            apply(org, data)
            stats["ok" if data else "not_found"] += 1
            if stats["checked"] % 50 == 0:
                session.commit()
        session.commit()
    log.info("sirene.done", **stats)
    return stats
