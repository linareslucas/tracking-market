"""Best-effort extraction from BOAMP's own (non-eForms) schemas: FNSimple, MAPA, DSP.

These schemas vary a lot between families and notice kinds (initial / rectificatif /
attribution / annulation), and MAPA has no CPV at all. The uniform ODS indexed fields are the
backbone of the BOAMP parser; this module only enriches them. Paths come from the frequency
analysis of real records (see docs/ANALYSIS.md).
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from veille.parsers.common import as_list, clean_text, normalize_cpv, normalize_siret, parse_decimal

NATURE_KEYS = {"services": "services", "travaux": "works", "fournitures": "supplies"}


def iter_key(node: Any, key: str) -> Iterator[Any]:
    """Yield every value stored under `key`, at any depth."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from iter_key(v, key)
    elif isinstance(node, list):
        for item in node:
            yield from iter_key(item, key)


def first_text(node: Any, *keys: str) -> str | None:
    for key in keys:
        for value in iter_key(node, key):
            if isinstance(value, dict):
                value = value.get("#text")
            if isinstance(value, str | int | float) and str(value).strip():
                return str(value).strip()
    return None


def _cpvs(node: Any) -> list[str]:
    """CPV codes in document order: objetPrincipal/classPrincipale under codeCPV or CPV."""
    out: list[str] = []
    for container_key in ("codeCPV", "CPV"):
        for container in iter_key(node, container_key):
            for main in iter_key(container, "objetPrincipal"):
                for v in iter_key(main, "classPrincipale"):
                    if (c := normalize_cpv(v)) and c not in out:
                        out.append(c)
            for comp in iter_key(container, "objetComplementaire"):
                for v in iter_key(comp, "classPrincipale"):
                    if (c := normalize_cpv(v)) and c not in out:
                        out.append(c)
    return out


@dataclass
class NationalLot:
    lot_key: str
    title: str | None
    description: str | None
    cpv: str | None


@dataclass
class NationalExtract:
    schema: str
    branch: str | None  # initial / rectificatif / attribution / annulation
    description: str | None = None
    cpv_main: str | None = None
    cpv_additional: list[str] = field(default_factory=list)
    natures: list[str] = field(default_factory=list)
    buyer_siret: str | None = None
    buyer_siret_raw: str | None = None
    buyer_postcode: str | None = None
    buyer_city: str | None = None
    buyer_profile_url: str | None = None
    estimated_value: Decimal | None = None
    currency: str | None = None
    duration_months: int | None = None
    lots: list[NationalLot] = field(default_factory=list)
    nuts: list[str] = field(default_factory=list)
    award_amounts: list[Decimal] = field(default_factory=list)
    initial_notice_ids: list[str] = field(default_factory=list)
    rectif_info: str | None = None


def parse_national(donnees: dict[str, Any]) -> NationalExtract:
    if len(donnees) != 1:
        raise ValueError(f"unexpected donnees root keys: {list(donnees)[:5]}")
    schema, body = next(iter(donnees.items()))
    if not isinstance(body, dict):
        raise ValueError(f"unexpected {schema} body type {type(body).__name__}")

    organisme = body.get("organisme") or {}
    branch = next(
        (b for b in ("initial", "rectificatif", "attribution", "annulation") if b in body), None
    )
    content = body.get(branch) if branch else body

    cpvs = _cpvs(content)
    natures = sorted(
        {
            NATURE_KEYS[k]
            for k in NATURE_KEYS
            for nm in iter_key(content, "natureMarche")
            if isinstance(nm, dict) and k in nm
        }
    )

    description = None
    for key in ("description", "objet", "principales", "intitule", "titreMarche"):
        for value in iter_key(content, key):
            if isinstance(value, str) and value.strip():
                description = clean_text(value)
                break
            if isinstance(value, dict) and isinstance(value.get("objet"), str):
                description = clean_text(value["objet"])
                break
        if description:
            break

    value_node = None
    for key in ("valeurEstimee", "estimationValeurTotal", "valeurTotale"):
        value_node = next(iter_key(content, key), None)
        if value_node is not None:
            break
    estimated, currency = None, None
    if isinstance(value_node, dict):
        estimated = parse_decimal(first_text(value_node, "valeur", "valeurHaute"))
        currency = value_node.get("@devise")

    duration = first_text(content, "dureeMois", "nbMois")

    lots = []
    for lot in iter_key(content, "lot"):
        for item in as_list(lot):
            if not isinstance(item, dict):
                continue
            key = first_text(item, "numLot", "numero", "num") or str(len(lots) + 1)
            lot_cpvs = _cpvs(item)
            lots.append(
                NationalLot(
                    lot_key=key,
                    title=clean_text(first_text(item, "intitule", "intituleLot")),
                    description=clean_text(first_text(item, "description")),
                    cpv=lot_cpvs[0] if lot_cpvs else None,
                )
            )

    award_amounts = []
    for montant in iter_key(content, "montant"):
        amount = parse_decimal(montant.get("valeur") if isinstance(montant, dict) else montant)
        if amount is not None:
            award_amounts.append(amount)

    siret_raw = first_text(organisme, "codeIdentificationNational")
    initial_ids = [
        str(v) for av in iter_key(content, "avisInitial") for v in iter_key(av, "idWeb") if v
    ]

    return NationalExtract(
        schema=schema,
        branch=branch,
        description=description,
        cpv_main=cpvs[0] if cpvs else None,
        cpv_additional=cpvs[1:],
        natures=natures,
        buyer_siret=normalize_siret(siret_raw),
        buyer_siret_raw=siret_raw,
        buyer_postcode=first_text(organisme, "cp"),
        buyer_city=first_text(organisme, "ville"),
        buyer_profile_url=first_text(body, "urlProfilAcheteur", "urlProfilAch"),
        estimated_value=estimated,
        currency=currency or ("EUR" if estimated is not None else None),
        duration_months=int(duration) if duration and duration.isdigit() else None,
        lots=lots,
        nuts=sorted({str(v) for v in iter_key(content, "codeNUTS") if isinstance(v, str)}),
        award_amounts=award_amounts,
        initial_notice_ids=initial_ids,
        rectif_info=clean_text(first_text(content, "infosRectif")),
    )
