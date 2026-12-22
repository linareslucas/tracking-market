"""SQLAlchemy ORM models. See docs/SCHEMA.md for the full target schema."""

from veille.models.app import (
    PROCEDURE_STATUSES,
    Comment,
    DigestSent,
    Favorite,
    LlmUsage,
    MatchFeedback,
    ProcedureRead,
    ProcedureState,
    SavedSearch,
    SearchMatch,
    Synonym,
    User,
    UserSession,
)
from veille.models.awards import Award, DecpContract
from veille.models.base import Base
from veille.models.ingestion import ConnectorRun, ConnectorState, Job, Notice, RawDocument
from veille.models.procedures import (
    DedupCandidate,
    Lot,
    NoticeProcedureLink,
    Organization,
    Procedure,
    ProcedureIdentifier,
    ProcedureRelation,
    ProcedureSource,
)
from veille.models.reference import CpvCode, Department, NutsCode, Region

__all__ = [
    "PROCEDURE_STATUSES",
    "Comment",
    "DigestSent",
    "Favorite",
    "ProcedureRead",
    "ProcedureState",
    "Award",
    "Base",
    "ConnectorRun",
    "ConnectorState",
    "CpvCode",
    "DecpContract",
    "DedupCandidate",
    "LlmUsage",
    "Lot",
    "MatchFeedback",
    "NoticeProcedureLink",
    "Organization",
    "Procedure",
    "ProcedureIdentifier",
    "ProcedureRelation",
    "ProcedureSource",
    "Department",
    "Job",
    "Notice",
    "NutsCode",
    "RawDocument",
    "SavedSearch",
    "SearchMatch",
    "Synonym",
    "Region",
    "User",
    "UserSession",
]
