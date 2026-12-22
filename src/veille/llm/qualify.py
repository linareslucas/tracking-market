"""LLM qualification of pre-selected procedures (spec §6, step 2).

For each (search, procedure) pair whose cached qualification is missing or stale (procedure or
search version changed), Claude returns a JSON object: score 0-100, 3-line summary, why it
matches, red flags. Results are cached on search_matches; token usage and cost are recorded per
day in llm_usage and a hard daily budget stops calls when reached.

Without ANTHROPIC_API_KEY the step is skipped: the tool keeps working without AI scores.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.config import Settings, get_settings
from veille.logging import get_logger
from veille.models import (
    LlmUsage,
    MatchFeedback,
    Notice,
    NoticeProcedureLink,
    Procedure,
    SavedSearch,
    SearchMatch,
)
from veille.pipeline.matching import search_has_topic
from veille.referentials import cpv_codes

log = get_logger(__name__)
PARIS = ZoneInfo("Europe/Paris")
PURPOSE = "qualification"
PROMPT_VERSION = "q1"

# USD per million tokens (input, output). Cache reads ~0.1x input, writes ~1.25x input.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
}

SYSTEM_PROMPT = """\
Tu es analyste en marchés publics pour une petite agence française qui répond à des appels \
d'offres de services. Pour chaque procédure, tu évalues si elle correspond à ce que l'équipe \
cherche, décrit dans « Recherche ». Tu écris en français, de façon factuelle et concise.

Barème du score (0 à 100) :
- 80-100 : correspond clairement à la recherche, l'équipe devrait l'étudier ;
- 50-79 : correspond en partie (un lot, une partie de la prestation) ou il faut vérifier ;
- 20-49 : lien faible (simple mention du sujet, prestation principale différente) ;
- 0-19 : hors sujet ou explicitement exclu par la recherche.

Règles :
- Appuie-toi uniquement sur le texte fourni. N'invente aucune information : si une donnée \
manque, écris « non précisé ».
- summary : exactement 3 lignes séparées par des retours à la ligne :
  « Objet : … », « Acheteur : … », « Montant et date limite : … ».
