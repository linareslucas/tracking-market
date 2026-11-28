"""Mapping from a parsed eForms notice to the pivot NormalizedNotice (shared by BOAMP and TED)."""

from typing import Any

from veille.connectors.base import NormalizedLot, NormalizedNotice
from veille.parsers.eforms import (
    PROCEDURE_TYPES,
    EformsAward,
    EformsNotice,
    award_outcome,
    departments_of,
)


def apply_eforms(notice: NormalizedNotice, ef: EformsNotice) -> None:
    notice.procedure_identifier = notice.procedure_identifier or ef.contract_folder_id
    notice.description = ef.description
    notice.cpv_main = ef.cpv_main
    notice.cpv_additional = ef.cpv_additional
    notice.nuts_codes = ef.nuts
    notice.postcodes = ef.postcodes
    notice.estimated_value = ef.estimated_value
    notice.currency = ef.currency
    notice.contract_nature = sorted(set(notice.contract_nature) | set(ef.natures))
    notice.contract_nature_additional = ef.all_additional_natures
    if ef.deadline_at and not notice.deadline_at:
        notice.deadline_at = ef.deadline_at
    if ef.buyers:
        notice.buyer_siret_raw = ef.buyers[0].siret or ef.buyers[0].company_id_raw
        notice.payload["buyer"] = {
            "siret": ef.buyers[0].siret,
            "postcode": ef.buyers[0].postcode,
            "city": ef.buyers[0].city,
            "nuts": ef.buyers[0].nuts,
        }
    if not notice.procedure_type and ef.procedure_code:
        notice.procedure_type = PROCEDURE_TYPES.get(ef.procedure_code, ef.procedure_code)
    deps = set(notice.departments) | set(departments_of(ef))
    notice.departments = sorted(deps)
    notice.lots = [
        NormalizedLot(
            lot_key=lot.lot_id,
            title=lot.title,
            description=lot.description,
            cpv_main=lot.cpv_main,
            cpv_additional=lot.cpv_additional,
            estimated_value=lot.estimated_value,
            nature=lot.nature,
        )
        for lot in ef.lots
    ]
    notice.payload.update(
        {
            "eforms_notice_type": ef.notice_type_code,
            "eforms_subtype": ef.notice_subtype,
            "eforms_version": ef.version,
            "buyer_profile_url": ef.buyer_profile_url,
            "internal_reference": ef.internal_reference,
            "award_outcome": award_outcome(ef),
            "awards": [award_to_dict(a) for a in ef.awards],
            "changes": ef.changes,
            "notice_uuid": ef.notice_uuid,
            "changed_notice_uuid": ef.changed_notice_id,
        }
    )


def award_to_dict(a: EformsAward) -> dict[str, Any]:
    return {
        "lot_id": a.lot_id,
        "result_code": a.result_code,
        "winner_names": a.winner_names,
        "winner_sirets": a.winner_sirets,
        "amount": str(a.amount) if a.amount is not None else None,
        "currency": a.currency,
        "award_date": a.award_date.isoformat() if a.award_date else None,
        "tenders_received": a.tenders_received,
    }
