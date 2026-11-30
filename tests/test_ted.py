"""TED connector + eForms parser tests on real OJ S notices (tests/fixtures/ted/)."""

import io
import json
import tarfile
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest

from tests.conftest import FIXTURES
from veille.connectors.http import HttpClient
from veille.connectors.ted import TedConnector, parse_ted_xml, publication_number_from_member
from veille.parsers import eforms
from veille.pipeline.scope import decide_scope

TED = FIXTURES / "ted"


def fixture(name: str) -> bytes:
    return next(TED.glob(f"eforms_{name}_*.xml")).read_bytes()


def parse(name: str):
    path = next(TED.glob(f"eforms_{name}_*.xml"))
    pub = publication_number_from_member("20261127_231/" + path.name.split("_", 2)[2][:13] + ".xml")
    return parse_ted_xml(path.read_bytes(), pub, None)


def test_member_name_to_publication_number():
    assert publication_number_from_member("20261127_231/00824619_2026.xml") == "824619-2026"
    assert publication_number_from_member("readme.txt") is None


@pytest.mark.parametrize("path", sorted(TED.glob("eforms_*.xml")), ids=lambda p: p.name)
def test_every_fixture_parses(path):
    ef = eforms.parse_tree(eforms.xml_to_tree(path.read_bytes()))
    assert ef.title and ef.cpv_main and ef.notice_type_code


def test_contract_notice_french_buyer():
    n = parse("cn-standard")
    assert n.source_notice_id == "824546-2026"
    assert n.notice_type == "contract_notice"
    assert n.procedure_identifier == "4d6cc0e5-0e6d-4e00-a425-7313ea14dd08"
    assert n.buyer_name_raw == "Ecole nationale des ponts et chaussées"
    assert n.buyer_siret_raw == "19753501600020"
    assert n.deadline_at == datetime(2027, 1, 12, 11, 0, tzinfo=UTC)
    assert n.contract_nature == ["supplies"]
    assert n.contract_nature_additional == ["services"]
    assert decide_scope(n).excluded_reason == "nature_supplies_with_additional_services"
    assert n.language == "fr"


def test_award_notice_results():
    n = parse("can-standard")
    assert n.notice_type == "award"
    assert n.payload["award_outcome"] == "awarded"
    awards = n.payload["awards"]
    assert len(awards) == 5
    assert any(a["winner_names"] for a in awards)
    assert {a["result_code"] for a in awards} >= {"clos-nw"}


def test_social_cn_value_and_deadline():
    n = parse("cn-social")
    assert n.estimated_value == Decimal("950000.00")
    assert n.deadline_at == datetime(2027, 1, 6, 16, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("pin-only", "pin"),
        ("pmc", "pin"),
        ("pin-cfc-standard", "contract_notice"),
        ("veat", "award"),
        ("can-modif", "modification"),
        ("can-desg", "award"),
    ],
)
def test_notice_type_mapping(name, expected):
    assert parse(name).notice_type == expected


def test_xml_with_unusual_attribute_order():
    n = parse_ted_xml(
        (TED / "eforms_can-modif_00826549_2026_xmlns-attr.xml").read_bytes(), "826549-2026", None
    )
    assert n.cpv_main == "66512200"


# --- connector -----------------------------------------------------------------------------


def make_package(names: list[str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in names:
            data = (TED / path).read_bytes()
            number = path.split("_")[-2] if "xmlns" not in path else "00826549"
            info = tarfile.TarInfo(f"20261127_231/{number}_2026.xml")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


FRENCH = "eforms_cn-standard_00824546_2026.xml"
FOREIGN = "eforms_veat_00827488_2026.xml"  # Dutch buyer, no performance place in France
PERFORMED_IN_FR = "eforms_can-social_00826333_2026.xml"  # Greek buyer, performed in FRL03


def make_connector(packages: dict[int, bytes], calls: list, ojs_by_day: dict[str, str]):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "api.ted.europa.eu":
            day = json.loads(request.content)["query"].split("=")[1]
            ojs = ojs_by_day.get(day)
            return httpx.Response(200, json={"notices": [{"ojs-number": ojs}] if ojs else []})
        number = int(request.url.path.rsplit("/", 1)[1][4:])
        if number in packages:
            return httpx.Response(
                200, content=packages[number], headers={"content-type": "application/gzip"}
            )
        return httpx.Response(404, text="not found")

    http = HttpClient(transport=httpx.MockTransport(handler), retry_base_delay_s=0)
    return TedConnector(http=http, today=date(2026, 11, 28))


def test_fetch_keeps_only_french_and_stops_on_404():
    calls: list = []
    c = make_connector({231: make_package([FRENCH, FOREIGN, PERFORMED_IN_FR])}, calls, {})
    items = list(c.fetch_since({"last_ojs": "230/2026"}))
    assert [i.source_id for i in items] == ["824546-2026", "826333-2026"]
    assert items[-1].checkpoint == {"last_ojs": "231/2026"}
    assert sum("packages/daily" in u for u in calls) == 1 + 3  # 231 then 232..234 (404)


def test_backfill_resolves_issue_from_date():
    calls: list = []
    c = make_connector(
        {229: make_package([FRENCH]), 230: make_package([FRENCH])}, calls, {"20261125": "229/2026"}
    )
    items = list(c.fetch_since({}, backfill_from=date(2026, 11, 25)))
    assert [i.meta["ojs"] for i in items] == ["229/2026", "230/2026"]


def test_end_to_end_pipeline(db, store):
    from veille.pipeline.ingest import run_connector

    # No cursor yet: the connector resolves the issue of today - 3 days via the Search API.
    c = make_connector({231: make_package([FRENCH, FOREIGN])}, [], {"20261125": "231/2026"})
    result = run_connector(c, db, store)
    assert (result.status, result.items_new, result.notices_upserted) == ("success", 1, 1)


def test_business_registration_notice_is_skipped_not_an_error():
    from veille.connectors.base import RawPayload

    content = (TED / "brin_00682013_2026.xml").read_bytes()
    raw = RawPayload(
        source="ted",
        source_id="682013-2026",
        content=content,
        content_type="application/xml",
        url=None,
        fetched_at=datetime.now(UTC),
        meta={},
    )
    assert TedConnector().parse(raw) == []
    assert eforms.is_non_procurement(eforms.xml_to_tree(content))
