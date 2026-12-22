"""LLM qualification: caching, budget, errors, prompt content (no real API calls)."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_dedup import add, notice, procedure_of
from veille.config import Settings
from veille.llm.qualify import (
    AnthropicQualifier,
    CallUsage,
    Qualification,
    QualificationError,
    run_qualification,
)
from veille.models import LlmUsage, MatchFeedback, Procedure, SavedSearch, SearchMatch
from veille.pipeline.dedup import run_dedup
from veille.pipeline.matching import run_matching

SOON = datetime.now(UTC) + timedelta(days=30)
SETTINGS = Settings(llm_daily_budget_usd=1.0, llm_model="claude-haiku-5-5")


class FakeQualifier:
    def __init__(self, cost_tokens=(3000, 400), fail_on=None):
        self.calls = []
        self.cost_tokens = cost_tokens
        self.fail_on = fail_on

    def __call__(self, system, user_text):
        self.calls.append((system, user_text))
        if self.fail_on and self.fail_on in user_text:
            raise QualificationError("refused (test)")
        score = 85 if "communication" in user_text.lower() else 20
        usage = CallUsage("claude-haiku-5-5", *self.cost_tokens)
        return Qualification(
            score=score,
            summary="Objet : x\nAcheteur : y\nMontant et date limite : z",
            why="parce que",
            red_flags=["visite obligatoire"],
        ), usage


@pytest.fixture
def matched(db, make_user):
    a = add(
        db,
        "boamp",
        notice(
            "26-1",
            title="Prestations de communication",
            cpv_main="79340000",
            deadline_at=SOON,
            description="Campagnes et identité visuelle",
        ),
    )
    b = add(
        db,
        "boamp",
        notice(
            "26-2",
            title="Plan de communication interne",
            cpv_main="79340000",
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="Ville B",
        ),
    )
    run_dedup(db)
    uid = make_user()
    with Session(db) as s:
        srch = SavedSearch(
            owner_id=uid,
            name="Com",
            nl_description="Communication publique",
            filters={"cpv": ["79340000"]},
            keywords={"any": ["communication"]},
        )
        s.add(srch)
        s.commit()
        sid = srch.id
    run_matching(db)
    return {"search": sid, "a": procedure_of(db, a).id, "b": procedure_of(db, b).id}


def matches(db, sid):
    with Session(db) as s:
        return {
            m.procedure_id: m
            for m in s.scalars(select(SearchMatch).where(SearchMatch.search_id == sid))
        }


def test_qualifies_and_caches(db, matched):
    fake = FakeQualifier()
    stats = run_qualification(db, fake, settings=SETTINGS)
    assert stats["qualified"] == 2 and stats["errors"] == 0
    m = matches(db, matched["search"])[matched["a"]]
    assert m.score == 85 and m.red_flags == ["visite obligatoire"]
    assert m.qualification_model == "claude-haiku-5-5/q1"
    # Nothing changed: no new call.
    assert run_qualification(db, fake, settings=SETTINGS)["qualified"] == 0
    assert len(fake.calls) == 2
    with Session(db) as s:
        usage = s.scalar(select(LlmUsage))
        assert usage.calls == 2 and usage.input_tokens == 6000
        assert usage.cost_usd == Decimal("0.001000")  # 2 x (3000*0.10 + 400*0.50)/1e6


def test_requalifies_when_procedure_or_search_changes(db, matched):
    fake = FakeQualifier()
    run_qualification(db, fake, settings=SETTINGS)
    with Session(db) as s:
        s.get(Procedure, matched["a"]).version += 1
        s.commit()
    assert run_qualification(db, fake, settings=SETTINGS)["qualified"] == 1
    with Session(db) as s:
        s.get(SavedSearch, matched["search"]).version += 1
        s.commit()
    assert run_qualification(db, fake, settings=SETTINGS)["qualified"] == 2


def test_daily_budget_stops_calls(db, matched):
    expensive = FakeQualifier(cost_tokens=(5_000_000, 0))  # $0.50 per call
    stats = run_qualification(db, expensive, settings=Settings(llm_daily_budget_usd=0.4))
    assert stats["qualified"] == 1 and stats["skipped"] == "daily budget reached"


def test_errors_are_recorded_and_do_not_stop_the_run(db, matched):
    fake = FakeQualifier(fail_on="interne")
    stats = run_qualification(db, fake, settings=SETTINGS)
    assert stats == {**stats, "qualified": 1, "errors": 1}
    m = matches(db, matched["search"])[matched["b"]]
    assert m.score is None and "refused" in m.qualification_error


def test_skipped_without_api_key(db, matched, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert run_qualification(db, settings=SETTINGS)["skipped"] == "no ANTHROPIC_API_KEY"


def test_prompt_content_and_feedback_examples(db, matched, make_user):
    with Session(db) as s:
        uid = s.scalar(select(SavedSearch.owner_id))
        s.add(
            MatchFeedback(
                user_id=uid,
                search_id=matched["search"],
                procedure_id=matched["b"],
                relevant=False,
                note="communication interne : hors cible",
            )
        )
        s.commit()
    fake = FakeQualifier()
    run_qualification(db, fake, settings=SETTINGS)
    system, user_text = fake.calls[0]
    assert "Barème du score" in system[0]["text"]
    search_text = system[1]["text"]
    assert system[1]["cache_control"] == {"type": "ephemeral"}
    assert "Codes CPV suivis : 79340000 (Services de publicité et de marketing)" in search_text
    assert (
        "[NON PERTINENT] Plan de communication interne — communication interne : hors cible"
        in search_text
    )
    assert "Titre : " in user_text and "Date limite de réponse : " in user_text


def test_anthropic_qualifier_request_and_parsing():
    q = AnthropicQualifier(SETTINGS)
    sent = {}

    def create(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[
                SimpleNamespace(
                    type="text",
                    text=json.dumps({"score": 140, "summary": "a", "why": "b", "red_flags": []}),
                )
            ],
            usage=SimpleNamespace(
                input_tokens=1000,
                output_tokens=200,
                cache_read_input_tokens=500,
                cache_creation_input_tokens=0,
            ),
        )

    q.client = SimpleNamespace(messages=SimpleNamespace(create=create))
    result, usage = q([{"type": "text", "text": "s"}], "u")
    assert result.score == 100  # clamped
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["output_config"]["effort"] == "low"
    assert usage.cost_usd == (
        Decimal(1000) * Decimal("0.10")
        + Decimal(500) * Decimal("0.01")
        + Decimal(200) * Decimal("0.50")
    ) / Decimal(1_000_000)


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_anthropic_qualifier_bad_stop_reasons(reason):
    q = AnthropicQualifier(SETTINGS)
    q.client = SimpleNamespace(
        messages=SimpleNamespace(
            create=lambda **k: SimpleNamespace(
                stop_reason=reason,
                content=[],
                stop_details=None,
                usage=SimpleNamespace(
                    input_tokens=1,
                    output_tokens=1,
                    cache_read_input_tokens=0,
                    cache_creation_input_tokens=0,
                ),
            )
        )
    )
    with pytest.raises(QualificationError):
        q([], "u")
