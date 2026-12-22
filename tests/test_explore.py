from datetime import UTC, datetime, timedelta

import pytest

from tests.test_dedup import add, notice
from veille.pipeline.dedup import run_dedup
from veille.pipeline.explore import parse_query
from veille.referentials.load import load_referentials

SOON = datetime.now(UTC) + timedelta(days=30)
PAST = datetime.now(UTC) - timedelta(days=3)


@pytest.mark.parametrize(
    ("q", "include", "exclude"),
    [
        ("design de service", ["design", "service"], []),
        ('"design de service" -impression', ["design de service"], ["impression"]),
        ('audit -"travaux neufs"', ["audit"], ["travaux neufs"]),
        ('"non fermé', ["non fermé"], []),
        ("de", ["de"], []),
        ('-- !! "" \'', [], []),
        ("audit audit", ["audit"], []),
    ],
)
def test_parse_query(q, include, exclude):
    parsed = parse_query(q)
    assert (parsed.include, parsed.exclude) == (include, exclude)


def seed(db):
    load_referentials(db)

    def one(ref, title, buyer, **kw):
        fields = {"departments": ["35"], "deadline_at": SOON, "buyer_siret_raw": None, **kw}
        add(db, "boamp", notice(ref, title=title, buyer_name_raw=buyer, **fields))

    one("26-1", "Création graphique et campagnes", "Ville de Rennes")
    one(
        "26-2",
        "Accompagnement stratégique",
        "Département du Nord",
        description="Comprend la création graphique des supports",
        departments=["59"],
    )
    one("26-3", "Création graphique et impression", "Ville de Lyon", deadline_at=PAST)
    run_dedup(db)


def titles(client, **params):
    r = client.get("/api/explore", params=params)
    assert r.status_code == 200, r.text
    return [i["title"] for i in r.json()["items"]]


def test_search_ranks_title_hits_first_and_hides_closed(logged_in, db):
    seed(db)
    assert titles(logged_in, q="creations graphiques") == [
        "Création graphique et campagnes",
        "Accompagnement stratégique",
    ]
    everything = logged_in.get("/api/explore", params={"q": "création", "scope": "all"}).json()
    assert everything["total"] == 3


def test_search_by_buyer_exclusion_and_region(logged_in, db):
    seed(db)
    assert titles(logged_in, q="graphique rennes") == ["Création graphique et campagnes"]
    assert titles(logged_in, q="création -campagnes") == ["Accompagnement stratégique"]
    assert titles(logged_in, q="création", region="53") == ["Création graphique et campagnes"]
    assert titles(logged_in, q="100%_") == []
    assert titles(logged_in, q="ennes") == []  # words are matched from their start


def test_pagination_and_sorts(logged_in, db):
    seed(db)
    first = titles(logged_in, q="création", limit=1)
    second = titles(logged_in, q="création", limit=1, offset=1)
    assert len(first) == len(second) == 1 and first != second
    for sort in ("published", "deadline", "amount"):
        assert len(titles(logged_in, q="création", sort=sort)) == 2


def test_requires_login_and_a_query(client, logged_in):
    assert logged_in.get("/api/explore", params={"q": ""}).status_code == 422
    logged_in.post("/api/auth/logout")
    assert client.get("/api/explore", params={"q": "x"}).status_code == 401
