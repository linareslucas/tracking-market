"""DECP import tests on a small Parquet built with the real dataset's column names."""

import json
from datetime import UTC, date, datetime

import duckdb
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.conftest import FIXTURES
from veille.models import Award, DecpContract, Procedure
from veille.pipeline.decp import (
    COLUMNS,
    build_decp_awards,
    import_parquet,
    match_decp_to_procedures,
)

SCHEMA = json.loads((FIXTURES / "decp" / "decp_tabulaire_schema_2026-11-28.json").read_text())
DUCK_TYPES = {
    "string": "VARCHAR",
    "number": "DOUBLE",
    "integer": "BIGINT",
    "date": "DATE",
    "boolean": "BOOLEAN",
}


def row(**kw):
    base = {f["name"]: None for f in SCHEMA["fields"]}
    base.update(
        {
            "uid": "217500016000192026001",
            "id": "2026001",
            "acheteur_id": "21750001600019",
            "acheteur_nom": "COMMUNE DE TESTVILLE",
            "titulaire_id": "44306184100047",
            "titulaire_typeIdentifiant": "SIRET",
            "titulaire_nom": "NETTOYAGE SERVICES",
            "objet": "Prestations de nettoyage des locaux administratifs",
            "montant": 120000.0,
            "montant_rationalise": 120000.0,
            "type": "Services",
            "codeCPV": "90911200",
            "dureeMois": 36,
            "dateNotification": "2026-03-15",
            "modification_id": 0,
            "donneesActuelles": True,
        }
    )
    base.update(kw)
    return base


def write_parquet(path, rows):
    con = duckdb.connect()
    cols = ", ".join(
        f'"{f["name"]}" {DUCK_TYPES.get(f.get("type"), "VARCHAR")}' for f in SCHEMA["fields"]
    )
    con.execute(f"CREATE TABLE t ({cols})")
    names = [f["name"] for f in SCHEMA["fields"]]
    con.executemany(
        f"INSERT INTO t VALUES ({', '.join('?' * len(names))})",
        [[r[n] for n in names] for r in rows],
    )
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    con.close()


def test_column_mapping_matches_real_schema():
    assert set(COLUMNS) <= {f["name"] for f in SCHEMA["fields"]}


def test_import_filters_services_current_rows_and_is_idempotent(db, tmp_path):
    path = tmp_path / "decp.parquet"
    write_parquet(
        path,
        [
            row(),
            row(modification_id=1, montant=130000.0, montant_rationalise=130000.0),  # amendment
            row(uid="X2", type="Travaux", codeCPV="45233140"),  # works: excluded
            row(uid="X3", donneesActuelles=False),  # superseded line: excluded
            row(uid="X4", type=None, codeCPV="72000000"),  # services by CPV division
            row(uid="X5", titulaire_id="11111111111111", titulaire_nom="CO-TITULAIRE"),
        ],
    )
    stats = import_parquet(db, path)
    assert stats == {"parquet_rows": 6, "services_rows": 3}
    with Session(db) as s:
        main = s.get(DecpContract, "217500016000192026001|SIRET|44306184100047")
        assert main.amount == 130000 and main.modification_id == 1
        assert main.estimated_end_date == date(2029, 3, 15)
    assert import_parquet(db, path)["services_rows"] == 3
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(DecpContract)) == 3


def test_awards_and_matching(db, tmp_path):
    with Session(db) as s:
        s.add(
            Procedure(
                canonical_title="Prestations de nettoyage des locaux administratifs",
                buyer_siret="21750001600019",
                status="awarded",
                notice_count=1,
                first_published_at=datetime(2025, 12, 1, tzinfo=UTC),
            )
        )
        s.add(
            Procedure(
                canonical_title="Maintenance des ascenseurs",
                buyer_siret="21750001600019",
                status="awarded",
                notice_count=1,
                first_published_at=datetime(2025, 12, 1, tzinfo=UTC),
            )
        )
        s.commit()
    path = tmp_path / "decp.parquet"
    write_parquet(path, [row(), row(uid="OTHER", acheteur_id="20006001000085")])
    import_parquet(db, path)
    assert match_decp_to_procedures(db) == 1
    assert build_decp_awards(db) == 2
    with Session(db) as s:
        matched = s.scalar(
            select(DecpContract).where(DecpContract.matched_procedure_id.is_not(None))
        )
        proc = s.get(Procedure, matched.matched_procedure_id)
        assert proc.canonical_title.startswith("Prestations de nettoyage")
        award = s.scalar(select(Award).where(Award.decp_row_key == matched.row_key))
        assert award.procedure_id == proc.id and award.supplier_id is not None
        assert award.estimated_end_date == date(2029, 3, 15)
