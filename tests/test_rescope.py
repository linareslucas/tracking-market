from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_dedup import add, notice, procedure_of
from veille.models import Notice, NoticeProcedureLink
from veille.pipeline.dedup import run_dedup
from veille.pipeline.rescope import rescope


def test_rescope_detaches_notices_that_left_the_scope(db):
    services = add(db, "boamp", notice("26-000001", procedure_identifier="cf-1"))
    other = add(db, "ted", notice("2-2026", procedure_identifier="cf-1"))
    run_dedup(db)
    pid = procedure_of(db, services).id
    # Simulate a notice stored under the old rule (kept for its secondary services nature).
    with Session(db) as s:
        n = s.get(Notice, other)
        n.contract_nature = ["supplies"]
        n.cpv_main = "30195200"
        n.payload_json = {
            **n.payload_json,
            "contract_nature_additional": ["services"],
            "_scope_rule": "additional_nature_services",
        }
        s.commit()
    stats = rescope(db)
    assert stats["now_excluded"] == 1 and stats["detached"] == 1
    with Session(db) as s:
        n = s.get(Notice, other)
        assert not n.in_scope
        assert n.excluded_reason == "nature_supplies_with_additional_services"
        link = s.scalar(select(NoticeProcedureLink).where(NoticeProcedureLink.notice_id == other))
        assert link.reverted_reason == "rule: out of scope after rescope"
    assert procedure_of(db, services).id == pid
    assert procedure_of(db, services).notice_count == 1
    assert rescope(db)["now_excluded"] == 0  # idempotent
    assert run_dedup(db).processed == 0  # excluded notices are not re-linked
