"""Deduplication report for manual validation (spec §9 phase 1 acceptance)."""

import csv
import random
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from veille.models import DedupCandidate, Notice, NoticeProcedureLink, Procedure

COLUMNS = [
    "group",
    "kind",
    "procedure_id",
    "link_method",
    "link_score",
    "source",
    "source_notice_id",
    "notice_type",
    "published",
    "title",
    "buyer",
    "buyer_siret",
    "deadline",
    "cpv",
    "procedure_identifier",
    "url",
    "verdict_ok_ko",
    "comment",
]


def _rows_for_procedure(session: Session, group: str, kind: str, pid: int) -> list[dict]:
    q = (
        select(Notice, NoticeProcedureLink)
        .join(NoticeProcedureLink, NoticeProcedureLink.notice_id == Notice.id)
        .where(NoticeProcedureLink.procedure_id == pid, NoticeProcedureLink.reverted_at.is_(None))
        .order_by(Notice.published_at)
    )
    return [_row(group, kind, pid, n, link.method, link.score) for n, link in session.execute(q)]


def _row(group, kind, pid, n: Notice, method, score) -> dict:
    return {
        "group": group,
        "kind": kind,
        "procedure_id": pid,
        "link_method": method,
        "link_score": f"{score:.3f}" if score is not None else "",
        "source": n.source,
        "source_notice_id": n.source_notice_id,
        "notice_type": n.notice_type,
        "published": n.published_at.date().isoformat() if n.published_at else "",
        "title": (n.title or "")[:200],
        "buyer": n.buyer_name_raw or "",
        "buyer_siret": n.buyer_siret_raw or "",
        "deadline": n.deadline_at.isoformat() if n.deadline_at else "",
        "cpv": n.cpv_main or "",
        "procedure_identifier": n.procedure_identifier or "",
        "url": n.url or "",
        "verdict_ok_ko": "",
        "comment": "",
    }


def build_report(engine: Engine, out_dir: Path, per_method: int = 25, seed: int = 42) -> dict:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    rows: list[dict] = []
    with Session(engine) as s:
        stats = {
            "procedures": s.scalar(
                select(func.count())
                .select_from(Procedure)
                .where(Procedure.merged_into_id.is_(None), Procedure.notice_count > 0)
            ),
            "links_by_method": dict(
                Counter(
                    dict(
                        s.execute(
                            select(NoticeProcedureLink.method, func.count())
                            .where(NoticeProcedureLink.reverted_at.is_(None))
                            .group_by(NoticeProcedureLink.method)
                        ).all()
                    )
                )
            ),
            "review_pending": s.scalar(
                select(func.count())
                .select_from(DedupCandidate)
                .where(DedupCandidate.status == "pending")
            ),
            "source_combinations": dict(
                s.execute(
                    text(
                        "SELECT combo, count(*) FROM (SELECT procedure_id,"
                        " string_agg(source, ' + ' ORDER BY source) AS combo"
                        " FROM procedure_sources GROUP BY procedure_id) x"
                        " GROUP BY combo ORDER BY 2 DESC"
                    )
                ).all()
            ),
        }
        group = 0
        for method in ("exact_id", "related_notice", "fuzzy", "merge"):
            pids = s.scalars(
                select(NoticeProcedureLink.procedure_id)
                .where(
                    NoticeProcedureLink.method == method, NoticeProcedureLink.reverted_at.is_(None)
                )
                .distinct()
            ).all()
            for pid in rng.sample(list(pids), min(per_method, len(pids))):
                group += 1
                rows += _rows_for_procedure(s, f"G{group:03d}", f"linked:{method}", pid)
        candidates = s.scalars(
            select(DedupCandidate)
            .where(DedupCandidate.status == "pending")
            .order_by(DedupCandidate.score.desc())
            .limit(per_method)
        ).all()
        for cand in candidates:
            group += 1
            n = s.get(Notice, cand.notice_id)
            rows.append(
                _row(
                    f"G{group:03d}",
                    "review:candidate_notice",
                    cand.procedure_id,
                    n,
                    "candidate",
                    cand.score,
                )
            )
            rows += _rows_for_procedure(
                s, f"G{group:03d}", "review:existing_procedure", cand.procedure_id
            )
    csv_path = out_dir / f"dedup_sample_{stamp}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    return {"csv": str(csv_path), "groups": group, "rows": len(rows), **stats}
