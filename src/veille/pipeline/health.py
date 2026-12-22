"""Connector health and alerts (spec §8).

Alert when a connector's last run failed, or when the items collected over the last 24 h fall
under 30 % of its average daily volume over the previous 7 days (a sign that a source changed
its format). TED publishes no OJ S issue on weekends, so its volume is only checked on
weekdays.
"""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from veille.config import Settings, get_settings
from veille.logging import get_logger
from veille.models import ConnectorRun, User

log = get_logger(__name__)
PARIS = ZoneInfo("Europe/Paris")
LOW_VOLUME_RATIO = 0.30
MIN_AVERAGE_FOR_ALERT = 5  # below this, daily volume is too noisy to judge
WEEKDAY_ONLY = {"ted"}
MONITORED = ("boamp", "ted", "decp")


def _local_day(dt: datetime) -> date:
    return dt.astimezone(PARIS).date()


def connector_health(session: Session, now: datetime | None = None, days: int = 14) -> list[dict]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    runs = session.scalars(
        select(ConnectorRun)
        .where(ConnectorRun.started_at >= since, ConnectorRun.connector.in_(MONITORED))
        .order_by(ConnectorRun.started_at)
    ).all()
    by_connector: dict[str, list[ConnectorRun]] = defaultdict(list)
    for r in runs:
        by_connector[r.connector].append(r)

    out = []
    for name in MONITORED:
        items = by_connector.get(name, [])
        series: dict[date, dict[str, int]] = defaultdict(
            lambda: {"fetched": 0, "new": 0, "failed": 0, "runs": 0, "failed_runs": 0}
        )
        for r in items:
            day = series[_local_day(r.started_at)]
            day["fetched"] += r.items_fetched
            day["new"] += r.items_new
            day["failed"] += r.items_failed
            day["runs"] += 1
            day["failed_runs"] += int(r.status in ("failed", "interrupted"))
        last = session.scalar(
            select(ConnectorRun)
            .where(ConnectorRun.connector == name)
            .order_by(ConnectorRun.started_at.desc())
            .limit(1)
        )
        last_success = session.scalar(
            select(ConnectorRun.ended_at)
            .where(ConnectorRun.connector == name, ConnectorRun.status.in_(("success", "partial")))
            .order_by(ConnectorRun.started_at.desc())
            .limit(1)
        )

        # Volume check on incremental runs only (a backfill would inflate the baseline).
        incr = [r for r in items if r.mode == "incremental"]
        last_24h = sum(r.items_fetched for r in incr if r.started_at >= now - timedelta(days=1))
        window = [
            r for r in incr if now - timedelta(days=8) <= r.started_at < now - timedelta(days=1)
        ]
        per_day: dict[date, int] = defaultdict(int)
        for r in window:
            per_day[_local_day(r.started_at)] += r.items_fetched
        if name in WEEKDAY_ONLY:
            per_day = {d: v for d, v in per_day.items() if d.weekday() < 5}
        average = sum(per_day.values()) / len(per_day) if per_day else None

        alerts = []
        if last is not None and last.status in ("failed", "interrupted"):
            alerts.append(
                {"kind": "failed", "message": f"dernière exécution en échec ({last.status})"}
            )
        expected_today = not (name in WEEKDAY_ONLY and _local_day(now).weekday() >= 5)
        if (
            expected_today
            and average is not None
            and average >= MIN_AVERAGE_FOR_ALERT
            and last_24h < LOW_VOLUME_RATIO * average
        ):
            alerts.append(
                {
                    "kind": "low_volume",
                    "message": f"{last_24h} éléments en 24 h contre {average:.0f} "
                    "en moyenne sur 7 jours (moins de 30 %)",
                }
            )
        out.append(
            {
                "connector": name,
                "last_run": None
                if last is None
                else {
                    "status": last.status,
                    "mode": last.mode,
                    "started_at": last.started_at,
                    "ended_at": last.ended_at,
                    "items_fetched": last.items_fetched,
                    "items_new": last.items_new,
                    "items_failed": last.items_failed,
                    "error": (last.error_log or "")[:500] or None,
                },
                "last_success_at": last_success,
                "last_24h": last_24h,
                "average_7d": average,
                "series": [{"day": d.isoformat(), **v} for d, v in sorted(series.items())],
                "alerts": alerts,
            }
        )
    return out


