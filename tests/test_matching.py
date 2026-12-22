"""Saved-search pre-selection on real-shaped procedures."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_dedup import add, notice, procedure_of
from veille.models import Procedure, SavedSearch, SearchMatch, Synonym
from veille.pipeline.dedup import run_dedup
from veille.pipeline.matching import SearchFilters, cpv_prefix, run_matching

SOON = datetime.now(UTC) + timedelta(days=30)


@pytest.fixture
def corpus(db):
    """Open procedures with varied subjects, places and amounts."""
    n = {}
    n["com"] = add(
        db,
        "boamp",
        notice(
            "26-1",
            title="Prestations de communication et de création graphique",
            description="Campagnes d'information pour la collectivité",
            cpv_main="79340000",
            departments=["35"],
            estimated_value=Decimal("80000"),
            deadline_at=SOON,
            buyer_name_raw="Rennes Métropole",
            buyer_siret_raw="24350013900189",
        ),
    )
    n["print"] = add(
        db,
        "boamp",
        notice(
            "26-2",
            title="Impression de documents de communication",
            cpv_main="79810000",
            departments=["35"],
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="Ville B",
        ),
    )
    n["event"] = add(
        db,
        "boamp",
        notice(
            "26-3",
            title="Organisation d'événements institutionnels",
            cpv_main="79952000",
            departments=["75"],
            estimated_value=Decimal("500000"),
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="Ministère X",
        ),
    )
    n["mislabelled"] = add(
        db,
        "boamp",
        notice(
            "26-4",
            title="Accompagnement en communication digitale",
            cpv_main="72000000",
            departments=[],
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="Commune C",
        ),
    )
    n["closing"] = add(
        db,
        "boamp",
        notice(
            "26-5",
            title="Création graphique de supports",
            cpv_main="79822500",
            departments=["35"],
            deadline_at=datetime.now(UTC) + timedelta(days=3),
            buyer_siret_raw=None,
            buyer_name_raw="Commune D",
        ),
    )
    run_dedup(db)
    return {k: procedure_of(db, v).id for k, v in n.items()}


def search(db, make_user, **kw) -> int:
    from veille.models import User

    with Session(db) as s:
        uid = s.scalar(select(User.id).limit(1)) or make_user()
    with Session(db) as s:
        obj = SavedSearch(
            owner_id=uid,
            name=kw.pop("name", "S"),
            filters=kw.pop("filters", {}),
            keywords=kw.pop("keywords", {}),
            **kw,
        )
        s.add(obj)
        s.commit()
        return obj.id


def matched(db, sid) -> set[int]:
    with Session(db) as s:
        return set(
            s.scalars(
                select(SearchMatch.procedure_id).where(
                    SearchMatch.search_id == sid, SearchMatch.still_matches.is_(True)
                )
            )
        )


def test_cpv_hierarchy(db, make_user, corpus):
    sid = search(db, make_user, filters={"cpv": ["79340000"]})
    run_matching(db)
    assert matched(db, sid) == {corpus["com"]}
    assert cpv_prefix("79000000") == "79%" and cpv_prefix("79341000") == "79341%"


def test_keywords_catch_a_mislabelled_cpv(db, make_user, corpus):
    sid = search(db, make_user, filters={"cpv": ["79340000"]}, keywords={"any": ["communication"]})
    run_matching(db)
    # 'print' and 'mislabelled' mention communication; the CPV alone would miss 'mislabelled'
    assert matched(db, sid) == {corpus["com"], corpus["print"], corpus["mislabelled"]}


def test_exclude_and_required_keywords(db, make_user, corpus):
    excl = search(db, make_user, keywords={"any": ["communication"], "exclude": ["impression"]})
    req = search(db, make_user, keywords={"all": ["création graphique", "communication"]})
    run_matching(db)
    assert matched(db, excl) == {corpus["com"], corpus["mislabelled"]}
    # both expressions required: only 'com' has "création graphique" AND "communication"
    assert matched(db, req) == {corpus["com"]}


def test_accents_and_stemming(db, make_user, corpus):
    sid = search(db, make_user, keywords={"any": ["evenement"]})  # no accent, singular
    run_matching(db)
    assert matched(db, sid) == {corpus["event"]}


def test_synonyms(db, make_user, corpus):
    with Session(db) as s:
        s.add(Synonym(term="évènementiel", variants=["événement", "salon"]))
        s.commit()
    sid = search(db, make_user, keywords={"any": ["évènementiel"]})
    run_matching(db)
    assert matched(db, sid) == {corpus["event"]}


def test_zone_amount_and_deadline_filters(db, make_user, corpus):
    sid = search(
        db,
        make_user,
        filters={"regions": ["53"], "amount_max": 100000, "min_days_left": 10},
        keywords={"any": ["communication", "graphique"]},
    )
    run_matching(db)
    got = matched(db, sid)
    assert corpus["event"] not in got  # Paris, 500 k€
    assert corpus["closing"] not in got  # 3 days left
    assert {corpus["com"], corpus["print"]} <= got
    assert corpus["mislabelled"] in got  # no département: kept, flagged
    with Session(db) as s:
        flags = s.scalar(
            select(SearchMatch.prefilter).where(
                SearchMatch.search_id == sid, SearchMatch.procedure_id == corpus["mislabelled"]
            )
        )
    assert flags["zone_unknown"] and flags["amount_unknown"] and flags["keywords"]


def test_buyer_filters(db, make_user, corpus):
    inc = search(db, make_user, filters={"buyers_include": ["rennes"]})
    exc = search(db, make_user, filters={"buyers_exclude": ["24350013900189", "ministère"]})
    run_matching(db)
    assert matched(db, inc) == {corpus["com"]}  # name fragment, accent/case-insensitive
    assert matched(db, exc) == set(corpus.values()) - {corpus["com"], corpus["event"]}


def test_rerun_is_idempotent_and_tracks_dropouts(db, make_user, corpus):
    sid = search(db, make_user, keywords={"any": ["communication"]})
    first = run_matching(db)[sid]
    assert first["new"] == 3
    again = run_matching(db)[sid]
    assert again == {"matched": 3, "new": 0, "no_longer_matching": 0}
    with Session(db) as s:
        s.get(SavedSearch, sid).keywords = {"any": ["événement"]}
        s.commit()
    third = run_matching(db)[sid]
    assert third["no_longer_matching"] == 3 and third["new"] == 1


def test_validation():
    with pytest.raises(ValidationError):
        SearchFilters(cpv=["123"])
    with pytest.raises(ValidationError):
        SearchFilters(departments=["XX"])
    assert SearchFilters(departments=["1"]).departments == ["01"]


def test_keyword_tsquery():
    from veille.pipeline.matching import keyword_tsquery

    assert keyword_tsquery("Créations graphiques") == "creation:* <-> graphique:*"
    assert keyword_tsquery("bus") == "bus:*"  # short words keep their final s
    with pytest.raises(ValueError):
        keyword_tsquery(" -- ")


def test_communication_does_not_match_commune(db, make_user):
    add(
        db,
        "boamp",
        notice(
            "26-9",
            title="Collecte des déchets de la Communauté de communes",
            cpv_main="90511000",
            deadline_at=SOON,
        ),
    )
    add(
        db,
        "boamp",
        notice(
            "26-8",
            title="Plan de communications",
            cpv_main="79340000",
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="Ville Z",
        ),
    )
    run_dedup(db)
    sid = search(db, make_user, keywords={"any": ["communication"]})
    run_matching(db)
    with Session(db) as s:
        titles = set(
            s.scalars(
                select(Procedure.canonical_title)
                .join(SearchMatch, SearchMatch.procedure_id == Procedure.id)
                .where(SearchMatch.search_id == sid)
            )
        )
    assert titles == {"Plan de communications"}


def test_open_procedure_with_passed_deadline_is_not_selected(db, make_user):
    from veille.pipeline.dedup import close_expired

    add(
        db,
        "boamp",
        notice(
            "26-7",
            title="Communication passée",
            cpv_main="79340000",
            deadline_at=datetime.now(UTC) + timedelta(days=5),
        ),
    )
    run_dedup(db)
    with Session(db) as s:  # simulate time passing: deadline now in the past, status still open
        p = s.scalar(select(Procedure))
        p.deadline_at = datetime.now(UTC) - timedelta(days=1)
        s.commit()
    sid = search(db, make_user, filters={"cpv": ["79340000"]})
    run_matching(db)
    assert matched(db, sid) == set()
    assert close_expired(db) == 1
    with Session(db) as s:
        assert s.scalar(select(Procedure.status)) == "closed"
