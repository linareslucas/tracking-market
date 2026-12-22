"""Command-line entry point: `veille --help`."""

from datetime import date, timedelta

import typer

from veille.config import get_settings
from veille.connectors import REGISTRY, get_connector
from veille.db import get_engine
from veille.logging import configure_logging
from veille.pipeline.ingest import reparse_source, run_connector
from veille.storage import RawStore
from veille.worker import queue

app = typer.Typer(no_args_is_help=True, help="Public procurement monitoring")


@app.callback()
def _setup() -> None:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)


@app.command()
def connectors() -> None:
    """List registered connectors."""
    for name in sorted(REGISTRY):
        typer.echo(name)


@app.command()
def run(
    connector: str,
    backfill_days: int = typer.Option(0, help="Re-fetch the last N days (cursor not moved)"),
) -> None:
    """Run one connector synchronously."""
    s = get_settings()
    backfill_from = date.today() - timedelta(days=backfill_days) if backfill_days else None
    result = run_connector(
        get_connector(connector),
        get_engine(),
        RawStore(s.raw_storage_dir),
        backfill_from=backfill_from,
    )
    typer.echo(
        f"run {result.run_id}: {result.status} fetched={result.items_fetched} "
        f"new={result.items_new} failed={result.items_failed} notices={result.notices_upserted}"
    )
    raise typer.Exit(1 if result.status == "failed" else 0)


@app.command()
def reparse(connector: str, only_errors: bool = False) -> None:
    """Re-parse stored raw documents of a connector's source."""
    s = get_settings()
    stats = reparse_source(
        get_connector(connector),
        get_engine(),
        RawStore(s.raw_storage_dir),
        only_errors=only_errors,
    )
    typer.echo(stats)


@app.command()
def enqueue(connector: str, backfill_days: int = 0) -> None:
    """Queue a connector run for the worker."""
    payload: dict = {"connector": connector}
    if backfill_days:
        payload["backfill_days"] = backfill_days
    job_id = queue.enqueue(get_engine(), "run_connector", payload)
    typer.echo(f"job {job_id}" if job_id else "already queued")


@app.command()
def dedup(recompute: bool = False) -> None:
    """Link unlinked in-scope notices to procedures (exact ids, then fuzzy)."""
    from veille.pipeline.dedup import recompute_all, run_dedup

    if recompute:
        typer.echo(f"recomputed {recompute_all(get_engine())} procedures")
    typer.echo(run_dedup(get_engine()).__dict__)


@app.command()
def match(search_id: list[int] = typer.Option(None, help="Only these searches")) -> None:
    """Run saved-search pre-selection."""
    from veille.pipeline.matching import run_matching

    typer.echo(run_matching(get_engine(), search_id or None))


@app.command()
def qualify(limit: int = 300) -> None:
    """AI qualification of pending matches (needs ANTHROPIC_API_KEY; capped per day)."""
    from veille.llm.qualify import run_qualification

    typer.echo(run_qualification(get_engine(), limit=limit))


@app.command("agency-refresh")
def agency_refresh() -> None:
    """Read the agency's own site again (projects, skills) for the "sélection du jour"."""
    from veille.pipeline.agency import refresh_agency_site

    typer.echo(refresh_agency_site(get_engine()))


@app.command()
def picks(
    limit: int = typer.Option(1500, help="Rate at most this many new procedures"),
    force: bool = typer.Option(False, help="Choose again, even if today's choice exists"),
) -> None:
    """Choose today's three best procedures for the agency (needs ANTHROPIC_API_KEY)."""
    from veille.llm.picks import run_picks

    typer.echo(run_picks(get_engine(), limit=limit, force=force))


