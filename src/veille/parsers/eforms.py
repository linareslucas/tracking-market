"""eForms (UBL 2.3 + EU extensions) parser, shared by TED (XML) and BOAMP JOUE notices (JSON).

BOAMP ships eForms as an XML→JSON conversion in xmltodict convention (`@attr`, `#text`, a dict
for one child and a list for several). TED XML is converted to the same convention with
canonical namespace prefixes, so a single parser handles both.

Written from real samples in tests/fixtures/ted/ and tests/fixtures/boamp/.
"""

from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from typing import Any

import xmltodict

from veille.parsers.common import (
    as_list,
    clean_text,
    department_from_postcode,
    normalize_cpv,
    normalize_siret,
    parse_decimal,
    parse_eforms_datetime,
)

NAMESPACES = {
    "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2": "cac",
    "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2": "cbc",
    "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2": "ext",
    "http://data.europa.eu/p27/eforms-ubl-extension-aggregate-components/1": "efac",
    "http://data.europa.eu/p27/eforms-ubl-extension-basic-components/1": "efbc",
    "http://data.europa.eu/p27/eforms-ubl-extensions/1": "efext",
}
ROOT_ELEMENTS = ("ContractNotice", "ContractAwardNotice", "PriorInformationNotice")
_UBL_DOC_NS = "urn:oasis:names:specification:ubl:schema:xsd:"


class EformsError(ValueError):
    pass


# eForms notices that are not about public procurement (e.g. BRIN: European company/EEIG
# registrations, published in OJ S too). They are recognised and skipped, not errors.
NON_PROCUREMENT_ROOTS = ("BusinessRegistrationInformationNotice",)


def is_non_procurement(tree: dict[str, Any]) -> bool:
    return any(key.rsplit(":", 1)[-1] in NON_PROCUREMENT_ROOTS for key in tree)


# --- tree helpers --------------------------------------------------------------------------


def xml_to_tree(content: bytes) -> dict[str, Any]:
    """Parse eForms XML into the xmltodict convention with canonical prefixes."""

    namespaces: dict[str, str | None] = dict(NAMESPACES)
    for root in ROOT_ELEMENTS:
        namespaces[f"{_UBL_DOC_NS}{root}-2"] = None
    return xmltodict.parse(
        content,
        process_namespaces=True,
        namespaces=namespaces,
        namespace_separator=":",
        disable_entities=True,
    )