- why : 1 à 3 phrases qui expliquent le score en citant les éléments du texte (lots, prestations, \
exclusions de la recherche).
- red_flags : uniquement les signaux présents dans le texte, formulés en quelques mots, parmi \
par exemple : allotissement (préciser les lots pertinents), visite obligatoire, délai court \
(moins de 15 jours), références ou certifications exigées, montant non publié, marché réservé, \
groupement imposé, présentation orale ou maquette demandée. Liste vide s'il n'y en a pas."""

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "summary": {"type": "string"},
        "why": {"type": "string"},
        "red_flags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "summary", "why", "red_flags"],
    "additionalProperties": False,
}


class Qualification(BaseModel):
    score: int
    summary: str = Field(min_length=1)
    why: str = Field(min_length=1)
    red_flags: list[str] = Field(default_factory=list)

    @field_validator("score")
    @classmethod
    def _clamp(cls, v: int) -> int:
        return max(0, min(100, v))


@dataclass
class CallUsage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def cost_usd(self) -> Decimal:
        price_in, price_out = PRICES.get(self.model, PRICES["claude-opus-5-5"])
        million = Decimal(1_000_000)
        return (
            Decimal(self.input_tokens) * price_in
            + Decimal(self.cache_write_tokens) * price_in * Decimal("1.25")
            + Decimal(self.cache_read_tokens) * price_in * Decimal("0.1")
            + Decimal(self.output_tokens) * price_out
        ) / million


class QualificationError(RuntimeError):
    pass


# A qualifier takes (system blocks, user text) and returns (result, usage).
Qualifier = Callable[[list[dict[str, Any]], str], tuple[Qualification, CallUsage]]


class AnthropicJson:
    """One Messages call constrained to a JSON schema. Returns (JSON text, usage)."""

    def __init__(self, settings: Settings | None = None, timeout: float = 90.0):
        import anthropic

        self.settings = settings or get_settings()
        self.client = anthropic.Anthropic(max_retries=3, timeout=timeout)

    def complete(
        self,
        system: list[dict[str, Any]],
        user_text: str,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str,
    ) -> tuple[str, CallUsage]:
        s = self.settings
        response = self.client.messages.create(
            model=s.llm_model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_text}],
            output_config={
                "format": {"type": "json_schema", "schema": schema},
                "effort": effort,
            },
        )
        u = response.usage
        usage = CallUsage(
            model=s.llm_model,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        )
        if response.stop_reason == "refusal":
            raise QualificationError(f"refused ({getattr(response, 'stop_details', None)})")
        if response.stop_reason == "max_tokens":
            raise QualificationError("response truncated (max_tokens)")
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise QualificationError("no text block in response")
        return text, usage


class AnthropicQualifier(AnthropicJson):
    def __call__(
        self, system: list[dict[str, Any]], user_text: str
    ) -> tuple[Qualification, CallUsage]:
        text, usage = self.complete(
            system, user_text, OUTPUT_SCHEMA, max_tokens=2000, effort=self.settings.llm_effort
        )
        return Qualification.model_validate_json(text), usage


# --- prompt construction -------------------------------------------------------------------


def _fmt_dt(value: datetime | None) -> str:
    if value is None:
        return "non précisée"
    return value.astimezone(PARIS).strftime("%d/%m/%Y %H:%M")


def search_block(session: Session, search: SavedSearch, max_examples: int = 6) -> str:
    filters, keywords = search.filters or {}, search.keywords or {}
    labels = cpv_codes()
    cpv_lines = [
        f"{c} ({labels[c].label_fr})" if c in labels else c for c in filters.get("cpv", [])
    ]
    lines = [
        f"Recherche : {search.name}",
        f"Description : {search.nl_description or '(non renseignée)'}",
    ]
    if cpv_lines:
        lines.append("Codes CPV suivis : " + "; ".join(cpv_lines))
    if keywords.get("any"):
        lines.append("Mots-clés : " + ", ".join(keywords["any"]))
    if keywords.get("all"):
        lines.append("Mots-clés obligatoires : " + ", ".join(keywords["all"]))
    if keywords.get("exclude"):
        lines.append("À exclure : " + ", ".join(keywords["exclude"]))

    examples = []
    for relevant in (True, False):
        rows = session.execute(
            select(Procedure.canonical_title, MatchFeedback.note)
            .join(Procedure, Procedure.id == MatchFeedback.procedure_id)
            .where(MatchFeedback.search_id == search.id, MatchFeedback.relevant.is_(relevant))
            .order_by(MatchFeedback.created_at.desc())
            .limit(max_examples)
        ).all()
        tag = "PERTINENT" if relevant else "NON PERTINENT"
        examples += [f"- [{tag}] {t}" + (f" — {n}" if n else "") for t, n in rows]
    if examples:
        lines.append("\nExemples jugés par l'équipe (à prendre en compte) :")
        lines += examples
    return "\n".join(lines)


def procedure_text(session: Session, proc: Procedure, max_chars: int) -> str:
    labels = cpv_codes()
    notices = session.scalars(
        select(Notice)
        .join(NoticeProcedureLink, NoticeProcedureLink.notice_id == Notice.id)
        .where(
            NoticeProcedureLink.procedure_id == proc.id, NoticeProcedureLink.reverted_at.is_(None)
        )
        .order_by(Notice.published_at)
    ).all()
    value = (
        f"{proc.estimated_value:,.0f} {proc.currency or 'EUR'}".replace(",", " ")
        if proc.estimated_value is not None
        else "non publié"
    )
    cpvs = [f"{c} ({labels[c].label_fr})" if c in labels else c for c in proc.cpv_all[:8]]
    lines = [
        f"Titre : {proc.canonical_title}",
        f"Acheteur : {proc.buyer_name or 'non précisé'}",
        f"Départements : {', '.join(proc.departments) or 'non précisé'}",
        f"Type de procédure : {proc.procedure_type or 'non précisé'}",
        f"Date limite de réponse : {_fmt_dt(proc.deadline_at)}",
        f"Montant estimé : {value}",
        f"CPV : {'; '.join(cpvs) or 'non précisé'}",
    ]
    lots = []
    for n in notices:
        for lot in n.lots_json or []:
            if lot.get("title"):
                lots.append(f"- {lot['lot_key']} : {lot['title']}")
    if lots:
        lines.append("Lots :\n" + "\n".join(dict.fromkeys(lots)))
    descriptions = list(dict.fromkeys(n.description for n in notices if n.description))
    body = "\n\n".join(descriptions)
    if len(body) > max_chars:
        body = body[:max_chars] + "\n[… description tronquée pour limiter la taille]"
    lines.append(f"Description :\n{body or 'non précisée'}")
    changes = [c for n in notices for c in (n.payload_json or {}).get("changes") or []]
    if changes:
        lines.append("Rectificatifs : " + " | ".join(changes[-3:]))
    return "\n".join(lines)


# --- run ---------------------------------------------------------------------------------


def paris_today() -> Any:
    return datetime.now(PARIS).date()


def spent_today(session: Session) -> Decimal:
    return session.scalar(
        select(func.coalesce(func.sum(LlmUsage.cost_usd), 0)).where(LlmUsage.day == paris_today())
    ) or Decimal(0)


def record_usage(session: Session, usage: CallUsage, purpose: str = PURPOSE) -> None:
    stmt = pg_insert(LlmUsage).values(
        day=paris_today(),
        model=usage.model,
        purpose=purpose,
        calls=1,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        cache_write_tokens=usage.cache_write_tokens,
        cost_usd=usage.cost_usd,
    )
    t = LlmUsage.__table__.c
    session.execute(
        stmt.on_conflict_do_update(
            constraint="uq_llm_usage_key",
            set_={
                "calls": t.calls + 1,
                "input_tokens": t.input_tokens + stmt.excluded.input_tokens,
                "output_tokens": t.output_tokens + stmt.excluded.output_tokens,
                "cache_read_tokens": t.cache_read_tokens + stmt.excluded.cache_read_tokens,
                "cache_write_tokens": t.cache_write_tokens + stmt.excluded.cache_write_tokens,
                "cost_usd": t.cost_usd + stmt.excluded.cost_usd,
            },
        )
    )


def pending_matches(
    session: Session, limit: int
) -> list[tuple[SearchMatch, Procedure, SavedSearch]]:
    rows = session.execute(
        select(SearchMatch, Procedure, SavedSearch)
        .join(Procedure, Procedure.id == SearchMatch.procedure_id)
        .join(SavedSearch, SavedSearch.id == SearchMatch.search_id)
        .where(
            SearchMatch.still_matches.is_(True),
            SavedSearch.active.is_(True),
            # Without any topic a search returns every open procedure: not worth paying for.
            search_has_topic(),
            Procedure.status.in_(("open", "planned")),
            or_(Procedure.deadline_at.is_(None), Procedure.deadline_at > func.now()),
            or_(
                SearchMatch.qualified_at.is_(None),
                SearchMatch.qualified_procedure_version != Procedure.version,
                SearchMatch.qualified_search_version != SavedSearch.version,
            ),
        )
        .order_by(SearchMatch.first_matched_at.desc(), SearchMatch.id)
        .limit(limit)
    ).all()
    return [tuple(r) for r in rows]


def run_qualification(
    engine: Engine,
    qualifier: Qualifier | None = None,
    *,
    limit: int = 300,
    settings: Settings | None = None,
) -> dict[str, Any]:
    s = settings or get_settings()
    stats: dict[str, Any] = {"qualified": 0, "errors": 0, "skipped": None, "cost_usd": 0.0}
    if s.llm_daily_budget_usd <= 0:
        stats["skipped"] = "disabled (budget 0)"
        return stats
    if qualifier is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            stats["skipped"] = "no ANTHROPIC_API_KEY"
            log.info("llm.skipped", reason=stats["skipped"])
            return stats
        qualifier = AnthropicQualifier(s)

    budget = Decimal(str(s.llm_daily_budget_usd))
    with Session(engine) as session:
        search_blocks: dict[int, str] = {}
        for match, proc, search in pending_matches(session, limit):
            if spent_today(session) >= budget:
                stats["skipped"] = "daily budget reached"
                log.warning("llm.budget_reached", budget_usd=float(budget))
                break
            if search.id not in search_blocks:
                search_blocks[search.id] = search_block(session, search)
            system = [
                {"type": "text", "text": SYSTEM_PROMPT},
                {
                    "type": "text",
                    "text": search_blocks[search.id],
                    "cache_control": {"type": "ephemeral"},
                },
            ]
            try:
                result, usage = qualifier(
                    system, procedure_text(session, proc, s.llm_max_description_chars)
                )
            except Exception as exc:  # one bad call must not stop the run
                match.qualification_error = f"{type(exc).__name__}: {exc}"[:2000]
                stats["errors"] += 1
                log.warning("llm.error", match_id=match.id, error=match.qualification_error)
                session.commit()
                continue
            record_usage(session, usage)
            match.score, match.summary, match.why = result.score, result.summary, result.why
            match.red_flags = result.red_flags
            match.qualification_model = f"{usage.model}/{PROMPT_VERSION}"
            match.qualified_procedure_version = proc.version
            match.qualified_search_version = search.version
            match.qualified_at = datetime.now(UTC)
            match.qualification_error = None
            stats["qualified"] += 1
            stats["cost_usd"] += float(usage.cost_usd)
            session.commit()
    log.info("llm.done", **stats)
    return stats
