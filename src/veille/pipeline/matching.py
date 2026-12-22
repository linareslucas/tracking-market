"""Saved-search pre-selection (spec §6, step 1): SQL filters + French full-text search.

Keywords are matched on an unstemmed, accent-insensitive index with prefixes (see
keyword_tsquery): French stemming made "communication" match "commune".

Semantics (recall first, to "not miss" badly written notices):
- strict criteria, all required: zones, amount range, procedure types, buyers in/out, minimum
  days left, status, required keywords (`all`) and excluded keywords;
- topic criteria, any one is enough: CPV codes (with hierarchy: 72000000 covers 72xxxxxx) OR
  keywords (`any`, expanded with synonyms). With neither, every procedure passing the strict
  criteria matches;
- missing data never excludes: a procedure without amount / location / deadline passes those
  filters and is flagged (amount_unknown, zone_unknown) in `prefilter`.
"""

import re
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine, func, or_, select, text, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.logging import get_logger
from veille.models import SavedSearch, SearchMatch, Synonym
from veille.parsers.common import normalize_cpv, normalize_department

log = get_logger(__name__)

DEFAULT_STATUSES = ["open", "planned"]


class SearchFilters(BaseModel):
    cpv: list[str] = Field(default_factory=list)
    departments: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    procedure_types: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=lambda: list(DEFAULT_STATUSES))
    buyers_include: list[str] = Field(default_factory=list)  # SIRET or name fragment
    buyers_exclude: list[str] = Field(default_factory=list)
    min_days_left: int | None = Field(default=None, ge=0, le=365)

    @field_validator("cpv")
    @classmethod
    def _cpv(cls, v: list[str]) -> list[str]:
        out = []
        for code in v:
            c = normalize_cpv(code)
            if c is None:
                raise ValueError(f"invalid CPV code: {code!r}")
            out.append(c)
        return out

    @field_validator("departments")
    @classmethod
    def _deps(cls, v: list[str]) -> list[str]:
        out = []
        for d in v:
            n = normalize_department(d)
            if n is None:
                raise ValueError(f"invalid département: {d!r}")
            out.append(n)
        return out


class SearchKeywords(BaseModel):
    any: list[str] = Field(default_factory=list)
    all: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)

    @field_validator("any", "all", "exclude")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        return [t.strip() for t in v if t and t.strip()]


_WORD_RE = re.compile(r"[a-z0-9]+")


def keyword_tsquery(term: str) -> str:
    """'Créations graphiques' -> 'creation:* <-> graphique:*'.

    Unstemmed, accent-insensitive, prefix-matched words in sequence. Trailing plural marks are
    dropped from the query so singular and plural both match; stemming is avoided on purpose
    ("communication" must not match "commune").
    """
    plain = unicodedata.normalize("NFKD", term).encode("ascii", "ignore").decode().lower()
    words = []
    for w in _WORD_RE.findall(plain):
        if len(w) > 4 and w[-1] in "sx":
            w = w[:-1]
        words.append(f"{w}:*")
    if not words:
        raise ValueError(f"empty keyword: {term!r}")
    return " <-> ".join(words)


def cpv_prefix(code: str) -> str:
    """79410000 -> '7941%': a code covers all its descendants."""
    stripped = code.rstrip("0")
    if len(stripped) < 2:
        stripped = code[:2]
    return stripped + "%"


def expand_terms(session: Session, terms: list[str]) -> list[list[str]]:
    """Each term becomes [term, *synonyms] (case-insensitive lookup)."""
    if not terms:
        return []
    rows = session.execute(select(Synonym.term, Synonym.variants)).all()
    table = {t.lower(): variants for t, variants in rows}
    return [[t, *[v for v in table.get(t.lower(), []) if v.lower() != t.lower()]] for t in terms]


