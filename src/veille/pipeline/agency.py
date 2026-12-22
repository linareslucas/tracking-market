"""What the tool knows of the agency: its own site (projects, skills, team) and the public
contracts it won (DECP). Used by the AI to choose the "sélection du jour"."""

import html
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.config import Settings, get_settings
from veille.logging import get_logger
from veille.models import AgencyDocument

log = get_logger(__name__)

SKIPPED_PAGES = ("mentions-legales.html", "contact.html", "projets.html")
MAX_PAGES = 600
PAGE_CHARS = 1800  # per general page in the prompt
PROJECT_CHARS = 260  # per project summary in the prompt
_HREF_RE = re.compile(r'href="([^"#?]+\.html)')
_CARD_RE = re.compile(
    r'<a class="pcard[^>]*href="([^"]+)".*?<span class="meta">(.*?)</span>\s*<h3>(.*?)</h3>', re.S
)


def _text(fragment: str) -> str:
    fragment = re.sub(r"<(script|style|svg)\b.*?</\1>", " ", fragment, flags=re.S)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(fragment)).strip()


def _first(pattern: str, page: str) -> str | None:
    m = re.search(pattern, page, re.S)
    return (_text(m.group(1)) or None) if m else None


def parse_cards(listing: str, base_url: str) -> dict[str, dict[str, str]]:
    """Project list page: URL -> {client, year} ("Bordeaux Métropole · 2024")."""
    out = {}
    for href, meta, _title in _CARD_RE.findall(listing):
        client, _, year = _text(meta).rpartition(" · ")
        out[urljoin(base_url, href)] = {"client": client, "year": year}
    return out


def parse_page(url: str, page: str, card: dict[str, str] | None = None) -> dict[str, Any] | None:
    m = re.search(r"<main.*?</main>", page, re.S)
    main = m.group(0) if m else page
    title = _first(r"<h1[^>]*>(.*?)</h1>", main) or _first(r"<title>(.*?)</title>", page)
    if not title:
        return None
    is_project = "/projets/" in urlsplit(url).path
    facts = {
        _text(k): _text(v)
        for k, v in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", main, re.S)
    }
    # People are not needed to judge a tender.
    facts.pop("Pilotage", None)
    skills = [_text(s) for s in re.findall(r'<a class="cchip"[^>]*>.*?</b>(.*?)</a>', main, re.S)]
    if skills:
        facts["Compétences"] = ", ".join(skills)
    question = _first(r'<div class="qbox[^>]*>.*?<p>(.*?)</p>', main)
    lead = _first(r'<p class="lead">(.*?)</p>', main)
    summary = " ".join(x for x in (lead, question) if x)
    if summary:
        facts["Résumé"] = summary
    body = _text(main)
    # The end of a project page only lists other projects.
    body = body.split("Autres projets Continuer la visite")[0].strip()
    card = card or {}
    return {
        "url": url,
        "kind": "project" if is_project else "page",
        "title": title,
        "client": card.get("client") or None,
        "year": card.get("year") or facts.get("Année"),
        "facts": facts,
        "body": body,
    }


def refresh_agency_site(
    engine: Engine,
    *,
    settings: Settings | None = None,
    client: httpx.Client | None = None,
    delay: float = 0.15,
) -> dict[str, int]:
    """Read the agency's own site and replace what we knew. An incomplete crawl never deletes."""
    s = settings or get_settings()
    base = s.agency_site_url.rstrip("/") + "/"
    host = urlsplit(base).netloc
    own = client is None
    client = client or httpx.Client(
        headers={"User-Agent": s.http_user_agent}, timeout=30, follow_redirects=True
    )
    pages: dict[str, dict[str, Any]] = {}
    failed = 0
    try:
        listing = client.get(urljoin(base, "projets.html"))
        listing.raise_for_status()
        cards = parse_cards(listing.text, str(listing.url))
        queue = [urljoin(base, "index.html"), *cards]
        queue += [urljoin(str(listing.url), h) for h in _HREF_RE.findall(listing.text)]
        seen: set[str] = set()
        while queue and len(seen) < MAX_PAGES:
            url = queue.pop(0)
            if url in seen or urlsplit(url).netloc != host or url.endswith(SKIPPED_PAGES):
                continue
            seen.add(url)
            try:
                r = client.get(url)
                r.raise_for_status()
            except httpx.HTTPError as exc:
                failed += 1
                log.warning("agency.page_failed", url=url, error=str(exc))
                continue
            queue += [urljoin(url, h) for h in _HREF_RE.findall(r.text)]
            if doc := parse_page(url, r.text, cards.get(url)):
                pages[url] = doc
            time.sleep(delay)
    finally:
        if own:
            client.close()

    with Session(engine) as session:
        before = session.scalar(select(func.count()).select_from(AgencyDocument)) or 0
        for doc in pages.values():
            stmt = pg_insert(AgencyDocument).values(**doc)
            session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["url"],
                    set_={k: stmt.excluded[k] for k in doc if k != "url"}
                    | {"fetched_at": func.now()},
                )
            )
        removed = 0
        if pages and not failed and len(pages) >= before / 2:
            removed = session.execute(
                delete(AgencyDocument).where(AgencyDocument.url.not_in(list(pages)))
            ).rowcount
        session.commit()
    stats = {
        "pages": len(pages),
        "projects": sum(d["kind"] == "project" for d in pages.values()),
        "failed": failed,
        "removed": removed,
    }
    log.info("agency.refreshed", **stats)
    return stats


