"""TED connector — daily OJ S packages (France only for now).

Fetch: `https://ted.europa.eu/packages/daily/{YYYY}{NNNNN}` is a tar.gz of every eForms XML of one
OJ S issue (~3,500 notices, ~18 MB). Individual notice pages sit behind an AWS WAF challenge and
must not be used. The cursor is the last processed issue ("231/2026"); the next issues are tried
until a 404 (issue not published yet: OJ S has no weekend issues). A backfill date is resolved
to an issue number with the anonymous Search API (`ojs-number` field).

Only French notices are kept: buyer in France or place of performance in France. A cheap byte
pre-filter avoids parsing ~90 % of the package; candidates are confirmed by parsing.
"""

import re
import tarfile
import tempfile
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Any

from veille.connectors.base import Connector, NormalizedNotice, RawItem, RawPayload
from veille.connectors.http import HttpClient
from veille.logging import get_logger
from veille.parsers import eforms
from veille.parsers.common import PARIS
from veille.parsers.eforms_pivot import apply_eforms

log = get_logger(__name__)

PACKAGE_URL = "https://ted.europa.eu/packages/daily/{year}{number:05d}"
SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"
NOTICE_URL = "https://ted.europa.eu/fr/notice/-/detail/{pub}"
# France plus the overseas collectivities that have their own ISO code in eForms
# (the overseas départements 971-976 use FRA). Found during the backfill: Saint-Pierre-et-
# Miquelon buyers publish with country SPM.
FRENCH_COUNTRIES = ("FRA", "SPM", "BLM", "MAF", "WLF", "PYF", "NCL", "ATF")
DEFAULT_LOOKBACK_DAYS = 3
MAX_GAP = 3  # consecutive missing issue numbers tolerated before stopping
_COUNTRY_MARKS = tuple(f'listName="country">{c}<'.encode() for c in FRENCH_COUNTRIES)
_FILE_RE = re.compile(r"(\d{8})_(\d{4})\.xml$")


def parse_ojs(value: str) -> tuple[int, int]:
    number, year = value.split("/")
    return int(year), int(number)


def format_ojs(year: int, number: int) -> str:
    return f"{number}/{year}"


def publication_number_from_member(name: str) -> str | None:
    """'20261127_231/00824619_2026.xml' -> '824619-2026'."""
    m = _FILE_RE.search(name)
    return f"{int(m.group(1))}-{m.group(2)}" if m else None


def is_french(ef: eforms.EformsNotice) -> bool:
    if any(b.country in FRENCH_COUNTRIES for b in ef.buyers):
        return True
    return any(n.startswith("FR") for n in ef.nuts)


