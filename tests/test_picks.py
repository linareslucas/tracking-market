"""Agency profile (site + contracts won) and the sélection du jour. No network, no API call."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from tests.conftest import FIXTURES
from tests.test_dedup import add, notice, procedure_of
from veille.config import Settings
from veille.digest.build import build_digest
from veille.digest.send import render
from veille.llm.picks import run_picks
from veille.llm.qualify import CallUsage, paris_today
from veille.models import (
    AgencyDocument,
    AgencyFit,
    DailyPick,
    LlmUsage,
    ProcedureState,
    SavedSearch,
    SearchMatch,
    User,
)
from veille.pipeline.agency import build_profile, past_contracts, refresh_agency_site
from veille.pipeline.dedup import run_dedup

SITE = "https://agence.example"
SETTINGS = Settings(agency_site_url=SITE, agency_siren="839042611", llm_daily_budget_usd=1.0)
NOW = datetime.now(UTC)


def site(status=200):
    listing = (FIXTURES / "agency/projets.html").read_text()
    project = (FIXTURES / "agency/project.html").read_text()

    def handler(request):
        path = request.url.path
        if path == "/projets.html":
            return httpx.Response(200, text=listing)
        if path.startswith("/projets/"):
            return httpx.Response(status, text=project)
        if not path.startswith("/projets"):
            return httpx.Response(200, text=f"<main><h1>Page {path}</h1><p>Design</p></main>")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_site_is_read_and_updated(db):
    stats = refresh_agency_site(db, settings=SETTINGS, client=site(), delay=0)
    assert stats["projects"] >= 3 and stats["failed"] == 0
    with Session(db) as s:
        doc = s.scalar(select(AgencyDocument).where(AgencyDocument.client == "Bordeaux Métropole"))
        assert doc.year == "2024" and doc.kind == "project"
        assert doc.facts["Budget"] == "75 550 €"
        assert "Design de service" in doc.facts["Compétences"]
        assert "Pilotage" not in doc.facts
        assert "Autres projets" not in doc.body and "<" not in doc.title
        urls = set(s.scalars(select(AgencyDocument.url)))
        assert f"{SITE}/equipe.html" in urls and f"{SITE}/mentions-legales.html" not in urls
    # A failing site must not erase what is known.
    failed = refresh_agency_site(db, settings=SETTINGS, client=site(500), delay=0)
    assert failed["failed"] >= 3 and failed["removed"] == 0
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(AgencyDocument)) == stats["pages"]


def won(db, key, buyer_siret, obj, day, amount=1000):
    with db.begin() as c:
        c.execute(
            text(
                "INSERT INTO decp_contracts (row_key, uid, buyer_siret, buyer_name, supplier_id, "
                "supplier_name, object, amount, cpv, notified_at) VALUES "
                "(:k, :k, :b, 'Région Test', '83904261100013', 'Agence', :o, :a, '79311000', :d)"
            ),
            {"k": key, "b": buyer_siret, "o": obj, "a": amount, "d": day},
        )


@pytest.fixture
def decp(db):
    with db.begin() as c:
        c.execute(text("DELETE FROM decp_contracts"))
    won(db, "a", "23130002100012", "Design de services", "2025-08-29", 600000)
    won(db, "b", "23130002100012", "DESIGN DE SERVICES ", "2025-09-01", 160000)
    won(db, "c", "22340001700013", "Schéma de l'enfance", "2022-07-27", 59850)
    yield
    with db.begin() as c:
        c.execute(text("DELETE FROM decp_contracts"))


def test_contracts_are_not_repeated(db, decp):
    with Session(db) as s:
        rows = past_contracts(s, "839042611")
    assert [(str(r["notified_at"]), int(r["amount"])) for r in rows] == [
        ("2022-07-27", 59850),
        ("2025-08-29", 600000),
    ]


@pytest.fixture
def world(db, decp):
    refresh_agency_site(db, settings=SETTINGS, client=site(), delay=0)
    ids = []
    for i in range(6):
        nid = add(
            db,
            "boamp",
            notice(
                f"26-{i}",
                title=f"Design de service numéro {i}",
                cpv_main="79311000",
                deadline_at=NOW + timedelta(days=3 if i == 5 else 30),
                buyer_siret_raw=None,
                buyer_name_raw=f"Ville {i}",
                description="Parcours usagers",
            ),
        )
        ids.append(nid)
    run_dedup(db)
    return [procedure_of(db, n).id for n in ids]


class FakeAI:
    def __init__(self, fits, choice=None):
        self.fits, self.choice, self.calls = fits, choice, []

    def __call__(self, system, user_text, schema, max_tokens, effort):
        self.calls.append((system, user_text))
        usage = CallUsage("claude-haiku-5-5", 1000, 100)
        if "notices" in schema["properties"]:
            rows = [
                {"id": i, "fit": f, "reason": "proche"}
                for i, f in self.fits.items()
                if f"id {i} |" in user_text
            ]
            return json.dumps({"notices": [*rows, {"id": 999999, "fit": 99, "reason": ""}]}), usage
        return json.dumps({"picks": self.choice}), usage


def pick(i, score=80, evidence=()):
    return {
        "id": i,
        "score": score,
        "why": f"raison {i}",
        "strengths": ["a"],
        "watch": ["b"],
        "evidence": list(evidence),
    }


def test_choice_of_the_day(db, world):
    a, b, c, d, low, late = world
    fits = {a: 95, b: 90, c: 85, d: 80, low: 10, late: 99}
    ai = FakeAI(fits, [pick(b, 130, ["M1", "P0", "X9"]), pick(b), pick(777), pick(a), pick(c)])
    stats = run_picks(db, ai, settings=SETTINGS)
    assert stats["triage"]["rated"] == 6 and stats["choice"]["picks"] == 3
    final = ai.calls[-1][1]
    assert f"id {a} " in final
    assert f"id {low} " not in final and f"id {late} " not in final  # poor fit, too short
    with Session(db) as s:
        rows = s.scalars(select(DailyPick).order_by(DailyPick.rank)).all()
        # Repeated and unknown ids are dropped, unknown references too.
        assert [(p.rank, p.procedure_id) for p in rows] == [(1, b), (2, a), (3, c)]
        assert rows[0].score == 100
        assert [e["label"][:22] for e in rows[0].evidence] == ["Marché gagné en 2022 :"]
        assert {u.purpose for u in s.scalars(select(LlmUsage))} == {"triage", "picks"}
        # The profile is a stable prefix, or the prompt cache would never be read.
        assert build_profile(s, SETTINGS).text == ai.calls[0][0][1]["text"]

    # Same day: nothing is rated or chosen again.
    n = len(ai.calls)
    assert run_picks(db, ai, settings=SETTINGS)["choice"]["reason"] == "already chosen today"
    assert len(ai.calls) == n

    # An invalid answer to a forced choice keeps the current one.
    ai.choice = [{"id": a}]
    assert "error" in run_picks(db, ai, settings=SETTINGS, force=True)["choice"]
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(DailyPick)) == 3


def test_no_go_and_recent_picks_leave_room(db, world):
    a, b, c, d, low, late = world
    ai = FakeAI({a: 95, b: 90, c: 85, d: 80, low: 70, late: 99}, [pick(c)])
    with Session(db) as s:
        s.add(ProcedureState(procedure_id=b, status="no_go"))
        s.add(
            DailyPick(
                day=paris_today() - timedelta(days=1),
                rank=1,
                procedure_id=a,
                score=90,
                why="x",
                model="m",
            )
        )
        s.commit()
    run_picks(db, ai, settings=SETTINGS)
    final = ai.calls[-1][1]
    assert f"id {c} " in final and f"id {low} " in final
    assert f"id {a} " not in final and f"id {b} " not in final


def test_budget_and_empty_profile(db):
    ai = FakeAI({}, [])
    assert "empty" in run_picks(db, ai, settings=SETTINGS)["skipped"]
    assert "disabled" in run_picks(db, ai, settings=Settings(llm_daily_budget_usd=0))["skipped"]
    assert not ai.calls


def test_budget_stops_triage(db, world):
    with Session(db) as s:
        s.add(LlmUsage(day=paris_today(), model="m", purpose="x", cost_usd=1))
        s.commit()
    ai = FakeAI({}, [])
    stats = run_picks(db, ai, settings=SETTINGS)
    assert stats["triage"]["stopped"] and not ai.calls


def test_api_digest_and_featured(db, world, logged_in):
    a, b, c, *_ = world
    assert logged_in.get("/api/picks").json()["picks"] == []
    fits = dict.fromkeys(world, 40) | {a: 60, b: 95, c: 70}
    run_picks(db, FakeAI(fits, [pick(b), pick(a), pick(c)]), settings=SETTINGS)
    data = logged_in.get("/api/picks").json()
    assert data["is_today"] and [p["id"] for p in data["picks"]] == [b, a, c]
    assert data["knowledge"]["projects"] >= 3

    with Session(db) as s:
        user = s.scalar(select(User))
        search = SavedSearch(owner_id=user.id, name="Design", keywords={"any": ["design"]})
        empty = SavedSearch(owner_id=user.id, name="Vide", keywords={"any": []}, filters={})
        s.add_all([search, empty])
        s.flush()
        for pid, score in ((a, 80), (b, 78), (c, 40)):
            s.add(
                SearchMatch(
                    search_id=search.id,
                    procedure_id=pid,
                    score=score,
                    procedure_version=1,
                    search_version=1,
                )
            )
        s.commit()
        sid, vid = search.id, empty.id
        digest = build_digest(s, user, NOW, 40)
        _, html, txt = render(digest, SETTINGS, NOW)
    # 80 + 60 < 78 + 95: the agency's fit makes the difference.
    item = logged_in.get(f"/api/searches/{sid}/featured").json()["item"]
    assert item["id"] == b and item["fit"] == 95 and item["fit_reason"] == "proche"
    assert logged_in.get(f"/api/searches/{vid}/featured").json()["item"] is None
    assert [i.procedure_id for i in digest.picks] == [b, a, c]
    assert [x.name for x in digest.searches] == ["Design"]  # no topic: not in the e-mail
    assert "La sélection du jour" in html and "80 %" in html and "raison" in txt


def test_fit_is_refreshed_when_the_notice_changes(db, world):
    ai = FakeAI(dict.fromkeys(world, 20), [])
    run_picks(db, ai, settings=SETTINGS)
    with db.begin() as conn:
        conn.execute(
            text("UPDATE procedures SET version = version + 1 WHERE id = :i"), {"i": world[0]}
        )
    assert run_picks(db, ai, settings=SETTINGS)["triage"]["rated"] == 1
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(AgencyFit)) == 6
