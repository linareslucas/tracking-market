from veille.connectors.base import NormalizedLot, NormalizedNotice
from veille.pipeline.normalize import normalize_notice
from veille.referentials import (
    cpv_ancestors,
    cpv_codes,
    cpv_level,
    department_of_nuts,
    departments,
    is_valid_cpv,
    nuts_codes,
)


def test_cpv_list_is_complete_and_labelled_in_french():
    codes = cpv_codes()
    assert len(codes) == 9454  # official CPV 2008 size
    assert codes["79411000"].label_fr == "Services de conseil en gestion générale"
    assert all(c.label_fr for c in codes.values())


def test_cpv_hierarchy():
    assert cpv_ancestors("72212100")[-1] == "72000000"
    assert cpv_level("72000000") == 2 and cpv_level("72200000") == 3
    assert is_valid_cpv("45233140") and not is_valid_cpv("99999999")


def test_every_department_has_a_nuts3():
    deps = {n.department for n in nuts_codes().values() if n.department}
    # Overseas collectivities (region "COM": 975, 977, 978, 986-988) are outside NUTS.
    assert deps == {c for c, d in departments().items() if d["region_code"] != "COM"}
    assert department_of_nuts("FR101") == "75"
    assert department_of_nuts("FRM01") == "2A"
    assert department_of_nuts("FRY50") == "976"
    assert department_of_nuts("FR10") is None


def test_normalize_notice():
    n = NormalizedNotice(
        source_notice_id="x",
        notice_type="contract_notice",
        cpv_main="12345678",  # not a CPV
        cpv_additional=["79411000", "79411000", "00000000"],
        nuts_codes=["fr102"],
        postcodes=["97400"],
        departments=["1", "XX"],
        lots=[NormalizedLot(lot_key="1", cpv_main="11111111")],
        currency="eur",
    )
    normalize_notice(n)
    assert n.cpv_main == "79411000" and n.cpv_additional == []
    assert n.payload["cpv_invalid"] == ["00000000", "11111111", "12345678"]
    assert n.payload["cpv_main_promoted"] is True
    assert n.departments == ["01", "77", "974"]
    assert n.nuts_codes == ["FR102"]
    assert n.currency == "EUR"
    assert n.lots[0].cpv_main is None


def test_load_into_database(db):
    from sqlalchemy import text

    from veille.referentials.load import load_referentials

    assert load_referentials(db)["departments"] == 107  # 101 départements + 6 COM
    assert load_referentials(db)["cpv"] == 9454  # idempotent
    with db.connect() as conn:
        assert conn.scalar(text("select region_code from departments where code='35'")) == "53"
