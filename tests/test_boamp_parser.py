"""BOAMP parser tests on real ODS records (tests/fixtures/boamp/)."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from tests.conftest import FIXTURES
from veille.connectors.boamp import notice_type_of, parse_record
from veille.pipeline.scope import decide_scope

RECORDS = {
    r["idweb"]: r
    for r in json.loads((FIXTURES / "boamp" / "ods_records_sample_2026-11-27.json").read_text())
}


def parsed(idweb):
    return parse_record(RECORDS[idweb])


def test_every_fixture_parses():
    for idweb, record in RECORDS.items():
        n = parse_record(record)
        assert n.source_notice_id == idweb
        assert n.title and n.published_at is not None


def test_joue_eforms_corrigendum():
    n = parsed("26-114493")
    assert n.notice_type == "corrigendum"
    assert n.procedure_identifier.startswith("7a81dfee")
    assert n.cpv_main == "79540000"
    assert n.contract_nature == ["services"]
    assert n.buyer_siret_raw == "77568030900611"
    assert n.deadline_at == datetime(2026, 12, 21, 11, 0, tzinfo=UTC)
    assert n.related_notice_ids == ["26-103978"]
    assert len(n.lots) == 3 and all(lot.lot_key.startswith("LOT-") for lot in n.lots)
    assert decide_scope(n).in_scope


def test_joue_award_carries_results():
    n = parsed("26-114503")
    assert n.notice_type == "award"
    assert n.estimated_value == Decimal("307332.00")
    assert n.payload["award_outcome"] in ("awarded", "pending", "unsuccessful")
    assert n.payload["awards"]


def test_joue_pin_without_contract_folder_id():
    n = parsed("26-114882")  # pure PIN: eForms has no ContractFolderID at all
    assert n.notice_type == "pin"
    assert n.procedure_identifier is None
    assert n.cpv_main == "60112000"


def test_national_fns_contract_notice():
    n = parsed("26-115147")
    assert n.notice_type == "contract_notice"
    assert n.cpv_main == "50530000"
    assert n.estimated_value == Decimal("200000.00")
    assert n.departments == ["974"]
    assert n.payload["schema"] == "FNSimple"


def test_national_fns_corrigendum_links_initial_notice():
    n = parsed("26-115178")
    assert n.notice_type == "corrigendum"
    assert "26-98620" in n.related_notice_ids
    assert "15/01/2027" in n.payload["rectif_info"]
    assert n.buyer_siret_raw == "20006001000085"
    assert decide_scope(n).excluded_reason == "nature_works"


def test_mapa_has_no_cpv_but_keeps_profile_url():
    n = parsed("26-115264")
    assert n.procedure_type == "adapted"
    assert n.contract_nature == ["services"]
    assert n.cpv_main is None
    assert n.payload["buyer_profile_url"]


def test_mapa_award_without_nature_is_kept():
    n = parsed("26-115565")  # "Commissariat aux comptes", no type_marche
    assert n.notice_type == "award"
    assert decide_scope(n).rule == "unknown_kept"


def test_cancellation_and_dsp():
    assert parsed("26-115324").notice_type == "cancellation"
    dsp = parsed("26-115217")
    assert dsp.procedure_type == "concession"
    assert dsp.estimated_value == Decimal("7500000.00")


@pytest.mark.parametrize(
    ("nature", "etat", "expected"),
    [
        ("APPEL_OFFRE", "INITIAL", "contract_notice"),
        ("APPEL_OFFRE", "RECTIFICATIF", "corrigendum"),
        ("RECTIFICATIF", "RECTIFICATIF", "corrigendum"),
        ("ATTRIBUTION", "INITIAL", "award"),
        ("EX_ANTE_VOLONTAIRE", "INITIAL", "award"),
        ("ANNULATION", "INITIAL", "cancellation"),
        ("PRE-INFORMATION", "INITIAL", "pin"),
        ("MODIFICATION", "MODIFICATION", "modification"),
        (None, None, "other"),
    ],
)
def test_notice_type_mapping(nature, etat, expected):
    assert notice_type_of(nature, etat) == expected