@app.command()
def digest(
    user: str = typer.Option("", help="E-mail of one user: send now regardless of schedule"),
    preview: str = typer.Option("", help="Write the HTML to this file instead of sending"),
    days: int = typer.Option(0, help="With --user: repeat what was found in the last N days"),
) -> None:
    """Send the digests due now (or one user's digest, or an HTML preview)."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from veille.digest.build import build_digest
    from veille.digest.send import render, send_digests
    from veille.models import User

    s = get_settings()
    uid = None
    if user:
        with Session(get_engine()) as db:
            uid = db.scalar(select(User.id).where(func.lower(User.email) == user.lower()))
        if uid is None:
            raise typer.BadParameter(f"unknown user {user}")
    if days and uid is None:
        raise typer.BadParameter("--days needs --user")
    since = datetime.now(UTC) - timedelta(days=days) if days else None
    if preview:
        if uid is None:
            raise typer.BadParameter("--preview needs --user")
        now = datetime.now(UTC)
        with Session(get_engine()) as db:
            user_row = db.get(User, uid)
            d = build_digest(db, user_row, now, s.digest_min_score, s.digest_max_items, since)
            subject, html, _ = render(d, s, now)
        with open(preview, "w", encoding="utf-8") as fh:
            fh.write(html)
        typer.echo(f"{subject}\npreview written to {preview} (nothing sent)")
        return
    typer.echo(send_digests(get_engine(), only_user_id=uid, settings=s, since=since))


@app.command()
def rescope() -> None:
    """Re-apply the current 'services' scope rule to stored notices, then link new ones."""
    from veille.pipeline.dedup import run_dedup
    from veille.pipeline.rescope import rescope as do_rescope

    typer.echo(do_rescope(get_engine()))
    typer.echo(run_dedup(get_engine()).__dict__)


@app.command("dedup-report")
def dedup_report(out: str = "docs/reports", per_method: int = 25) -> None:
    """Write a CSV sample of merges and review candidates for manual validation."""
    from pathlib import Path

    from veille.pipeline.dedup_report import build_report

    typer.echo(build_report(get_engine(), Path(out), per_method=per_method))


@app.command()
def decp(path: str = typer.Option("", help="Use a local Parquet instead of downloading")) -> None:
    """Download and import the consolidated DECP (services), build awards, match procedures."""
    from pathlib import Path

    from veille.pipeline.decp import run_decp

    result = run_decp(get_engine(), path=Path(path) if path else None)
    typer.echo(result)
    raise typer.Exit(0 if result["status"] == "success" else 1)


@app.command()
def sirene(limit: int = 1000) -> None:
    """Enrich organizations having a SIRET from the SIRENE API."""
    from veille.pipeline.sirene import enrich_organizations

    typer.echo(enrich_organizations(get_engine(), limit=limit))


@app.command()
def awards() -> None:
    """(Re)build awards from award notices."""
    from veille.pipeline.awards import build_notice_awards

    typer.echo(f"{build_notice_awards(get_engine())} award rows")


@app.command()
def stats(markdown: bool = True) -> None:
    """Data quality and coverage metrics."""
    import json

    from veille.pipeline.quality import format_markdown, quality_report

    report = quality_report(get_engine())
    typer.echo(format_markdown(report) if markdown else json.dumps(report, default=str, indent=1))


users_app = typer.Typer(help="Application users")
app.add_typer(users_app, name="users")


def _read_password(generate: bool) -> tuple[str, bool]:
    import secrets

    if generate:
        return secrets.token_urlsafe(15), True
    password = typer.prompt(
        "Mot de passe (12 caractères min.)",
        hide_input=True,
        confirmation_prompt="Répétez le mot de passe",
    )
    return password, False


def _find_user(s, email: str):  # noqa: ANN001, ANN202
    from sqlalchemy import func, select

    from veille.models import User

    return s.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))


@users_app.command("add")
def users_add(
    email: str,
    name: str = typer.Option(..., help="Prénom Nom"),
    admin: bool = typer.Option(False, help="Administrator"),
    generate_password: bool = typer.Option(False, help="Generate and print a password"),
) -> None:
    """Create a user (password prompted, or generated with --generate-password)."""
    from sqlalchemy.orm import Session

    from veille.auth import hash_password
    from veille.models import User

    with Session(get_engine()) as s:
        if _find_user(s, email) is not None:
            raise typer.BadParameter(
                f"le compte {email} existe déjà : utilisez « veille users passwd {email} »"
            )
    password, generated = _read_password(generate_password)
    with Session(get_engine()) as s:
        s.add(
            User(
                email=email.strip(),
                name=name,
                is_admin=admin,
                password_hash=hash_password(password),
            )
        )
        s.commit()
    typer.echo(f"user created: {email}" + (f"\npassword: {password}" if generated else ""))


@users_app.command("passwd")
def users_passwd(email: str, generate_password: bool = False) -> None:
    """Change a password and log the user out everywhere."""
    from sqlalchemy.orm import Session

    from veille.auth import revoke_all_sessions, set_own_password

    with Session(get_engine()) as s:
        if _find_user(s, email) is None:
            raise typer.BadParameter(
                f"compte inconnu {email} : créez-le avec « veille users add {email} --name ... »"
            )
    password, generated = _read_password(generate_password)
    with Session(get_engine()) as s:
        user = _find_user(s, email)
        set_own_password(user, password)
        revoke_all_sessions(s, user.id)
        s.commit()
    typer.echo("password changed" + (f": {password}" if generated else ""))


@users_app.command("list")
def users_list() -> None:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from veille.models import User

    with Session(get_engine()) as s:
        for u in s.scalars(select(User).order_by(User.id)):
            flags = ("admin " if u.is_admin else "") + ("" if u.is_active else "disabled")
            typer.echo(f"{u.id}\t{u.email}\t{u.name}\t{flags}")


refs_app = typer.Typer(help="Reference data (CPV, NUTS, départements)")
app.add_typer(refs_app, name="refs")


@refs_app.command("load")
def refs_load() -> None:
    """Load shipped CSV referentials into the database."""
    from veille.referentials.load import load_referentials

    typer.echo(load_referentials(get_engine()))


@refs_app.command("refresh")
def refs_refresh(ref: str = "develop") -> None:
    """Regenerate CSV referentials from the eForms SDK code lists (then commit them)."""
    from veille.referentials.build import refresh

    result = refresh(ref)
    typer.echo(result)
    if result["problems"]:
        raise typer.Exit(1)


@app.command()
def worker() -> None:
    """Start the scheduler + job worker (long-running)."""
    from veille.worker.runner import serve

    serve(get_engine(), get_settings())


if __name__ == "__main__":
    app()
