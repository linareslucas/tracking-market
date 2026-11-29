"""DECP import (consolidated tabular dataset, Parquet) → decp_contracts, awards, matches.

The Parquet (~280 MB, refreshed daily) is not copied into the immutable raw store: storing one
copy per day would cost ~8 GB/month on the VPS. Only the latest file is kept on disk, and every
import is recorded in connector_runs with the file hash.
"""

import hashlib
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import httpx
from sqlalchemy import Engine, text

from veille.config import get_settings
from veille.logging import get_logger
from veille.models import ConnectorRun

log = get_logger(__name__)

DATASET_API = "https://www.data.gouv.fr/api/1/datasets/608c055b35eb4e6ee20eb325/"
RESOURCE_TITLE = "decp.parquet"

# Parquet column -> decp_contracts column
COLUMNS = {
    "uid": "uid",
    "id": "market_id",
    "nature": "nature",
    "acheteur_id": "buyer_siret",
    "acheteur_nom": "buyer_name",
    "acheteur_departement_code": "buyer_department",
    "titulaire_id": "supplier_id",
    "titulaire_typeIdentifiant": "supplier_id_type",
    "titulaire_nom": "supplier_name",
    "titulaire_departement_code": "supplier_department",
    "titulaire_activite_code": "supplier_naf",
    "titulaire_categorie": "supplier_category",
    "objet": "object",
    "montant": "amount",
    "montant_rationalise": "amount_rationalized",
    "montant_anomalie": "amount_anomaly",
    "type": "contract_type",
    "codeCPV": "cpv",
    "procedure": "procedure",
    "techniques": "techniques",
    "dureeMois": "duration_months",
    "offresRecues": "offers_received",
    "dateNotification": "notified_at",
    "datePublicationDonnees": "data_published_at",
    "idAccordCadre": "framework_id",
    "lieuExecution_code": "location_code",
    "lieuExecution_typeCode": "location_type",
    "modification_id": "modification_id",
    "sourceDataset": "source_dataset",
}
TARGET_COLUMNS = ["row_key", *COLUMNS.values()]


def latest_parquet_url(client: httpx.Client) -> tuple[str, str | None]:
    data = client.get(DATASET_API).raise_for_status().json()
    for resource in data["resources"]:
        if resource["title"] == RESOURCE_TITLE:
            return resource["url"], resource.get("last_modified")
    raise RuntimeError(f"{RESOURCE_TITLE} not found in DECP dataset")


def download(dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    s = get_settings()
    with httpx.Client(
        timeout=600, follow_redirects=True, headers={"User-Agent": s.http_user_agent}
    ) as client:
        url, _ = latest_parquet_url(client)
        tmp = dest_dir / "decp.parquet.part"
        with client.stream("GET", url) as response, tmp.open("wb") as fh:
            response.raise_for_status()
            for chunk in response.iter_bytes(1 << 20):
                fh.write(chunk)
    final = dest_dir / "decp.parquet"
    tmp.replace(final)
    return final


def _select_sql(path: Path) -> str:
    select_cols = ", ".join(f'"{src}" AS {dst}' for src, dst in COLUMNS.items())
    return f"""
        WITH src AS (
            SELECT {select_cols},
                   uid || '|' || coalesce("titulaire_typeIdentifiant", '') || '|'
                       || coalesce("titulaire_id", '') AS row_key
            FROM read_parquet('{path.as_posix()}')
            WHERE coalesce("donneesActuelles", true)
              AND uid IS NOT NULL
              AND (lower(coalesce("type", '')) LIKE 'service%'
                   OR substr(coalesce("codeCPV", ''), 1, 2) BETWEEN '50' AND '98')
        )
        SELECT {", ".join(TARGET_COLUMNS)} FROM src
        QUALIFY row_number() OVER (
            PARTITION BY row_key ORDER BY modification_id DESC NULLS LAST) = 1
    """


def import_parquet(engine: Engine, path: Path) -> dict[str, int]:
    """Upsert the services subset of the DECP Parquet into decp_contracts."""
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "decp.csv"
        con = duckdb.connect()
        # The VPS has ~7.6 GB shared with PostgreSQL: cap DuckDB (default is 80 % of RAM).
        con.execute(f"SET memory_limit = '{get_settings().duckdb_memory_limit}'")
        con.execute(f"SET temp_directory = '{Path(tmp).as_posix()}'")
        con.execute(
            f"COPY ({_select_sql(path)}) TO '{csv_path.as_posix()}' (HEADER, DELIMITER ',')"
        )
        total = con.execute(f"SELECT count(*) FROM read_parquet('{path.as_posix()}')").fetchone()[0]
        con.close()

        cols = ", ".join(TARGET_COLUMNS)
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in TARGET_COLUMNS if c != "row_key")
        raw = engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute(
                "CREATE TEMP TABLE decp_stage (LIKE decp_contracts INCLUDING DEFAULTS) "
                "ON COMMIT DROP"
            )
            # Generated columns cannot be copied into: drop them from the staging table.
            cur.execute("ALTER TABLE decp_stage DROP COLUMN estimated_end_date")
            with (
                csv_path.open("rb") as fh,
                cur.copy(
                    f"COPY decp_stage ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)"
                ) as copy,
            ):
                while chunk := fh.read(1 << 20):
                    copy.write(chunk)
            cur.execute("SELECT count(*) FROM decp_stage")
            staged = cur.fetchone()[0]
            cur.execute(
                f"INSERT INTO decp_contracts ({cols}) SELECT {cols} FROM decp_stage "
                f"ON CONFLICT (row_key) DO UPDATE SET {updates}, imported_at = now()"
            )
            raw.commit()
        finally:
            raw.close()
    return {"parquet_rows": int(total), "services_rows": int(staged)}


