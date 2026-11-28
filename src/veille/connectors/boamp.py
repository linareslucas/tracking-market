"""BOAMP connector — Opendatasoft API (https://boamp-datadila.opendatasoft.com).

Fetch: one query per publication day (ODS offset pagination breaks past ~10k rows), ordered by
idweb. The cursor is the last fully or partially processed day; it is re-fetched on the next run
because BOAMP publishes twice a day (idempotence absorbs the duplicates).

Parse: ODS indexed fields (uniform across schemas) + enrichment from `donnees`, which is eForms
for `famille=JOUE` and BOAMP's own schema for FNS / MAPA / DSP.
"""

import json
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from typing import Any

from veille.connectors.base import (
    Connector,
    NormalizedLot,
    NormalizedNotice,
    RawItem,
    RawPayload,
)
from veille.connectors.http import HttpClient
from veille.parsers import eforms
from veille.parsers.boamp_national import parse_national
from veille.parsers.common import (
    PARIS,
    clean_text,
    department_from_postcode,
    normalize_department,
    parse_iso_datetime,
)
from veille.parsers.eforms_pivot import apply_eforms

API = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
PAGE_SIZE = 100
DEFAULT_LOOKBACK_DAYS = 2

NATURES = {"SERVICES": "services", "TRAVAUX": "works", "FOURNITURES": "supplies"}
PROCEDURES = {
    "OUVERT": "open",
    "RESTREINT": "restricted",
    "NEGOCIE": "negotiated",
    "PROCEDURE_ADAPTE": "adapted",
    "DIALOGUE_COMPETITIF": "competitive_dialogue",
    "DSP": "concession",
    "AUTRE": "other",
}


def notice_type_of(nature: str | None, etat: str | None) -> str:
    nature, etat = (nature or "").upper(), (etat or "").upper()
    if nature == "ANNULATION" or etat == "ANNULATION":
        return "cancellation"
    if nature == "RECTIFICATIF" or etat == "RECTIFICATIF":
        return "corrigendum"
    if nature == "MODIFICATION" or etat == "MODIFICATION":
        return "modification"
    if nature in ("ATTRIBUTION", "EX_ANTE_VOLONTAIRE"):
        return "award"
    if nature in ("PRE-INFORMATION", "PERIODIQUE"):
        return "pin"
    if nature in ("APPEL_OFFRE", "QUALIFICATION"):
        return "contract_notice"
    return "other"


def _json_field(record: dict[str, Any], key: str) -> dict[str, Any]:
    value = record.get(key)
    if not value:
        return {}
    return json.loads(value) if isinstance(value, str) else value


class BoampConnector(Connector):
    name = "boamp"
    source = "boamp"
    parser_version = "1"

    def __init__(self, http: HttpClient | None = None, today: date | None = None):
        self._http = http
        self._today = today

    @property
    def http(self) -> HttpClient:
        if self._http is None:
            self._http = HttpClient(min_interval_s=0.2)
        return self._http

    def today(self) -> date:
        return self._today or datetime.now(PARIS).date()

    # --- fetch -----------------------------------------------------------------------------

    def fetch_day(self, day: date) -> Iterator[dict[str, Any]]:
        offset = 0
        while True:
            response = self.http.get(
                API,
                params={
                    "where": f"dateparution=date'{day.isoformat()}'",
                    "order_by": "idweb",
                    "limit": PAGE_SIZE,
                    "offset": offset,
                },
            )
            data = response.json()
            yield from data["results"]
            offset += PAGE_SIZE
            if offset >= data["total_count"] or not data["results"]:
                return

    def fetch_since(
        self, cursor: dict[str, Any], *, backfill_from: date | None = None
    ) -> Iterator[RawItem]:
        today = self.today()
        if backfill_from:
            start = backfill_from
        elif cursor.get("last_day"):
            start = date.fromisoformat(cursor["last_day"])
        else:
            start = today - timedelta(days=DEFAULT_LOOKBACK_DAYS)
        day = start
        while day <= today:
            for record in self.fetch_day(day):
                yield RawItem(
                    source_id=record["idweb"],
                    content=json.dumps(record, ensure_ascii=False, sort_keys=True).encode(),
                    content_type="application/json",
                    url=record.get("url_avis"),
                    meta={
                        "dateparution": record.get("dateparution"),
                        "famille": record.get("famille"),
                    },
                    checkpoint={"last_day": day.isoformat()},
                )
            day += timedelta(days=1)

    # --- parse -----------------------------------------------------------------------------

    def parse(self, raw: RawPayload) -> list[NormalizedNotice]:
        record = json.loads(raw.content)
        return [parse_record(record)]

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None