class _Sql:
    """Tiny helper to build parameterized SQL fragments."""

    def __init__(self) -> None:
        self.params: dict[str, Any] = {}
        self._n = 0

    def p(self, value: Any) -> str:
        self._n += 1
        name = f"p{self._n}"
        self.params[name] = value
        return f":{name}"

    def tsq(self, term: str) -> str:
        return f"to_tsquery('simple', {self.p(keyword_tsquery(term))})"

    def text_match(self, groups: list[list[str]]) -> str:
        """One EXISTS clause per group (terms of a group are OR-ed: a word and its synonyms).
        The caller combines groups with OR (`any`), AND (`all`) or NOT (`exclude`)."""
        parts = []
        for group in groups:
            query = " || ".join(self.tsq(t) for t in group)
            parts.append(
                "EXISTS (SELECT 1 FROM notice_procedure_links l JOIN notices n "
                "ON n.id = l.notice_id WHERE l.procedure_id = p.id AND l.reverted_at IS NULL "
                f"AND n.keyword_tsv @@ ({query}))"
            )
        return parts


def build_query(
    session: Session, filters: SearchFilters, keywords: SearchKeywords
) -> tuple[str, dict]:
    q = _Sql()
    where = ["p.merged_into_id IS NULL", "p.notice_count > 0"]

    if filters.statuses:
        where.append(f"p.status = ANY({q.p(filters.statuses)})")
        # A stored 'open' status is only refreshed when a notice arrives: a passed deadline
        # means the procedure is closed today, whatever the stored status says.
        if "closed" not in filters.statuses:
            where.append("NOT (p.status IN ('open', 'planned') AND p.deadline_at < now())")

    deps = set(filters.departments)
    if filters.regions:
        rows = session.execute(
            text("SELECT code FROM departments WHERE region_code = ANY(:r)"),
            {"r": filters.regions},
        ).scalars()
        deps |= set(rows)
    if deps:
        where.append(f"(p.departments && {q.p(sorted(deps))} OR cardinality(p.departments) = 0)")

    if filters.amount_min is not None:
        where.append(
            f"(p.estimated_value IS NULL OR p.estimated_value >= {q.p(filters.amount_min)})"
        )
    if filters.amount_max is not None:
        where.append(
            f"(p.estimated_value IS NULL OR p.estimated_value <= {q.p(filters.amount_max)})"
        )
    if filters.procedure_types:
        where.append(
            f"(p.procedure_type IS NULL OR p.procedure_type = ANY({q.p(filters.procedure_types)}))"
        )
    if filters.min_days_left is not None:
        days = q.p(filters.min_days_left)
        where.append(
            f"(p.deadline_at IS NULL OR p.deadline_at >= now() + make_interval(days => {days}))"
        )

    def buyer_clause(values: list[str]) -> str:
        parts = []
        for v in values:
            if v.isdigit() and len(v) in (9, 14):
                # coalesce: NOT (NULL LIKE x) is NULL and would drop every buyer without SIRET
                parts.append(f"coalesce(p.buyer_siret, '') LIKE {q.p(v + '%')}")
            else:
                parts.append(
                    f"immutable_unaccent(lower(coalesce(p.buyer_name, ''))) LIKE "
                    f"'%' || immutable_unaccent(lower({q.p(v)})) || '%'"
                )
        return "(" + " OR ".join(parts) + ")"

    if filters.buyers_include:
        where.append(buyer_clause(filters.buyers_include))
    if filters.buyers_exclude:
        where.append("NOT " + buyer_clause(filters.buyers_exclude))

    # Required and excluded keywords are strict.
    for clause in q.text_match(expand_terms(session, keywords.all)):
        where.append(clause)
    for clause in q.text_match(expand_terms(session, keywords.exclude)):
        where.append("NOT " + clause)

    # Topic: CPV hierarchy OR any keyword.
    cpv_hit = "false"
    if filters.cpv:
        prefixes = [cpv_prefix(c) for c in filters.cpv]
        cpv_hit = f"EXISTS (SELECT 1 FROM unnest(p.cpv_all) c WHERE c LIKE ANY({q.p(prefixes)}))"
    any_groups = expand_terms(session, keywords.any)
    kw_hit = " OR ".join(q.text_match(any_groups)) if any_groups else "false"
    if filters.cpv or any_groups:
        where.append(f"(({cpv_hit}) OR ({kw_hit}))")

    sql = f"""
        SELECT p.id, p.version,
               ({cpv_hit}) AS cpv_hit,
               ({kw_hit}) AS keyword_hit,
               (p.estimated_value IS NULL) AS amount_unknown,
               (cardinality(p.departments) = 0) AS zone_unknown
        FROM procedures p
        WHERE {" AND ".join(where)}
    """
    return sql, q.params


