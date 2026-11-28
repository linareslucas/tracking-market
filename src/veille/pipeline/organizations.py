"""Organization resolution (buyers and suppliers) by SIRET, else by normalized name."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from veille.models import Organization
from veille.parsers.common import (
    department_from_postcode,
    normalize_org_name,
    normalize_siret,
    siren_of,
)


def resolve_organization(
    session: Session,
    name: str | None,
    siret: str | None = None,
    *,
    kind: str = "buyer",
    postcode: str | None = None,
    city: str | None = None,
) -> int | None:
    siret = normalize_siret(siret)
    normalized = normalize_org_name(name)
    if not siret and not normalized:
        return None
    org = None
    if siret:
        org = session.scalar(select(Organization).where(Organization.siret == siret))
    else:
        department = department_from_postcode(postcode)
        query = select(Organization).where(
            Organization.siret.is_(None), Organization.normalized_name == normalized
        )
        if department:
            query = query.where(
                (Organization.department == department) | Organization.department.is_(None)
            )
        org = session.scalars(query.order_by(Organization.id)).first()
    if org is None:
        org = Organization(
            siret=siret,
            siren=siren_of(siret),
            name=name or siret or "",
            normalized_name=normalized,
            kind=kind,
            postcode=postcode,
            city=city,
            department=department_from_postcode(postcode),
        )
        session.add(org)
        session.flush()
        return org.id
    if org.kind != kind and org.kind != "both":
        org.kind = "both"
    if name and not org.name:
        org.name = name
    if postcode and not org.postcode:
        org.postcode, org.city = postcode, city
        org.department = org.department or department_from_postcode(postcode)
    return org.id
