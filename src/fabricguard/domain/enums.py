"""Enumerations used across the FabricGuard domain.

Every enum inherits from ``str`` so that values serialise as readable text in
JSON, CSV and SQLite without a custom encoder, which keeps exports diffable.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "ArtifactType",
    "DefinitionSource",
    "EvidenceKind",
    "MatchStatus",
    "ReadinessStatus",
    "ScanMode",
    "Severity",
]


class ScanMode(StrEnum):
    """Where a scan reads its metadata from."""

    DEMO = "demo"
    """Local synthetic fixture. The only mode implemented in this milestone."""

    FABRIC = "fabric"
    """Reserved: read-only Fabric REST connector, a later milestone."""

    AZURE_DEVOPS = "azure_devops"
    """Reserved: read-only Azure DevOps REST connector, a later milestone."""


class ArtifactType(StrEnum):
    """Artifact kinds understood by the MVP.

    The MVP is deliberately limited to reports and semantic models. Dataflows,
    pipelines, lakehouses and notebooks are out of scope (see docs/architecture.md).
    """

    REPORT = "report"
    SEMANTIC_MODEL = "semantic_model"


class DefinitionSource(StrEnum):
    """Where a definition fingerprint was captured from."""

    WORKSPACE = "workspace"
    """The definition currently deployed in a Power BI / Fabric workspace."""

    GIT = "git"
    """The definition currently committed in the connected Git repository."""


class Severity(StrEnum):
    """Finding severity, ordered from most to least serious."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    @property
    def rank(self) -> int:
        """Sort key: 0 is the most serious. Used for deterministic ordering."""
        return _SEVERITY_RANK[self]

    @property
    def is_blocking(self) -> bool:
        """Whether a single finding of this severity blocks a release on its own."""
        return self is Severity.CRITICAL


_SEVERITY_RANK: dict[Severity, int] = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
}


class EvidenceKind(StrEnum):
    """How a match between two artifacts was established or rejected.

    The order of the members mirrors the matching priority defined in
    docs/architecture.md. ``SIMILARITY`` is intentionally last and is never
    sufficient on its own to declare two artifacts identical.
    """

    LOGICAL_ID = "logical_id"
    """Both artifacts declare the same logical identifier and a compatible type."""

    SOURCE_MAPPING = "source_mapping"
    """An explicit, human-curated mapping supplied by the source of truth."""

    NORMALIZED_NAME = "normalized_name"
    """Both artifacts normalise to the same display name and a compatible type."""

    SIMILARITY = "similarity"
    """Names are close enough to propose a candidate. Requires human confirmation."""

    IDENTITY_CONFLICT = "identity_conflict"
    """A link was refused: the artifacts carry incompatible technical identities."""

    SINGLETON = "singleton"
    """No counterpart was found in any other environment."""

    @property
    def base_confidence(self) -> int:
        """Confidence contributed by this evidence kind, before penalties."""
        return _EVIDENCE_CONFIDENCE[self]

    @property
    def can_establish_identity(self) -> bool:
        """Whether this evidence may, on its own, place artifacts in one group."""
        return self in _IDENTITY_ESTABLISHING


_EVIDENCE_CONFIDENCE: dict[EvidenceKind, int] = {
    EvidenceKind.LOGICAL_ID: 100,
    EvidenceKind.SOURCE_MAPPING: 95,
    EvidenceKind.NORMALIZED_NAME: 85,
    EvidenceKind.SIMILARITY: 0,
    EvidenceKind.IDENTITY_CONFLICT: 0,
    EvidenceKind.SINGLETON: 100,
}

_IDENTITY_ESTABLISHING: frozenset[EvidenceKind] = frozenset(
    {
        EvidenceKind.LOGICAL_ID,
        EvidenceKind.SOURCE_MAPPING,
        EvidenceKind.NORMALIZED_NAME,
        EvidenceKind.SINGLETON,
    }
)


class MatchStatus(StrEnum):
    """Coverage verdict for one match group."""

    COMPLETE = "complete"
    """Present in every expected environment, exactly once per environment."""

    PARTIAL = "partial"
    """Present in more than one expected environment, but not in all of them."""

    ORPHAN = "orphan"
    """Present in exactly one environment."""

    AMBIGUOUS = "ambiguous"
    """More than one candidate in the same environment, or unconfirmed candidates."""


class ReadinessStatus(StrEnum):
    """Release verdict derived from the score and the blocking findings."""

    READY = "ready"
    REVIEW_REQUIRED = "review_required"
    NOT_READY = "not_ready"

    @property
    def label(self) -> str:
        """Human-facing label used in the UI and in exports."""
        return _READINESS_LABEL[self]


_READINESS_LABEL: dict[ReadinessStatus, str] = {
    ReadinessStatus.READY: "Ready",
    ReadinessStatus.REVIEW_REQUIRED: "Review required",
    ReadinessStatus.NOT_READY: "Not ready",
}
