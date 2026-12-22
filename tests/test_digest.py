"""Daily digest: content, schedule, escaping, sending (local SMTP server, no real e-mail)."""

from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email import policy as email_policy
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.test_dedup import add, notice, procedure_of
from veille.config import Settings
from veille.digest.build import build_digest
from veille.digest.send import SmtpSender, due_users, money, render, send_digests
from veille.models import (
    DigestSent,
    NoticeProcedureLink,
    ProcedureState,
    SavedSearch,
    SearchMatch,
    User,
)
from veille.pipeline.dedup import run_dedup
from veille.pipeline.matching import run_matching

PARIS = ZoneInfo("Europe/Paris")
# Tuesday 22/12/2026 07:05 Paris
NOW = datetime(2026, 12, 22, 7, 5, tzinfo=PARIS).astimezone(UTC)
SETTINGS = Settings(
    mail_from="veille@example.org", public_url="https://veille.example.org", digest_min_score=40
)


class FakeSender:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, msg):
        if self.fail:
            raise ConnectionRefusedError("smtp down")
        self.sent.append(msg)


@pytest.fixture
def world(db, make_user):
    deadline = NOW + timedelta(days=20)
    good = add(
        db,
        "boamp",
        notice(
            "26-1",
            title="Campagne de communication <script>x</script>",
            cpv_main="79340000",
            deadline_at=deadline,
            published_at=NOW - timedelta(hours=10),
        ),
    )
    weak = add(
        db,
        "boamp",
        notice(
            "26-2",
            title="Communication interne",
            cpv_main="79340000",
            deadline_at=deadline,
            published_at=NOW - timedelta(hours=9),
            buyer_siret_raw=None,
            buyer_name_raw="Ville B",
        ),
    )
    soon = add(
        db,
        "boamp",
        notice(
            "26-3",
            title="Communication événementielle",
            cpv_main="79340000",
            deadline_at=NOW + timedelta(days=3),
            published_at=NOW - timedelta(hours=8),
            buyer_siret_raw=None,
            buyer_name_raw="Ville C",
        ),
    )
    run_dedup(db)
    uid = make_user(name="Lucas Martin")
    with Session(db) as s:
        srch = SavedSearch(owner_id=uid, name="Communication", filters={"cpv": ["79340000"]})
        s.add(srch)
        s.commit()
        sid = srch.id
    run_matching(db)
    ids = {k: procedure_of(db, v).id for k, v in {"good": good, "weak": weak, "soon": soon}.items()}
    with Session(db) as s:
        s.execute(update(SearchMatch).values(first_matched_at=NOW - timedelta(hours=1)))
        for key, score in (("good", 90), ("weak", 15), ("soon", 60)):
            s.execute(
                update(SearchMatch)
                .where(SearchMatch.procedure_id == ids[key])
                .values(score=score, why=f"raison {key}", red_flags=["délai court"])
            )
        s.commit()
    return {"user": uid, "search": sid, **ids}


def test_content_sorting_and_low_scores(db, world):
    with Session(db) as s:
        d = build_digest(s, s.get(User, world["user"]), NOW, 40)
    [section] = d.searches
    assert [i.procedure_id for i in section.items] == [world["good"], world["soon"]]
    assert section.low_score_count == 1
    assert [i.procedure_id for i in d.deadlines] == [world["soon"]]
    assert d.new_count == 3


def test_html_escapes_third_party_text_and_has_links(db, world):
    with Session(db) as s:
        d = build_digest(s, s.get(User, world["user"]), NOW, 40)
    subject, html, text = render(d, SETTINGS, NOW)
    assert subject == "Veille du mardi 22 décembre 2026 : 3 nouveaux avis"
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html
    assert f"https://veille.example.org/procedures/{world['good']}" in html
    assert "Bonjour Lucas," in html and "90 %" in html and "Pourquoi" in html
    assert "1 autre résultat jugé peu pertinent" in html
    assert "Dates limites dans les 7 jours · 1" in html
    assert "Campagne de communication <script>x</script>" in text  # plain text is not HTML


def test_followup_section_for_procedures_marked_go(db, world):
    with Session(db) as s:
        # Existing links predate the last digest; only the corrigendum below is new.
        s.execute(update(NoticeProcedureLink).values(created_at=NOW - timedelta(hours=2)))
        s.add(ProcedureState(procedure_id=world["good"], status="go"))
        s.add(
            DigestSent(
                user_id=world["user"],
                digest_date=NOW.date(),
                status="sent",
                sent_at=NOW - timedelta(minutes=30),
                period_start=NOW - timedelta(days=1),
            )
        )
        s.commit()
    add(
        db,
        "boamp",
        notice(
            "26-9",
            notice_type="corrigendum",
            related_notice_ids=["26-1"],
            title="Campagne de communication",
            cpv_main="79340000",
            deadline_at=NOW + timedelta(days=40),
            published_at=NOW,
        ),
    )
    run_dedup(db)
    with Session(db) as s:
        d = build_digest(s, s.get(User, world["user"]), NOW + timedelta(hours=1), 40)
    [f] = d.followups
    assert f.procedure_id == world["good"]
    assert f.events == ["Rectificatif (date limite : " + f"{NOW + timedelta(days=40):%d/%m/%Y})"]


