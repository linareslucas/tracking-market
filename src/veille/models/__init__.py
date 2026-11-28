"""SQLAlchemy ORM models. See docs/SCHEMA.md for the full target schema."""

from veille.models.base import Base
from veille.models.ingestion import ConnectorRun, ConnectorState, Job, Notice, RawDocument
from veille.models.procedures import (
    DedupCandidate,
    Lot,
    NoticeProcedureLink,
    Organization,
    Procedure,
    ProcedureIdentifier,
    ProcedureSource,
)
from veille.models.reference import CpvCode, Department, NutsCode, Region

__all__ = [
    "Base",
    "ConnectorRun",
    "ConnectorState",
    "CpvCode",
    "DedupCandidate",
    "Lot",
    "NoticeProcedureLink",
    "Organization",
    "Procedure",
    "ProcedureIdentifier",
    "ProcedureSource",
    "Department",
    "Job",
    "Notice",
    "NutsCode",
    "RawDocument",
    "Region",
]
