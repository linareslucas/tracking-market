"""Free-text search over every procedure ("search engine" page), without a saved search.

Query syntax, on purpose minimal: words are all required, "quoted words" are matched as a
phrase, and a leading minus (-word, -"some words") excludes. Each term is looked up in the
notices (title and description, same unstemmed index as saved searches) and in the buyer name.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from veille.pipeline.matching import keyword_tsquery

MAX_TERMS = 12
SORTS = {
    "relevance": "rank DESC, p.first_published_at DESC NULLS LAST",
    "published": "p.first_published_at DESC NULLS LAST",
    "deadline": "(p.deadline_at < now()), p.deadline_at ASC NULLS LAST",
    "amount": "p.estimated_value DESC NULLS LAST",
}
# Too frequent to carry meaning; kept inside quoted phrases.
STOPWORDS = frozenset(
    ("a", "au", "aux", "avec", "ce", "ces", "d", "dans", "de", "des", "du", "en", "et", "l")
    + ("la", "le", "les", "ou", "par", "pour", "sur", "un", "une")
)
_TOKEN_RE = re.compile(r'(-?)(?:"([^"]*)"?|(\S+))')


@dataclass
class ParsedQuery:
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)


def _usable(term: str) -> bool:
    try:
        keyword_tsquery(term)
    except ValueError:
        return False
    return True


def parse_query(q: str) -> ParsedQuery:
    out = ParsedQuery()
    fallback: list[str] = []
    for minus, phrase, word in _TOKEN_RE.findall(q):
        term = (phrase or word).strip()
        if not _usable(term):
            continue
        if not phrase and not minus and term.lower() in STOPWORDS:
            fallback.append(term)
            continue
        target = out.exclude if minus else out.include
        if term not in target and len(out.include) + len(out.exclude) < MAX_TERMS:
            target.append(term)
    if not out.include and not out.exclude:
        out.include = fallback[:MAX_TERMS]
    return out


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def explore(
    session: Session,
    q: str,
    *,
    open_only: bool = True,
    regions: list[str] | None = None,
    sort: str = "relevance",
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Returns the parsed terms, the total and one page of procedure ids, best first."""
    parsed = parse_query(q)
    result: dict[str, Any] = {
        "terms": parsed.include,
        "excluded": parsed.exclude,
        "total": 0,
        "ids": [],
    }
    if not parsed.include and not parsed.exclude:
        return result

    params: dict[str, Any] = {}
    where = ["p.merged_into_id IS NULL", "p.notice_count > 0"]

    def hit(i: int, term: str) -> str:
        params[f"q{i}"] = keyword_tsquery(term)
        params[f"b{i}"] = _like(term)
        # IN (uncorrelated) lets PostgreSQL hash the ids once, even combined with OR.
        return (
            "(p.id IN (SELECT l.procedure_id FROM notices n JOIN notice_procedure_links l "
            "ON l.notice_id = n.id AND l.reverted_at IS NULL "
            f"WHERE n.keyword_tsv @@ to_tsquery('simple', :q{i})) "
            "OR immutable_unaccent(lower(coalesce(p.buyer_name, ''))) "
            f"LIKE immutable_unaccent(lower(:b{i})))"
        )

    terms = [(i, t) for i, t in enumerate(parsed.include + parsed.exclude)]
    for i, term in terms:
        clause = hit(i, term)
        where.append(clause if i < len(parsed.include) else f"NOT {clause}")

    if open_only:
        where.append("p.status IN ('open', 'planned')")
        where.append("(p.deadline_at IS NULL OR p.deadline_at >= now())")
    if regions:
        params["regions"] = regions
        where.append(
            "p.departments && ARRAY(SELECT code::text FROM departments "
            "WHERE region_code = ANY(:regions))"
        )
    condition = " AND ".join(where)
    result["total"] = session.execute(
        text(f"SELECT count(*) FROM procedures p WHERE {condition}"), params
    ).scalar_one()

    # A term in the title weighs more than one buried in the description.
    title = "to_tsvector('simple', immutable_unaccent(lower(coalesce(p.canonical_title, ''))))"
    ranks = [
        f"({title} @@ to_tsquery('simple', :q{i}))::int" for i, _ in terms[: len(parsed.include)]
    ]
    rank = " + ".join(ranks) or "0"
    result["ids"] = list(
        session.execute(
            text(
                f"SELECT p.id, ({rank}) AS rank FROM procedures p WHERE {condition} "
                f"ORDER BY {SORTS[sort]}, p.id DESC LIMIT :lim OFFSET :off"
            ),
            {**params, "lim": limit, "off": offset},
        ).scalars()
    )
    return result