class TedConnector(Connector):
    name = "ted"
    source = "ted"
    parser_version = "1"

    def __init__(self, http: HttpClient | None = None, today: date | None = None):
        self._http = http
        self._today = today

    @property
    def http(self) -> HttpClient:
        if self._http is None:
            self._http = HttpClient(min_interval_s=1.0)
        return self._http

    def today(self) -> date:
        return self._today or datetime.now(PARIS).date()

    # --- issue resolution -------------------------------------------------------------------

    def issue_for_date(self, day: date) -> tuple[int, int] | None:
        """First OJ S issue published on or after `day` (within a week)."""
        for offset in range(8):
            d = day + timedelta(days=offset)
            if d > self.today():
                return None
            data = self.http.post_json(
                SEARCH_URL,
                json={
                    "query": f"publication-date={d:%Y%m%d}",
                    "fields": ["ojs-number"],
                    "limit": 1,
                },
            )
            notices = data.get("notices") or []
            if notices and notices[0].get("ojs-number"):
                return parse_ojs(notices[0]["ojs-number"])
        return None

    def download_package(self, year: int, number: int) -> bytes | None:
        url = PACKAGE_URL.format(year=year, number=number)
        response = self.http.client.get(url)  # 404 is a normal answer here: no retry loop
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            response = self.http.get(url)  # transient errors: go through the retrying client
        content_type = response.headers.get("content-type", "")
        if "gzip" not in content_type and not response.content[:2] == b"\x1f\x8b":
            raise RuntimeError(f"unexpected package content-type {content_type!r} for {url}")
        return response.content

    def iter_package(self, data: bytes, ojs: str) -> Iterator[RawItem]:
        with tempfile.TemporaryFile() as tmp:
            tmp.write(data)
            tmp.seek(0)
            with tarfile.open(fileobj=tmp, mode="r:gz") as tar:
                for member in tar:
                    if not member.isfile() or not member.name.endswith(".xml"):
                        continue
                    pub = publication_number_from_member(member.name)
                    fh = tar.extractfile(member)
                    if pub is None or fh is None:
                        continue
                    content = fh.read()
                    if not any(mark in content for mark in _COUNTRY_MARKS):
                        continue
                    try:
                        tree = eforms.xml_to_tree(content)
                        if eforms.is_non_procurement(tree):
                            continue
                        ef = eforms.parse_tree(tree)
                    except Exception:
                        # Keep it: the pipeline will record the parse error for this document.
                        log.warning("ted.prefilter_parse_failed", publication=pub)
                    else:
                        if not is_french(ef):
                            continue
                    yield RawItem(
                        source_id=pub,
                        content=content,
                        content_type="application/xml",
                        url=NOTICE_URL.format(pub=pub),
                        meta={"ojs": ojs, "package_member": member.name},
                    )

    # --- fetch -----------------------------------------------------------------------------

    def fetch_since(
        self, cursor: dict[str, Any], *, backfill_from: date | None = None
    ) -> Iterator[RawItem]:
        if backfill_from or not cursor.get("last_ojs"):
            start_day = backfill_from or self.today() - timedelta(days=DEFAULT_LOOKBACK_DAYS)
            first = self.issue_for_date(start_day)
            if first is None:
                return
            year, number = first
        else:
            year, number = parse_ojs(cursor["last_ojs"])
            number += 1

        gap = 0
        while gap < MAX_GAP:
            data = self.download_package(year, number)
            if data is None:
                if number > 240 and year < self.today().year:
                    year, number, gap = year + 1, 1, 0  # new year: numbering restarts
                    continue
                gap += 1
                number += 1
                continue
            gap = 0
            ojs = format_ojs(year, number)
            items = list(self.iter_package(data, ojs))
            log.info("ted.package", ojs=ojs, french=len(items), size=len(data))
            for i, item in enumerate(items):
                if i == len(items) - 1:
                    item.checkpoint = {"last_ojs": ojs}
                yield item
            number += 1

    # --- parse -----------------------------------------------------------------------------

    def parse(self, raw: RawPayload) -> list[NormalizedNotice]:
        if eforms.is_non_procurement(eforms.xml_to_tree(raw.content)):
            return []  # recorded as 'skipped'
        return [parse_ted_xml(raw.content, raw.source_id, raw.url)]

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None


def parse_ted_xml(content: bytes, publication_number: str, url: str | None) -> NormalizedNotice:
    ef = eforms.parse_tree(eforms.xml_to_tree(content))
    notice = NormalizedNotice(
        source_notice_id=publication_number,
        version=1,
        notice_type=eforms.pivot_notice_type(ef),
        notice_subtype=ef.notice_type_code,
        published_at=ef.published_at or ef.issue_at,
        language=eforms.LANGUAGES.get(ef.language or "", (ef.language or "")[:2].lower() or None),
        title=ef.title,
        buyer_name_raw=ef.buyers[0].name if ef.buyers else None,
        procedure_identifier=ef.contract_folder_id,
        url=url,
        deadline_at=ef.deadline_at,
        procedure_type=eforms.PROCEDURE_TYPES.get(ef.procedure_code or "", ef.procedure_code),
        contract_nature=ef.natures,
    )
    apply_eforms(notice, ef)
    notice.payload["notice_uuid"] = ef.notice_uuid
    if ef.changed_notice_id:
        notice.payload["changed_notice_uuid"] = ef.changed_notice_id
    return notice
