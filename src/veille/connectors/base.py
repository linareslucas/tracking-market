"""Common connector interface.

A connector knows how to (1) fetch raw items newer than a cursor and (2) parse one raw payload
into zero or more normalized notices. It never touches the database: the pipeline handles
storage, idempotence, cursors and run bookkeeping, so one connector failing cannot affect others.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

NoticeType = Literal[
    "pin", "contract_notice", "corrigendum", "award", "cancellation", "modification", "other"
]


@dataclass
class RawItem:
    """One raw payload as fetched. `checkpoint`, if set, is persisted as the connector cursor
    once this item (and every item before it) has been safely stored."""

    source_id: str
    content: bytes
    content_type: str
    url: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    checkpoint: dict[str, Any] | None = None


@dataclass
class RawPayload:
    """What a parser receives: the stored bytes plus provenance."""

    source: str
    source_id: str
    content: bytes
    content_type: str
    url: str | None
    fetched_at: datetime
    meta: dict[str, Any]


class NormalizedLot(BaseModel):
    lot_key: str
    title: str | None = None
    description: str | None = None
    cpv_main: str | None = None
    cpv_additional: list[str] = Field(default_factory=list)
    estimated_value: Decimal | None = None
    nature: str | None = None


class NormalizedNotice(BaseModel):
    """Pivot model (field names inspired by OCDS / eForms)."""

    source_notice_id: str
    version: int = 1
    notice_type: NoticeType
    notice_subtype: str | None = None
    published_at: datetime | None = None
    language: str | None = None
    title: str | None = None
    description: str | None = None
    buyer_name_raw: str | None = None
    buyer_siret_raw: str | None = None
    procedure_identifier: str | None = None
    related_notice_ids: list[str] = Field(default_factory=list)
    url: str | None = None
    deadline_at: datetime | None = None
    estimated_value: Decimal | None = None
    currency: str | None = None
    procedure_type: str | None = None
    contract_nature: list[str] = Field(default_factory=list)
    # Natures declared as secondary (eForms ProcurementAdditionalType), e.g. supplies + services.
    contract_nature_additional: list[str] = Field(default_factory=list)
    cpv_main: str | None = None
    cpv_additional: list[str] = Field(default_factory=list)
    nuts_codes: list[str] = Field(default_factory=list)
    postcodes: list[str] = Field(default_factory=list)
    departments: list[str] = Field(default_factory=list)
    lots: list[NormalizedLot] = Field(default_factory=list)
    payload: dict[str, Any] = Field(default_factory=dict)


class Connector(ABC):
    """Base class. Subclasses set `name`, `source` and `parser_version`."""

    name: ClassVar[str]
    source: ClassVar[str]
    parser_version: ClassVar[str] = "1"

    @abstractmethod
    def fetch_since(
        self, cursor: dict[str, Any], *, backfill_from: date | None = None
    ) -> Iterator[RawItem]:
        """Yield raw items newer than `cursor`. In backfill mode, start at `backfill_from`
        instead (the pipeline then does not move the stored cursor)."""

    @abstractmethod
    def parse(self, raw: RawPayload) -> list[NormalizedNotice]:
        """Parse one stored payload. Raise on malformed input; the pipeline records the error."""

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release resources (HTTP clients, browsers)."""