def parse_record(record: dict[str, Any]) -> NormalizedNotice:
    idweb = record["idweb"]
    donnees = _json_field(record, "donnees")
    gestion = _json_field(record, "gestion")

    natures = sorted({NATURES[t] for t in record.get("type_marche") or [] if t in NATURES})
    related = [str(x) for x in (record.get("annonce_lie") or []) if str(x) != idweb]
    previous = (gestion.get("REFERENCE") or {}).get("ANNONCE_ANTERIEUR") or {}
    if isinstance(previous, dict) and previous.get("IDWEB"):
        related.append(str(previous["IDWEB"]))
    related += [str(x) for x in record.get("annonces_anterieures") or []]

    departments = [
        d for d in (normalize_department(x) for x in record.get("code_departement") or []) if d
    ]
    payload: dict[str, Any] = {
        "famille": record.get("famille"),
        "nature": record.get("nature"),
        "etat": record.get("etat"),
        "perimetre": record.get("perimetre"),
        "descripteurs": record.get("descripteur_libelle") or [],
        "titulaires": record.get("titulaire") or [],
        "criteres": record.get("criteres"),
    }
    notice = NormalizedNotice(
        source_notice_id=idweb,
        version=1,
        notice_type=notice_type_of(record.get("nature"), record.get("etat")),
        notice_subtype=record.get("nature_categorise"),
        published_at=parse_iso_datetime(record.get("dateparution")),
        language="fr",
        title=clean_text(record.get("objet")),
        buyer_name_raw=clean_text(record.get("nomacheteur")),
        procedure_identifier=record.get("contractfolderid"),
        url=record.get("url_avis"),
        deadline_at=parse_iso_datetime(record.get("datelimitereponse"), default_time=time(23, 59)),
        procedure_type=PROCEDURES.get(record.get("type_procedure") or "")
        or ("adapted" if record.get("famille") == "MAPA" else None),
        contract_nature=natures,
        departments=departments,
        payload=payload,
    )

    if "EFORMS" in donnees:
        apply_eforms(notice, eforms.parse_tree(donnees["EFORMS"]))
    elif donnees:
        _enrich_from_national(notice, donnees)

    notice.related_notice_ids = sorted((set(related) | set(notice.related_notice_ids)) - {idweb})
    return notice


def _enrich_from_national(notice: NormalizedNotice, donnees: dict[str, Any]) -> None:
    nat = parse_national(donnees)
    notice.description = nat.description
    notice.cpv_main = nat.cpv_main
    notice.cpv_additional = nat.cpv_additional
    notice.nuts_codes = nat.nuts
    notice.estimated_value = nat.estimated_value
    notice.currency = nat.currency
    notice.buyer_siret_raw = nat.buyer_siret or nat.buyer_siret_raw
    if nat.natures:
        notice.contract_nature = sorted(set(notice.contract_nature) | set(nat.natures))
    notice.lots = [
        NormalizedLot(
            lot_key=lot.lot_key, title=lot.title, description=lot.description, cpv_main=lot.cpv
        )
        for lot in nat.lots
    ]
    if nat.buyer_postcode:
        notice.postcodes = [nat.buyer_postcode]
    notice.payload.update(
        {
            "schema": nat.schema,
            "branch": nat.branch,
            "buyer": {
                "siret": nat.buyer_siret,
                "postcode": nat.buyer_postcode,
                "city": nat.buyer_city,
                "department": department_from_postcode(nat.buyer_postcode),
            },
            "buyer_profile_url": nat.buyer_profile_url,
            "duration_months": nat.duration_months,
            "award_amounts": [str(a) for a in nat.award_amounts],
            "initial_notice_ids": nat.initial_notice_ids,
            "rectif_info": nat.rectif_info,
        }
    )
    notice.related_notice_ids = notice.related_notice_ids + nat.initial_notice_ids