def past_contracts(session: Session, siren: str) -> list[dict[str, Any]]:
    """Contracts won by the agency. DECP repeats a contract per office, amendment and
    publication: one line is kept per buyer and object, with its first notification."""
    if not siren:
        return []
    rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (left(buyer_siret, 9), md5(lower(btrim(object))))
                   btrim(buyer_name) AS buyer, left(buyer_siret, 9) AS buyer_siren,
                   btrim(object) AS object, notified_at,
                   max(amount) OVER (
                       PARTITION BY left(buyer_siret, 9), md5(lower(btrim(object)))) AS amount,
                   cpv, duration_months
            FROM decp_contracts
            WHERE left(supplier_id, 9) = :siren AND object IS NOT NULL
            ORDER BY left(buyer_siret, 9), md5(lower(btrim(object))), notified_at NULLS LAST
            """
        ),
        {"siren": siren},
    ).mappings()
    return sorted((dict(r) for r in rows), key=lambda r: (str(r["notified_at"] or ""), r["object"]))


@dataclass
class AgencyProfile:
    text: str
    # Reference code used in the prompt ("P12", "M3") -> what the app shows for it.
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    client_sirens: set[str] = field(default_factory=set)
    projects: int = 0
    contracts: int = 0


def build_profile(session: Session, settings: Settings | None = None) -> AgencyProfile:
    """Deterministic text (same bytes for the same data): it is the cached prompt prefix."""
    s = settings or get_settings()
    docs = session.scalars(select(AgencyDocument).order_by(AgencyDocument.id)).all()
    contracts = past_contracts(session, s.agency_siren)
    profile = AgencyProfile(text="")
    lines = [f"# L'agence {s.agency_name}", "", "## Présentation (site de l'agence)"]
    for d in docs:
        if d.kind == "page":
            lines.append(f"\n### {d.title}\n{d.body[:PAGE_CHARS]}")
    lines.append("\n## Projets réalisés (site de l'agence)")
    for d in docs:
        if d.kind != "project":
            continue
        code = f"P{d.id}"
        who = ", ".join(x for x in (d.client, d.year) if x)
        extra = [
            d.facts.get("Territoire"),
            d.facts.get("Budget"),
            d.facts.get("Compétences"),
            (d.facts.get("Résumé") or d.body)[:PROJECT_CHARS],
        ]
        lines.append(f"[{code}] {d.title} ({who}) — " + " ; ".join(x for x in extra if x))
        profile.evidence[code] = {
            "label": f"{d.title} ({who})" if who else d.title,
            "url": d.url,
        }
        profile.projects += 1
    lines.append("\n## Marchés publics déjà gagnés (données publiques DECP)")
    for i, c in enumerate(contracts, 1):
        code = f"M{i}"
        year = str(c["notified_at"])[:4] if c["notified_at"] else "date inconnue"
        amount = f"{c['amount']:.0f} €" if c["amount"] else "montant non publié"
        lines.append(
            f"[{code}] {year}, {c['buyer']} : {c['object'][:300]} "
            f"({amount}, CPV {c['cpv'] or 'inconnu'})"
        )
        profile.evidence[code] = {
            "label": f"Marché gagné en {year} : {c['object'][:140]} ({c['buyer']})",
            "url": None,
        }
        if c["buyer_siren"]:
            profile.client_sirens.add(c["buyer_siren"])
        profile.contracts += 1
    profile.text = "\n".join(lines)
    return profile
