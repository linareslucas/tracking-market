"""Deterministic fake connector used to exercise the full pipeline end to end."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

from veille.connectors.base import Connector, NormalizedNotice, RawItem, RawPayload

# Fixed catalogue: one services notice, one works notice (must be excluded), one corrigendum,
# and one malformed payload (must be recorded as a parse error without stopping the run).
DUMMY_ITEMS: list[dict[str, Any]] = [
    {
        "id": "D-001",
        "type": "contract_notice",
        "published": "2026-11-20T08:00:00+01:00",
        "title": "Prestations de conseil en organisation",
        "description": "Accompagnement au changement pour une collectivité territoriale.",
        "buyer": "Commune de Testville",
        "siret": "21750001600019",
        "nature": ["services"],
        "cpv": "79411000",
        "deadline": "2026-12-15T12:00:00+01:00",
        "value": "120000.00",
        "procedure": "PROC-A",
    },
    {
        "id": "D-002",
        "type": "contract_notice",
        "published": "2026-11-21T08:00:00+01:00",
        "title": "Réfection de voirie",
        "description": "Travaux de voirie rue principale.",
        "buyer": "Commune de Testville",
        "nature": ["works"],
        "cpv": "45233140",
        "procedure": "PROC-B",
    },
    {
        "id": "D-003",
        "type": "corrigendum",
        "published": "2026-11-22T08:00:00+01:00",
        "title": "Prestations de conseil en organisation — rectificatif",
        "buyer": "Commune de Testville",
        "nature": ["services"],
        "cpv": "79411000",
        "deadline": "2026-12-22T12:00:00+01:00",
        "procedure": "PROC-A",
        "related": ["D-001"],
    },
    {"id": "D-004", "broken": True},
]


class DummyConnector(Connector):
    name = "dummy"
    source = "dummy"
    parser_version = "1"

    def __init__(self, items: list[dict[str, Any]] | None = None):
        self.items = DUMMY_ITEMS if items is None else items

    def fetch_since(
        self, cursor: dict[str, Any], *, backfill_from: date | None = None
    ) -> Iterator[RawItem]:
        start = 0 if backfill_from else int(cursor.get("next_index", 0))
        for idx in range(start, len(self.items)):
            item = self.items[idx]
            yield RawItem(
                source_id=item["id"],
                content=json.dumps(item, sort_keys=True).encode(),
                content_type="application/json",
                url=f"https://example.invalid/notices/{item['id']}",
                checkpoint={"next_index": idx + 1},
            )

    def parse(self, raw: RawPayload) -> list[NormalizedNotice]:
        data = json.loads(raw.content)
        if data.get("broken"):
            raise ValueError("malformed dummy payload")

        def dt(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value).astimezone(UTC) if value else None

        return [
            NormalizedNotice(
                source_notice_id=data["id"],
                notice_type=data["type"],
                published_at=dt(data["published"]),
                language="fr",
                title=data["title"],
                description=data.get("description"),
                buyer_name_raw=data.get("buyer"),
                buyer_siret_raw=data.get("siret"),
                procedure_identifier=data.get("procedure"),
                related_notice_ids=data.get("related", []),
                url=raw.url,
                deadline_at=dt(data.get("deadline")),
                estimated_value=data.get("value"),
                currency="EUR" if data.get("value") else None,
                contract_nature=data["nature"],
                cpv_main=data.get("cpv"),
            )
        ]