def match_search(session: Session, search: SavedSearch) -> dict[str, int]:
    filters = SearchFilters.model_validate(search.filters or {})
    keywords = SearchKeywords.model_validate(search.keywords or {})
    sql, params = build_query(session, filters, keywords)
    rows = session.execute(text(sql), params).all()
    now = datetime.now(UTC)
    matched_ids = []
    new = 0
    for row in rows:
        matched_ids.append(row.id)
        reasons = {
            "cpv": bool(row.cpv_hit),
            "keywords": bool(row.keyword_hit),
            "amount_unknown": bool(row.amount_unknown),
            "zone_unknown": bool(row.zone_unknown),
        }
        stmt = pg_insert(SearchMatch).values(
            search_id=search.id,
            procedure_id=row.id,
            first_matched_at=now,
            last_matched_at=now,
            still_matches=True,
            procedure_version=row.version,
            search_version=search.version,
            prefilter=reasons,
            red_flags=[],
        )
        result = session.execute(
            stmt.on_conflict_do_update(
                constraint="uq_search_matches_pair",
                set_={
                    "last_matched_at": now,
                    "still_matches": True,
                    "procedure_version": row.version,
                    "search_version": search.version,
                    "prefilter": reasons,
                },
            ).returning(SearchMatch.first_matched_at)
        )
        if result.scalar_one() == now:
            new += 1
    gone = session.execute(
        SearchMatch.__table__.update()
        .where(
            SearchMatch.search_id == search.id,
            SearchMatch.still_matches.is_(True),
            SearchMatch.procedure_id.not_in(matched_ids) if matched_ids else true(),
        )
        .values(still_matches=False)
    ).rowcount
    search.last_matched_at = now
    return {"matched": len(matched_ids), "new": new, "no_longer_matching": gone}


def run_matching(engine: Engine, search_ids: list[int] | None = None) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {}
    with Session(engine) as session:
        query = select(SavedSearch).where(SavedSearch.active.is_(True))
        if search_ids:
            query = query.where(SavedSearch.id.in_(search_ids))
        for search in session.scalars(query.order_by(SavedSearch.id)).all():
            out[search.id] = match_search(session, search)
            session.commit()
            log.info("matching.search", search_id=search.id, **out[search.id])
    return out


def preview(session: Session, filters: dict, keywords: dict, limit: int = 50) -> list[int]:
    """Procedure ids a search would select (for the search editor)."""
    sql, params = build_query(
        session, SearchFilters.model_validate(filters), SearchKeywords.model_validate(keywords)
    )
    rows = session.execute(
        text(sql + " ORDER BY p.deadline_at NULLS LAST LIMIT :lim"), {**params, "lim": limit}
    ).all()
    return [r.id for r in rows]


def search_has_topic():
    """SQL condition: the saved search has a keyword, a CPV code or a target buyer (same rule
    as `hasTopic` in the web app). Without one it matches every open procedure."""
    return or_(
        *(
            func.jsonb_array_length(func.coalesce(col[key], text("'[]'::jsonb"))) > 0
            for col, key in (
                (SavedSearch.keywords, "any"),
                (SavedSearch.keywords, "all"),
                (SavedSearch.filters, "cpv"),
                (SavedSearch.filters, "buyers_include"),
            )
        )
    )
