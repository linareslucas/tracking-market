"""SQLAlchemy ORM models. See docs/SCHEMA.md for the full target schema."""

from veille.models.base import Base
from veille.models.ingestion import ConnectorRun, ConnectorState, Job, Notice, RawDocument
from veille.models.reference import CpvCode, Department, NutsCode, Region

__all__ = [
    "Base",
    "ConnectorRun",
    "ConnectorState",
    "CpvCode",
    "Department",
    "Job",
    "Notice",
    "NutsCode",
    "RawDocument",
    "Region",
]