def build_decp_awards(engine: Engine) -> int:
    """Suppliers with a SIRET become organizations; every DECP line becomes an award row."""
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO organizations (siret, siren, name, normalized_name, kind, department,
                                       naf, address)
            SELECT DISTINCT ON (d.supplier_id) d.supplier_id, left(d.supplier_id, 9),
                   coalesce(d.supplier_name, d.supplier_id),
                   lower(immutable_unaccent(coalesce(d.supplier_name, ''))), 'supplier',
                   d.supplier_department, d.supplier_naf, '{}'::jsonb
            FROM decp_contracts d
            WHERE d.supplier_id_type = 'SIRET' AND d.supplier_id ~ '^[0-9]{14}$'
            ORDER BY d.supplier_id, d.imported_at DESC
            ON CONFLICT (siret) DO NOTHING
        """)
        )
        result = conn.execute(
            text("""
            INSERT INTO awards (source, source_key, procedure_id, supplier_id, supplier_name,
                                supplier_siret, buyer_siret, amount, currency, award_date,
                                duration_months, cpv, decp_row_key, extra)
            SELECT 'decp', d.row_key, d.matched_procedure_id, o.id, d.supplier_name,
                   CASE WHEN d.supplier_id ~ '^[0-9]{14}$' THEN d.supplier_id END,
                   CASE WHEN d.buyer_siret ~ '^[0-9]{14}$' THEN d.buyer_siret END,
                   coalesce(d.amount_rationalized, d.amount), 'EUR', d.notified_at,
                   d.duration_months, d.cpv, d.row_key,
                   jsonb_build_object('offers_received', d.offers_received,
                                      'amount_anomaly', d.amount_anomaly)
            FROM decp_contracts d
            LEFT JOIN organizations o ON o.siret = d.supplier_id
            ON CONFLICT (source, source_key) DO UPDATE SET
                procedure_id = EXCLUDED.procedure_id, supplier_id = EXCLUDED.supplier_id,
                amount = EXCLUDED.amount, award_date = EXCLUDED.award_date,
                duration_months = EXCLUDED.duration_months, extra = EXCLUDED.extra
        """)
        )
        return result.rowcount


def match_decp_to_procedures(engine: Engine, min_score: float = 0.45) -> int:
    """Attach DECP lines to the procedure they come from: same buyer SIRET, similar subject,
    notification after the first publication (within 24 months)."""
    with engine.begin() as conn:
        result = conn.execute(
            text("""
            WITH best AS (
                SELECT d.row_key, m.id AS procedure_id, m.sim
                FROM decp_contracts d
                CROSS JOIN LATERAL (
                    SELECT p.id, similarity(p.canonical_title, d.object) AS sim
                    FROM procedures p
                    WHERE p.merged_into_id IS NULL
                      AND p.buyer_siret = d.buyer_siret
                      AND p.first_published_at IS NOT NULL
                      AND d.notified_at BETWEEN (p.first_published_at - interval '15 days')::date
                                            AND (p.first_published_at + interval '24 months')::date
                    ORDER BY sim DESC
                    LIMIT 1
                ) m
                WHERE d.matched_procedure_id IS NULL AND d.object IS NOT NULL AND m.sim >= :min
                  -- only lines that can match: notified after the oldest procedure, from a
                  -- buyer that has procedures (avoids scanning the whole DECP history)
                  AND d.notified_at >= (SELECT (min(first_published_at) - interval '15 days')::date
                                        FROM procedures)
                  AND d.buyer_siret IN (SELECT buyer_siret FROM procedures
                                        WHERE buyer_siret IS NOT NULL)
            )
            UPDATE decp_contracts d
            SET matched_procedure_id = best.procedure_id, match_method = 'buyer_title',
                match_score = best.sim
            FROM best WHERE best.row_key = d.row_key
        """),
            {"min": min_score},
        )
        conn.execute(
            text("""
            UPDATE awards a SET procedure_id = d.matched_procedure_id
            FROM decp_contracts d
            WHERE a.source = 'decp' AND a.decp_row_key = d.row_key
              AND d.matched_procedure_id IS NOT NULL
              AND a.procedure_id IS DISTINCT FROM d.matched_procedure_id
        """)
        )
        return result.rowcount


def run_decp(engine: Engine, *, path: Path | None = None) -> dict[str, object]:
    """Download (unless a path is given), import, build awards and match. Logged as a run."""
    s = get_settings()
    started = datetime.now(UTC)
    with engine.begin() as conn:
        run_id = conn.execute(
            ConnectorRun.__table__.insert()
            .values(connector="decp", mode="full", status="running", stats={})
            .returning(ConnectorRun.id)
        ).scalar_one()
    stats: dict[str, object] = {}
    status, error = "success", None
    try:
        file = path or download(Path(s.raw_storage_dir).parent / "decp")
        stats["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
        stats.update(import_parquet(engine, file))
        stats["matched"] = match_decp_to_procedures(engine)
        stats["awards"] = build_decp_awards(engine)
    except Exception as exc:
        status, error = "failed", f"{type(exc).__name__}: {exc}"
        log.error("decp.failed", error=error)
    with engine.begin() as conn:
        conn.execute(
            ConnectorRun.__table__.update()
            .where(ConnectorRun.id == run_id)
            .values(
                status=status,
                ended_at=datetime.now(UTC),
                error_log=error,
                items_fetched=int(stats.get("services_rows", 0) or 0),
                stats=stats,
            )
        )
    log.info(
        "decp.done",
        status=status,
        seconds=(datetime.now(UTC) - started).seconds,
        **{k: v for k, v in stats.items() if k != "sha256"},
    )
    return {"status": status, "error": error, **stats}
