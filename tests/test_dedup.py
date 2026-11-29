"""Deduplication tests: exact identifiers, references, fuzzy matching, merges, reversibility."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.conftest import FIXTURES
from veille.connectors.base import NormalizedNotice
from veille.connectors.boamp import parse_record
from veille.models import (
    DedupCandidate,
    Notice,
    NoticeProcedureLink,
    Procedure,
    ProcedureSource,
    RawDocument,
)
from veille.pipeline.dedup import run_dedup, score_candidate, unlink_notice
from veille.pipeline.ingest import upsert_notices

BOAMP = {
    r["idweb"]: r
    for r in json.loads((FIXTURES / "boamp" / "ods_records_sample_2026-11-27.json").read_text())
}
T0 = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)


def add(db, source: str, n: NormalizedNotice) -> int:
    with Session(db) as s:
        raw = RawDocument(
            source=source,
            source_id=n.source_notice_id,
            fetched_at=T0,
            content_hash=f"{source}{n.source_notice_id}".ljust(64, "0")[:64],
            content_type="application/json",
            storage_path="x",
            size_bytes=1,
        )
        s.add(raw)
        s.flush()
        upsert_notices(s, raw.id, source, [n])
        s.commit()
        return s.scalar(
            select(Notice.id).where(
                Notice.source == source, Notice.source_notice_id == n.source_notice_id
            )
        )


def notice(nid: str, **kw) -> NormalizedNotice:
    base = dict(
        source_notice_id=nid,
        notice_type="contract_notice",
        published_at=T0,
        title="Prestations de nettoyage des locaux administratifs",
        buyer_name_raw="Commune de Testville",
        buyer_siret_raw="21750001600019",
        contract_nature=["services"],
        cpv_main="90911200",
    )
    base.update(kw)
    return NormalizedNotice(**base)


def procedure_of(db, notice_id: int) -> Procedure:
    with Session(db) as s:
        pid = s.scalar(
            select(NoticeProcedureLink.procedure_id).where(
                NoticeProcedureLink.notice_id == notice_id,
                NoticeProcedureLink.reverted_at.is_(None),
            )
        )
        return s.get(Procedure, pid)


def link_of(db, notice_id: int) -> NoticeProcedureLink:
    with Session(db) as s:
        return s.scalar(
            select(NoticeProcedureLink).where(
                NoticeProcedureLink.notice_id == notice_id,
                NoticeProcedureLink.reverted_at.is_(None),
            )
        )


def test_boamp_and_ted_share_contract_folder_id(db):
    boamp = add(db, "boamp", parse_record(BOAMP["26-114503"]))  # JOUE award, services
    cfid = parse_record(BOAMP["26-114503"]).procedure_identifier
    ted = add(
        db,
        "ted",
        notice(
            "800001-2026",
            procedure_identifier=cfid.upper(),
            notice_type="award",
            title="Espaces verts",
        ),
    )
    stats = run_dedup(db)
    assert stats.exact == 1 and stats.new == 1
    p = procedure_of(db, boamp)
    assert procedure_of(db, ted).id == p.id
    # The TED notice is older, so it created the procedure; BOAMP joined it by identifier.
    assert link_of(db, ted).method == "new"
    assert link_of(db, boamp).method == "exact_id"
    assert p.status == "awarded"
    assert p.url.startswith("https://www.boamp.fr")  # French source preferred for display
    with Session(db) as s:
        sources = {
            ps.source
            for ps in s.scalars(select(ProcedureSource).where(ProcedureSource.procedure_id == p.id))
        }
    assert sources == {"boamp", "ted"}


def test_boamp_corrigendum_follows_annonce_lie_and_updates_deadline(db):
    initial = add(db, "boamp", notice("26-98620", deadline_at=T0 + timedelta(days=10)))
    rectif = add(
        db,
        "boamp",
        notice(
            "26-99999",
            notice_type="corrigendum",
            published_at=T0 + timedelta(days=2),
            related_notice_ids=["26-98620"],
            deadline_at=T0 + timedelta(days=40),
        ),
    )
    run_dedup(db)
    assert procedure_of(db, rectif).id == procedure_of(db, initial).id
    assert link_of(db, rectif).method == "related_notice"
    assert procedure_of(db, initial).deadline_at == T0 + timedelta(days=40)


def test_fuzzy_match_same_buyer_similar_title(db):
    a = add(db, "boamp", notice("26-000001", deadline_at=T0 + timedelta(days=30)))
    b = add(
        db,
        "platform_x",
        notice(
            "PX-1",
            title="Prestations de nettoyage de locaux administratifs",
            published_at=T0 + timedelta(days=1),
            deadline_at=T0 + timedelta(days=30),
        ),
    )
    stats = run_dedup(db)
    assert stats.fuzzy == 1
    assert procedure_of(db, a).id == procedure_of(db, b).id
    link = link_of(db, b)
    assert link.method == "fuzzy" and link.score >= 0.85
    assert set(link.reason) == {"title_sim", "buyer", "deadline", "cpv"}


def test_uncertain_match_goes_to_review_queue(db):
    add(db, "boamp", notice("26-000001", deadline_at=T0 + timedelta(days=30)))
    b = add(
        db,
        "platform_x",
        notice(
            "PX-1",
            title="Nettoyage des locaux administratifs et vitrerie",
            cpv_main="90911000",
            deadline_at=T0 + timedelta(days=32),
        ),
    )
    stats = run_dedup(db)
    assert stats.new == 2 and stats.review == 1
    with Session(db) as s:
        cand = s.scalar(select(DedupCandidate))
        assert cand.notice_id == b and cand.status == "pending"
        assert 0.65 <= cand.score < 0.85


def test_different_buyer_never_matches(db):
    add(db, "boamp", notice("26-000001"))
    add(
        db,
        "platform_x",
        notice("PX-1", buyer_siret_raw="20006001000085", buyer_name_raw="Mauges Communauté"),
    )
    stats = run_dedup(db)
    assert stats.new == 2 and stats.fuzzy == 0 and stats.review == 0


def test_conflicting_contract_folder_ids_block_fuzzy(db):
    add(db, "ted", notice("1-2026", procedure_identifier="aaaa"))
    add(db, "ted", notice("2-2026", procedure_identifier="bbbb"))
    stats = run_dedup(db)
    assert stats.new == 2 and stats.fuzzy == 0


def test_notice_bridging_two_procedures_merges_them(db):
    a = add(db, "boamp", notice("26-000001", title="Objet A"))
    b = add(
        db,
        "ted",
        notice(
            "9-2026",
            title="Objet B tout autre",
            procedure_identifier="cf-1",
            buyer_siret_raw=None,
            buyer_name_raw="Autre",
        ),
    )
    run_dedup(db)
    assert procedure_of(db, a).id != procedure_of(db, b).id
    bridge = add(
        db,
        "boamp",
        notice(
            "26-000002",
            notice_type="corrigendum",
            procedure_identifier="cf-1",
            related_notice_ids=["26-000001"],
        ),
    )
    stats = run_dedup(db)
    assert stats.merged == 1
    p = procedure_of(db, a)
    assert procedure_of(db, b).id == p.id == procedure_of(db, bridge).id
    assert p.notice_count == 3
    assert link_of(db, b).method == "merge"


def test_manual_unlink_is_respected(db):
    boamp = add(db, "boamp", notice("26-000001", procedure_identifier="cf-9"))
    ted = add(db, "ted", notice("9-2026", procedure_identifier="cf-9"))
    run_dedup(db)
    original = procedure_of(db, ted).id
    with Session(db) as s:
        unlink_notice(s, ted, "wrong merge, reviewed by Lucas")
        s.commit()
    run_dedup(db)
    assert procedure_of(db, ted).id != original
    assert procedure_of(db, boamp).id == original
    with Session(db) as s:
        history = s.scalars(
            select(NoticeProcedureLink)
            .where(NoticeProcedureLink.notice_id == ted)
            .order_by(NoticeProcedureLink.id)
        ).all()
    assert [h.reverted_reason is not None for h in history] == [True, False]
    assert history[0].reverted_reason.startswith("manual:")


@pytest.mark.parametrize(
    ("types", "outcome", "expected"),
    [
        (["pin"], None, "planned"),
        (["contract_notice"], None, "open"),
        (["contract_notice", "cancellation"], None, "cancelled"),
        (["contract_notice", "award"], "unsuccessful", "unsuccessful"),
        (["contract_notice", "award"], "awarded", "awarded"),
    ],
)
def test_status(db, types, outcome, expected):
    for i, t in enumerate(types):
        add(
            db,
            "boamp",
            notice(
                f"26-00000{i}",
                notice_type=t,
                procedure_identifier="cf-s",
                deadline_at=datetime.now(UTC) + timedelta(days=5),
                payload={"award_outcome": outcome} if t == "award" else {},
            ),
        )
    run_dedup(db)
    with Session(db) as s:
        assert (
            s.scalar(select(Procedure.status).where(Procedure.merged_into_id.is_(None))) == expected
        )


def test_out_of_scope_notices_get_no_procedure(db):
    add(db, "boamp", notice("26-000001", contract_nature=["works"], cpv_main="45233140"))
    assert run_dedup(db).processed == 0


def test_rerun_is_idempotent(db):
    add(db, "boamp", notice("26-000001"))
    run_dedup(db)
    assert run_dedup(db).processed == 0


def test_score_weights():
    assert score_candidate(1, 1, 1, 1) == 1.0
    assert score_candidate(0.9, 1, 0.5, 1) == pytest.approx(0.88)


def test_procedure_gets_buyer_organization(db):
    from veille.models import Organization

    n1 = add(db, "boamp", notice("26-000001"))
    n2 = add(
        db,
        "boamp",
        notice(
            "26-000002",
            buyer_siret_raw=None,
            title="Autre chose",
            buyer_name_raw="Syndicat des eaux",
        ),
    )
    run_dedup(db)
    with Session(db) as s:
        p1 = procedure_of(db, n1)
        assert s.get(Organization, p1.buyer_id).siret == "21750001600019"
        p2 = procedure_of(db, n2)
        org = s.get(Organization, p2.buyer_id)
        assert org.siret is None and org.normalized_name == "syndicat eaux"


def test_relaunch_goes_to_review_not_auto_link(db):
    add(db, "boamp", notice("26-000001", deadline_at=T0 + timedelta(days=30)))
    relaunch = add(
        db,
        "boamp",
        notice(
            "26-000050", published_at=T0 + timedelta(days=42), deadline_at=T0 + timedelta(days=72)
        ),
    )
    stats = run_dedup(db)
    assert stats.fuzzy == 0 and stats.new == 2 and stats.review == 1
    with Session(db) as s:
        cand = s.scalar(select(DedupCandidate))
        assert cand.notice_id == relaunch and cand.features["possible_relaunch"] is True