def root_of(tree: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    for key, value in tree.items():
        name = key.rsplit(":", 1)[-1]
        if name in ROOT_ELEMENTS and isinstance(value, dict):
            return name, value
    raise EformsError(f"no eForms root element among {list(tree)[:5]}")


def _children(node: Any, key: str) -> list[Any]:
    if isinstance(node, list):
        out: list[Any] = []
        for item in node:
            out.extend(_children(item, key))
        return out
    if isinstance(node, dict):
        return as_list(node.get(key))
    return []


def find_all(node: Any, *path: str) -> list[Any]:
    current = [node]
    for key in path:
        current = [child for item in current for child in _children(item, key)]
    return current


def find(node: Any, *path: str) -> Any:
    found = find_all(node, *path)
    return found[0] if found else None


def text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("#text")
        if value is None:
            return None
    s = str(value).strip()
    return s or None


def attr(value: Any, name: str) -> str | None:
    return value.get(f"@{name}") if isinstance(value, dict) else None


def localized(values: list[Any], prefer: str = "FRA") -> str | None:
    """Pick the French variant of a multilingual element, else the first one."""
    best = None
    for v in values:
        t = text(v)
        if t is None:
            continue
        if attr(v, "languageID") == prefer:
            return t
        best = best or t
    return best


def extension(node: Any) -> Any:
    return find(
        node,
        "ext:UBLExtensions",
        "ext:UBLExtension",
        "ext:ExtensionContent",
        "efext:EformsExtension",
    )


# --- model ---------------------------------------------------------------------------------


@dataclass
class EformsOrg:
    org_id: str
    name: str | None = None
    siret: str | None = None
    company_id_raw: str | None = None
    city: str | None = None
    postcode: str | None = None
    nuts: str | None = None
    country: str | None = None


@dataclass
class EformsLot:
    lot_id: str
    title: str | None = None
    description: str | None = None
    nature: str | None = None
    additional_natures: list[str] = field(default_factory=list)
    cpv_main: str | None = None
    cpv_additional: list[str] = field(default_factory=list)
    nuts: list[str] = field(default_factory=list)
    postcodes: list[str] = field(default_factory=list)
    estimated_value: Decimal | None = None
    currency: str | None = None
    deadline_at: datetime | None = None
    duration: str | None = None


@dataclass
class EformsAward:
    lot_id: str | None
    result_code: str | None
    winner_org_ids: list[str] = field(default_factory=list)
    winner_names: list[str] = field(default_factory=list)
    winner_sirets: list[str] = field(default_factory=list)
    amount: Decimal | None = None
    currency: str | None = None
    award_date: datetime | None = None
    tenders_received: int | None = None


@dataclass
class EformsNotice:
    root: str
    notice_uuid: str | None
    version: int
    notice_type_code: str | None
    notice_subtype: str | None
    form_type: str | None
    language: str | None
    issue_at: datetime | None
    publication_id: str | None
    published_at: datetime | None
    contract_folder_id: str | None
    procedure_code: str | None
    internal_reference: str | None
    title: str | None
    description: str | None
    nature: str | None
    additional_natures: list[str]
    cpv_main: str | None
    cpv_additional: list[str]
    nuts: list[str]
    postcodes: list[str]
    estimated_value: Decimal | None
    currency: str | None
    buyers: list[EformsOrg]
    buyer_profile_url: str | None
    lots: list[EformsLot]
    awards: list[EformsAward]
    changes: list[str]
    changed_notice_id: str | None
    orgs: dict[str, EformsOrg]

    @property
    def deadline_at(self) -> datetime | None:
        deadlines = [lot.deadline_at for lot in self.lots if lot.deadline_at]
        return min(deadlines) if deadlines else None

    @property
    def natures(self) -> list[str]:
        values = [self.nature] + [lot.nature for lot in self.lots]
        return sorted({v for v in values if v})

    @property
    def all_additional_natures(self) -> list[str]:
        values = set(self.additional_natures)
        for lot in self.lots:
            values.update(lot.additional_natures)
        return sorted(values - set(self.natures))


# --- parsing -------------------------------------------------------------------------------


def _amount(node: Any) -> tuple[Decimal | None, str | None]:
    return parse_decimal(text(node)), attr(node, "currencyID")


def _project(project: Any) -> dict[str, Any]:
    cpv_main = normalize_cpv(
        text(find(project, "cac:MainCommodityClassification", "cbc:ItemClassificationCode"))
    )
    cpv_add = [
        c
        for c in (
            normalize_cpv(text(v))
            for v in find_all(
                project, "cac:AdditionalCommodityClassification", "cbc:ItemClassificationCode"
            )
        )
        if c and c != cpv_main
    ]
    addresses = find_all(project, "cac:RealizedLocation", "cac:Address")
    nuts = sorted({t for a in addresses if (t := text(find(a, "cbc:CountrySubentityCode")))})
    postcodes = sorted({t for a in addresses if (t := text(find(a, "cbc:PostalZone")))})
    value, currency = _amount(
        find(project, "cac:RequestedTenderTotal", "cbc:EstimatedOverallContractAmount")
    )
    additional = sorted(
        {
            t
            for code in find_all(
                project, "cac:ProcurementAdditionalType", "cbc:ProcurementTypeCode"
            )
            if attr(code, "listName") == "contract-nature" and (t := text(code))
        }
    )
    return {
        "additional_natures": additional,
        "title": clean_text(localized(find_all(project, "cbc:Name"))),
        "description": clean_text(localized(find_all(project, "cbc:Description"))),
        "nature": text(find(project, "cbc:ProcurementTypeCode")),
        "cpv_main": cpv_main,
        "cpv_additional": list(dict.fromkeys(cpv_add)),
        "nuts": nuts,
        "postcodes": postcodes,
        "estimated_value": value,
        "currency": currency,
    }


def _organizations(ext: Any) -> dict[str, EformsOrg]:
    orgs: dict[str, EformsOrg] = {}
    for company in find_all(ext, "efac:Organizations", "efac:Organization", "efac:Company"):
        org_id = text(find(company, "cac:PartyIdentification", "cbc:ID"))
        if not org_id:
            continue
        company_ids = [text(c) for c in find_all(company, "cac:PartyLegalEntity", "cbc:CompanyID")]
        siret = next((s for c in company_ids if (s := normalize_siret(c))), None)
        address = find(company, "cac:PostalAddress")
        orgs[org_id] = EformsOrg(
            org_id=org_id,
            name=clean_text(localized(find_all(company, "cac:PartyName", "cbc:Name"))),
            siret=siret,
            company_id_raw=next((c for c in company_ids if c), None),
            city=text(find(address, "cbc:CityName")),
            postcode=text(find(address, "cbc:PostalZone")),
            nuts=text(find(address, "cbc:CountrySubentityCode")),
            country=text(find(address, "cac:Country", "cbc:IdentificationCode")),
        )
    return orgs


def _lots(root: Any) -> list[EformsLot]:
    lots = []
    for lot in find_all(root, "cac:ProcurementProjectLot"):
        lot_id = text(find(lot, "cbc:ID"))
        if not lot_id:
            continue
        p = _project(find(lot, "cac:ProcurementProject"))
        period = find(lot, "cac:TenderingProcess", "cac:TenderSubmissionDeadlinePeriod")
        deadline = parse_eforms_datetime(
            text(find(period, "cbc:EndDate")),
            text(find(period, "cbc:EndTime")),
            default_time=time(23, 59),
        )
        duration_node = find(
            lot, "cac:ProcurementProject", "cac:PlannedPeriod", "cbc:DurationMeasure"
        )
        duration = None
        if text(duration_node):
            duration = f"{text(duration_node)} {attr(duration_node, 'unitCode') or ''}".strip()
        lots.append(EformsLot(lot_id=lot_id, deadline_at=deadline, duration=duration, **p))
    return lots


def _awards(ext: Any, orgs: dict[str, EformsOrg]) -> list[EformsAward]:
    result = find(ext, "efac:NoticeResult")
    if result is None:
        return []
    parties: dict[str, list[str]] = {}
    for tp in find_all(result, "efac:TenderingParty"):
        tp_id = text(find(tp, "cbc:ID"))
        if tp_id:
            parties[tp_id] = [
                t for t in (text(x) for x in find_all(tp, "efac:Tenderer", "cbc:ID")) if t
            ]
    tenders: dict[str, dict[str, Any]] = {}
    for lt in find_all(result, "efac:LotTender"):
        lt_id = text(find(lt, "cbc:ID"))
        if not lt_id:
            continue
        amount, currency = _amount(find(lt, "cac:LegalMonetaryTotal", "cbc:PayableAmount"))
        tenders[lt_id] = {
            "amount": amount,
            "currency": currency,
            "party": text(find(lt, "efac:TenderingParty", "cbc:ID")),
        }
    contract_dates: dict[str, datetime | None] = {}
    for sc in find_all(result, "efac:SettledContract"):
        issued = parse_eforms_datetime(text(find(sc, "cbc:IssueDate")))
        for ref in find_all(sc, "efac:LotTender", "cbc:ID"):
            if text(ref):
                contract_dates[text(ref)] = issued

    awards = []
    for lr in find_all(result, "efac:LotResult"):
        lot_id = text(find(lr, "efac:TenderLot", "cbc:ID"))
        code = text(find(lr, "cbc:TenderResultCode"))
        received = None
        for stat in find_all(lr, "efac:ReceivedSubmissionsStatistics"):
            if text(find(stat, "efbc:StatisticsCode")) == "tenders":
                n = text(find(stat, "efbc:StatisticsNumeric"))
                received = int(n) if n and n.isdigit() else None
        tender_ids = [t for t in (text(x) for x in find_all(lr, "efac:LotTender", "cbc:ID")) if t]
        award = EformsAward(lot_id=lot_id, result_code=code, tenders_received=received)
        amounts = []
        for tid in tender_ids:
            tender = tenders.get(tid, {})
            for org_id in parties.get(tender.get("party") or "", []):
                org = orgs.get(org_id)
                award.winner_org_ids.append(org_id)
                if org and org.name:
                    award.winner_names.append(org.name)
                if org and org.siret:
                    award.winner_sirets.append(org.siret)
            if tender.get("amount") is not None:
                amounts.append(tender["amount"])
                award.currency = award.currency or tender.get("currency")
            award.award_date = award.award_date or contract_dates.get(tid)
        if amounts:
            award.amount = sum(amounts, Decimal("0"))
        awards.append(award)
    return awards


def parse_tree(tree: dict[str, Any]) -> EformsNotice:
    root_name, root = root_of(tree)
    ext = extension(root)
    orgs = _organizations(ext)
    project = _project(find(root, "cac:ProcurementProject"))
    lots = _lots(root)

    buyers = []
    for party in find_all(root, "cac:ContractingParty"):
        org_id = text(find(party, "cac:Party", "cac:PartyIdentification", "cbc:ID"))
        if org_id:
            buyers.append(orgs.get(org_id) or EformsOrg(org_id=org_id))

    # Procedure-level fields fall back to lot-level ones (many notices only fill lots).
    if not project["cpv_main"] and lots:
        project["cpv_main"] = lots[0].cpv_main
    lot_cpvs = [c for lot in lots for c in [lot.cpv_main, *lot.cpv_additional] if c]
    project["cpv_additional"] = list(
        dict.fromkeys(c for c in project["cpv_additional"] + lot_cpvs if c != project["cpv_main"])
    )
    if project["estimated_value"] is None:
        values = [lot.estimated_value for lot in lots]
        if values and all(v is not None for v in values):
            project["estimated_value"] = sum(values, Decimal("0"))
            project["currency"] = lots[0].currency
    project["nuts"] = sorted(set(project["nuts"]) | {n for lot in lots for n in lot.nuts})
    project["postcodes"] = sorted(
        set(project["postcodes"]) | {p for lot in lots for p in lot.postcodes}
    )

    publication = find(ext, "efac:Publication")
    version_text = text(find(root, "cbc:VersionID")) or "1"
    changes_node = find(ext, "efac:Changes")
    changes = [
        t
        for t in (
            clean_text(localized(find_all(c, "efbc:ChangeDescription")))
            for c in find_all(changes_node, "efac:Change")
        )
        if t
    ]
    reason = clean_text(
        localized(find_all(changes_node, "efac:ChangeReason", "efbc:ReasonDescription"))
    )
    if reason:
        changes.insert(0, reason)

    notice_type_node = find(root, "cbc:NoticeTypeCode")
    return EformsNotice(
        root=root_name,
        notice_uuid=text(find(root, "cbc:ID")),
        version=int(version_text) if version_text.isdigit() else 1,
        notice_type_code=text(notice_type_node),
        notice_subtype=text(find(ext, "efac:NoticeSubType", "cbc:SubTypeCode")),
        form_type=attr(notice_type_node, "listName"),
        language=text(find(root, "cbc:NoticeLanguageCode")),
        issue_at=parse_eforms_datetime(
            text(find(root, "cbc:IssueDate")), text(find(root, "cbc:IssueTime"))
        ),
        publication_id=text(find(publication, "efbc:NoticePublicationID")),
        published_at=parse_eforms_datetime(text(find(publication, "efbc:PublicationDate"))),
        contract_folder_id=text(find(root, "cbc:ContractFolderID")),
        procedure_code=text(find(root, "cac:TenderingProcess", "cbc:ProcedureCode")),
        internal_reference=text(find(root, "cac:ProcurementProject", "cbc:ID")),
        buyers=buyers,
        buyer_profile_url=text(find(root, "cac:ContractingParty", "cbc:BuyerProfileURI")),
        lots=lots,
        awards=_awards(ext, orgs),
        changes=changes,
        changed_notice_id=text(find(changes_node, "efbc:ChangedNoticeIdentifier")),
        orgs=orgs,
        **project,
    )


# --- mapping to the pivot vocabulary -------------------------------------------------------

LANGUAGES = {"FRA": "fr", "ENG": "en", "DEU": "de", "SPA": "es", "ITA": "it", "NLD": "nl"}

PROCEDURE_TYPES = {
    "open": "open",
    "restricted": "restricted",
    "neg-w-call": "negotiated",
    "neg-wo-call": "negotiated_without_call",
    "comp-dial": "competitive_dialogue",
    "innovation": "innovation_partnership",
    "comp-tend": "competitive_tendering",
    "oth-single": "other_single_stage",
    "oth-mult": "other_multi_stage",
}


def pivot_notice_type(n: EformsNotice) -> str:
    code = (n.notice_type_code or "").lower()
    if n.changes or n.changed_notice_id:
        return "corrigendum"
    if code == "can-modif":
        return "modification"
    if code.startswith("can-") or code == "veat":
        return "award"
    if code.startswith("cn-") or code.startswith("pin-cfc") or code in ("subco", "qu-sy"):
        return "contract_notice"
    if code.startswith("pin-") or code == "pmc":
        return "pin"
    return "other"


def award_outcome(n: EformsNotice) -> str | None:
    """'awarded' if any lot has a winner, 'unsuccessful' if all lots closed without winner."""
    codes = [a.result_code for a in n.awards if a.result_code]
    if not codes:
        return None
    if "selec-w" in codes:
        return "awarded"
    if all(c == "clos-nw" for c in codes):
        return "unsuccessful"
    return "pending"


def departments_of(n: EformsNotice) -> list[str]:
    deps = {department_from_postcode(p) for p in n.postcodes}
    return sorted(d for d in deps if d)