DASHBOARD_SQL = {
    "procedures_open": "SELECT count(*) FROM procedures WHERE merged_into_id IS NULL "
    "AND notice_count > 0 AND status IN ('open', 'planned')",
    "procedures_total": "SELECT count(*) FROM procedures WHERE merged_into_id IS NULL "
    "AND notice_count > 0",
    "review_pending": "SELECT count(*) FROM dedup_candidates WHERE status = 'pending'",
    "matches_7d": "SELECT count(*) FROM search_matches WHERE first_matched_at > now() - "
    "interval '7 days'",
}


def dashboard(session: Session) -> dict[str, Any]:
    from veille.pipeline.quality import QUERIES

    def rows(sql: str) -> list[dict[str, Any]]:
        return [dict(r._mapping) for r in session.execute(text(sql))]

    return {
        "connectors": connector_health(session),
        "totals": {k: session.scalar(text(v)) for k, v in DASHBOARD_SQL.items()},
        "parse_rate": rows(QUERIES["parse_rate"]),
        "coverage": rows(QUERIES["procedure_sources"]),
        "boamp_joue_on_ted": rows(QUERIES["boamp_joue_on_ted"]),
        "scope_audit_30d": rows("""
            SELECT coalesce(excluded_reason, 'retenu') AS reason, count(*) AS n
            FROM notices WHERE published_at > now() - interval '30 days'
            GROUP BY 1 ORDER BY 2 DESC"""),
        "llm_usage_30d": rows("""
            SELECT day, sum(calls) AS calls, sum(input_tokens) AS input_tokens,
                   sum(output_tokens) AS output_tokens, sum(cost_usd) AS cost_usd
            FROM llm_usage WHERE day > current_date - 30 GROUP BY day ORDER BY day"""),
        "digests_14d": rows("""
            SELECT digest_date AS day, status, count(*) AS n FROM digests_sent
            WHERE digest_date > current_date - 14 GROUP BY 1, 2 ORDER BY 1"""),
    }


def send_alerts(
    engine: Engine,
    *,
    sender: Any = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """E-mail the administrators when a connector needs attention (once a day)."""
    from email.message import EmailMessage
    from email.utils import formataddr

    s = settings or get_settings()
    with Session(engine) as session:
        problems = [c for c in connector_health(session, now) if c["alerts"]]
        admins = session.scalars(
            select(User).where(User.is_admin.is_(True), User.is_active.is_(True))
        ).all()
        if not problems or not admins:
            return {"alerts": len(problems), "sent": 0}
        lines = ["Bonjour,", "", "Un ou plusieurs connecteurs demandent une vérification :", ""]
        for c in problems:
            for a in c["alerts"]:
                lines.append(f"- {c['connector'].upper()} : {a['message']}")
        lines += [
            "",
            f"Tableau de bord : {s.public_url.rstrip('/')}/tableau-de-bord",
            "Marche à suivre : docs/RUNBOOK.md (section « Un connecteur casse »).",
        ]
        if sender is None:
            from veille.digest.send import SmtpSender

            sender = SmtpSender(s)
        sent = 0
        for admin in admins:
            msg = EmailMessage()
            msg["Subject"] = "[Veille] Alerte connecteur : " + ", ".join(
                c["connector"].upper() for c in problems
            )
            msg["From"] = formataddr((s.mail_from_name, s.mail_from))
            msg["To"] = formataddr((admin.name, admin.email))
            msg.set_content("\n".join(lines))
            sender.send(msg)
            sent += 1
        log.warning("health.alert_sent", connectors=[c["connector"] for c in problems])
        return {"alerts": len(problems), "sent": sent}
