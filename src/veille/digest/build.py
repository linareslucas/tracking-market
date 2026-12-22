"""Build the daily digest content for one user (spec §7).

Sections:
1. per saved search: new matches since the last digest, sorted by score (best first);
   matches below `digest_min_score` are only counted;
2. "Suivi": procedures the team marked 'to_study' or 'go', or the user's favourites, that
   received a new notice since the last digest (corrigendum, award, cancellation, new deadline);
3. "Dates limites dans les 7 jours": open procedures the user follows or that matched one of
   their searches, not marked no-go.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from veille.models import (
    DailyPick,
    DigestSent,
    Favorite,
    Notice,
    NoticeProcedureLink,
    Procedure,
    ProcedureState,
    SavedSearch,
    SearchMatch,
    User,
)
from veille.pipeline.matching import search_has_topic

PARIS = ZoneInfo("Europe/Paris")
FOLLOWED_STATUSES = ("to_study", "go")
NOTICE_TYPE_LABELS = {
    "corrigendum": "Rectificatif",
    "award": "Attribution",
    "cancellation": "Annulation",
    "modification": "Modification",
    "contract_notice": "Avis de marché",
    "pin": "Pré-information",
}
DEFAULT_LOOKBACK = timedelta(days=3)


@dataclass
class DigestItem:
    procedure_id: int
    title: str
    buyer: str | None
    deadline_at: datetime | None
    estimated_value: Any
    departments: list[str]
    score: int | None = None
    summary: str | None = None
    why: str | None = None
    red_flags: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    url: str | None = None
    events: list[str] = field(default_factory=list)


@dataclass
class SearchSection:
    search_id: int
    name: str
    items: list[DigestItem]
    low_score_count: int
    unqualified: bool
    more_count: int = 0


@dataclass
class Digest:
    user: User
    period_start: datetime
    searches: list[SearchSection]
    followups: list[DigestItem]
    deadlines: list[DigestItem]
    picks: list[DigestItem] = field(default_factory=list)

    @property
    def new_count(self) -> int:
        return sum(len(s.items) + s.more_count + s.low_score_count for s in self.searches)

    @property
    def is_empty(self) -> bool:
        return not self.new_count and not self.followups and not self.deadlines

    def summary_items(self) -> dict[str, Any]:
        return {
            "new": {s.search_id: [i.procedure_id for i in s.items] for s in self.searches},
            "low_score": {s.search_id: s.low_score_count for s in self.searches},
            "picks": [i.procedure_id for i in self.picks],
            "followups": [i.procedure_id for i in self.followups],
            "deadlines": [i.procedure_id for i in self.deadlines],
        }


def _item(p: Procedure, m: SearchMatch | None = None) -> DigestItem:
    item = DigestItem(
        procedure_id=p.id,
        title=p.canonical_title or "(sans titre)",
        buyer=p.buyer_name,
        deadline_at=p.deadline_at,
        estimated_value=p.estimated_value,
        departments=p.departments,
        url=p.url,
    )
    if m is not None:
        item.score, item.summary, item.why = m.score, m.summary, m.why
        item.red_flags = list(m.red_flags or [])
        pf = m.prefilter or {}
        if pf.get("zone_unknown"):
            item.flags.append("zone non précisée")
    return item


def last_digest_at(session: Session, user: User, now: datetime) -> datetime:
    last = session.scalar(
        select(DigestSent.sent_at)
        .where(DigestSent.user_id == user.id, DigestSent.status == "sent")
        .order_by(DigestSent.sent_at.desc())
        .limit(1)
    )
    return last or (now - DEFAULT_LOOKBACK)


def visible_searches(session: Session, user: User) -> list[SavedSearch]:
    return list(
        session.scalars(
            select(SavedSearch)
            .where(
                SavedSearch.active.is_(True),
                # Without a topic it lists every open procedure: noise in an e-mail.
                search_has_topic(),
                or_(SavedSearch.owner_id == user.id, SavedSearch.shared.is_(True)),
            )
            .order_by(SavedSearch.name)
        )
    )


def todays_picks(session: Session, now: datetime) -> list[DigestItem]:
    """Sélection du jour of the current Paris day."""
    rows = session.execute(
        select(DailyPick, Procedure)
        .join(Procedure, Procedure.id == DailyPick.procedure_id)
        .where(DailyPick.day == now.astimezone(PARIS).date())
        .order_by(DailyPick.rank)
    ).all()
    out = []
    for pick, p in rows:
        item = _item(p)
        item.score, item.why, item.red_flags = pick.score, pick.why, list(pick.watch)
        out.append(item)
    return out


def build_digest(
    session: Session,
    user: User,
    now: datetime,
    min_score: int,
    max_items: int = 15,
    since: datetime | None = None,
) -> Digest:
    """`since`: include what was found from then on, even if already sent."""
    since = since or last_digest_at(session, user, now)
    searches = visible_searches(session, user)

    no_go = set(
        session.scalars(select(ProcedureState.procedure_id).where(ProcedureState.status == "no_go"))
    )

    sections: list[SearchSection] = []
    matched_ids: set[int] = set()
    for s in searches:
        rows = session.execute(
            select(SearchMatch, Procedure)
            .join(Procedure, Procedure.id == SearchMatch.procedure_id)
            .where(
                SearchMatch.search_id == s.id,
                SearchMatch.still_matches.is_(True),
                SearchMatch.first_matched_at > since,
                Procedure.status.in_(("open", "planned")),
            )
            .order_by(
                SearchMatch.score.desc().nulls_last(), Procedure.deadline_at.asc().nulls_last()
            )
        ).all()
        items, low = [], 0
        for m, p in rows:
            if p.id in no_go:
                continue
            if m.score is not None and m.score < min_score:
                low += 1
                continue
            items.append(_item(p, m))
        unqualified = any(m.score is None for m, _ in rows)
        more = max(0, len(items) - max_items)
        sections.append(SearchSection(s.id, s.name, items[:max_items], low, unqualified, more))
        matched_ids |= set(
            session.scalars(
                select(SearchMatch.procedure_id).where(
                    SearchMatch.search_id == s.id,
                    SearchMatch.still_matches.is_(True),
                    # A result the AI finds off-topic needs no deadline reminder.
                    or_(SearchMatch.score.is_(None), SearchMatch.score >= min_score),
                )
            )
        )

    followed = set(
        session.scalars(
            select(ProcedureState.procedure_id).where(ProcedureState.status.in_(FOLLOWED_STATUSES))
        )
    )
    followed |= set(
        session.scalars(select(Favorite.procedure_id).where(Favorite.user_id == user.id))
    )

    followups: list[DigestItem] = []
    if followed:
        events = session.execute(
            select(
                NoticeProcedureLink.procedure_id,
                Notice.notice_type,
                Notice.deadline_at,
                Notice.published_at,
            )
            .join(Notice, Notice.id == NoticeProcedureLink.notice_id)
            .where(
                NoticeProcedureLink.procedure_id.in_(followed),
                NoticeProcedureLink.reverted_at.is_(None),
                NoticeProcedureLink.created_at > since,
            )
            .order_by(Notice.published_at)
        ).all()
        by_proc: dict[int, list[str]] = {}
        for pid, ntype, deadline, _pub in events:
            label = NOTICE_TYPE_LABELS.get(ntype, ntype)
            if ntype == "corrigendum" and deadline:
                label += f" (date limite : {deadline:%d/%m/%Y})"
            by_proc.setdefault(pid, []).append(label)
        for p in session.scalars(select(Procedure).where(Procedure.id.in_(list(by_proc)))):
            item = _item(p)
            item.events = list(dict.fromkeys(by_proc[p.id]))
            followups.append(item)
        followups.sort(key=lambda i: i.title)

    horizon = now + timedelta(days=7)
    watch = (followed | matched_ids) - no_go
    deadlines: list[DigestItem] = []
    if watch:
        for p in session.scalars(
            select(Procedure)
            .where(
                Procedure.id.in_(list(watch)),
                Procedure.status == "open",
                Procedure.deadline_at > now,
                Procedure.deadline_at <= horizon,
            )
            .order_by(Procedure.deadline_at)
        ):
            deadlines.append(_item(p))

    return Digest(user, since, sections, followups, deadlines, todays_picks(session, now))