def test_no_go_is_hidden(db, world):
    with Session(db) as s:
        s.add(ProcedureState(procedure_id=world["soon"], status="no_go"))
        s.commit()
        d = build_digest(s, s.get(User, world["user"]), NOW, 40)
    assert world["soon"] not in [i.procedure_id for i in d.searches[0].items]
    assert d.deadlines == []


def test_schedule(db, world):
    with Session(db) as s:
        assert [u.id for u in due_users(s, NOW)] == [world["user"]]
        assert due_users(s, NOW - timedelta(hours=1)) == []  # 06:05: too early
        saturday = datetime(2026, 12, 26, 7, 5, tzinfo=PARIS)
        assert due_users(s, saturday) == []
        s.execute(update(User).values(digest_days=[6]))
        s.commit()
        assert len(due_users(s, saturday)) == 1


def test_send_once_per_day_and_retry_after_failure(db, world):
    failing = FakeSender(fail=True)
    assert send_digests(db, now=NOW, sender=failing, settings=SETTINGS)["failed"] == 1
    ok = FakeSender()
    assert send_digests(db, now=NOW + timedelta(hours=1), sender=ok, settings=SETTINGS)["sent"] == 1
    assert send_digests(db, now=NOW + timedelta(hours=2), sender=ok, settings=SETTINGS)["sent"] == 0
    with Session(db) as s:
        assert [r.status for r in s.scalars(select(DigestSent).order_by(DigestSent.id))] == [
            "failed",
            "sent",
        ]
    msg = ok.sent[0]
    assert msg["To"] == "Lucas Martin <alice@example.org>"
    assert msg.get_content_type() == "multipart/alternative"


def test_next_digest_only_lists_newer_matches(db, world):
    sender = FakeSender()
    send_digests(db, now=NOW, sender=sender, settings=SETTINGS)
    with Session(db) as s:
        d = build_digest(s, s.get(User, world["user"]), NOW + timedelta(days=1), 40)
    assert d.new_count == 0


def test_long_lists_are_capped(db, world):
    with Session(db) as s:
        d = build_digest(s, s.get(User, world["user"]), NOW, 0, max_items=1)
    [section] = d.searches
    assert len(section.items) == 1 and section.more_count == 2 and d.new_count == 3
    _, html, _ = render(d, SETTINGS, NOW)
    assert "Voir les 2 autres dans l'application" in html


def test_money_format():
    assert money(None) == "montant non publié"
    assert money(1_250_000) == "1,2 M€"  # Decimal rounds half to even
    assert money(1_350_000) == "1,4 M€"
    assert money(80000) == "80 k€"


def test_smtp_sender_end_to_end(db, world):
    from aiosmtpd.controller import Controller

    received = []

    class Handler:
        async def handle_DATA(self, server, session, envelope):
            received.append(envelope)
            return "250 OK"

    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    controller = Controller(Handler(), hostname="127.0.0.1", port=port)
    controller.start()
    try:
        settings = SETTINGS.model_copy(
            update={"smtp_host": "127.0.0.1", "smtp_port": port, "smtp_security": "none"}
        )
        stats = send_digests(db, now=NOW, sender=SmtpSender(settings), settings=settings)
    finally:
        controller.stop()
    assert stats["sent"] == 1
    [env] = received
    assert env.rcpt_tos == ["alice@example.org"] and env.mail_from == "veille@example.org"
    parsed = message_from_bytes(env.content, policy=email_policy.default)
    assert str(parsed["Subject"]) == "Veille du mardi 22 décembre 2026 : 3 nouveaux avis"


def test_zero_amount_is_not_published():
    assert money(0) == "montant non publié"


def test_off_topic_results_have_no_deadline_reminder(db, world):
    with Session(db) as s:
        s.execute(
            update(SearchMatch).where(SearchMatch.procedure_id == world["soon"]).values(score=10)
        )
        s.commit()
        assert build_digest(s, s.get(User, world["user"]), NOW, 40).deadlines == []


def test_since_repeats_what_was_already_sent(db, world):
    sender = FakeSender()
    send_digests(db, now=NOW, sender=sender, only_user_id=world["user"], settings=SETTINGS)
    with Session(db) as s:
        user = s.get(User, world["user"])
        assert build_digest(s, user, NOW, 40).new_count == 0
        again = build_digest(s, user, NOW, 40, since=NOW - timedelta(days=7))
        assert again.new_count == 3
