"""SIRENE enrichment (real API answers, personal data stripped) and notice awards."""

import json

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.conftest import FIXTURES
from veille.connectors.boamp import parse_record
from veille.connectors.http import HttpClient
from veille.models import Award, Organization
from veille.pipeline.awards import build_notice_awards
from veille.pipeline.dedup import run_dedup
from veille.pipeline.organizations import resolve_organization
from veille.pipeline.sirene import enrich_organizations, extract

SIRENE = FIXTURES / "sirene"


def answer(siret):
    path = SIRENE / f"search_{siret}.json"
    return (
        json.loads(path.read_text())
        if path.exists()
        else json.loads((SIRENE / "search_99999999999999.json").read_text())
    )


def test_extract_matching_establishment_and_whitelist():
    data = extract(answer("20006001000085"), "20006001000085")
    assert data["unit"]["siren"] == "200060010"
    assert data["unit"]["nature_juridique"] == "7348"
    assert data["establishment"]["siret"] == "20006001000085"
    assert data["establishment"]["code_postal"] == "49110"
    assert "dirigeants" not in data["unit"] and "elus" not in json.dumps(data)


def test_extract_not_found():
    assert extract(answer("99999999999999"), "99999999999999") is None


def test_enrich_organizations(db):
    with Session(db) as s:
        a = resolve_organization(s, "Mauges Communauté", "20006001000085")
        b = resolve_organization(s, "Inconnu", "35600000000001")  # valid but unknown here
        c = resolve_organization(s, "Sans SIRET", None, postcode="49000")
        s.commit()

    def handler(request):
        return httpx.Response(200, json=answer(request.url.params["q"]))

    http = HttpClient(transport=httpx.MockTransport(handler), retry_base_delay_s=0)
    assert enrich_organizations(db, http=http) == {
        "checked": 2,
        "ok": 1,
        "not_found": 1,
        "errors": 0,
    }
    with Session(db) as s:
        org = s.get(Organization, a)
        assert org.sirene_status == "ok" and org.department == "49" and org.naf == "37.00Z"
        assert s.get(Organization, b).sirene_status == "not_found"
        assert s.get(Organization, c).sirene_fetched_at is None
    assert enrich_organizations(db, http=http)["checked"] == 0  # cached


def test_resolve_organization_by_name_and_department(db):
    with Session(db) as s:
        a = resolve_organization(s, "Commune de Testville", None, postcode="49000")
        assert resolve_organization(s, "COMMUNE DE TESTVILLE", None, postcode="49100") == a
        assert resolve_organization(s, "Commune de Testville", None, postcode="75001") != a
        sup = resolve_organization(s, "Mauges", "20006001000085", kind="supplier")
        assert resolve_organization(s, "Mauges", "20006001000085", kind="buyer") == sup
        assert s.get(Organization, sup).kind == "both"


def test_notice_awards_from_eforms_and_national(db):
    from tests.test_dedup import BOAMP, add

    add(db, "boamp", parse_record(BOAMP["26-114503"]))  # JOUE award (eForms results)
    add(db, "boamp", parse_record(BOAMP["26-115138"]))  # FNS award (national schema)
    run_dedup(db)
    n = build_notice_awards(db)
    assert n >= 2
    assert build_notice_awards(db) == n  # idempotent
    with Session(db) as s:
        awards = s.scalars(select(Award)).all()
        assert all(a.procedure_id for a in awards)
        assert {a.source for a in awards} == {"notice"}
        assert any(a.supplier_name for a in awards)
