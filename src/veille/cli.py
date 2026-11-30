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
