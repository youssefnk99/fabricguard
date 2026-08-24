"""Typed domain models.

Every model is immutable (``frozen=True``) and rejects unknown fields
(``extra="forbid"``). Immutability matters here: a scan must be reproducible, and
a rule must never be able to mutate the snapshot another rule is reading.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from fabricguard.domain.enums import (
    ArtifactType,
    DefinitionSource,
    EvidenceKind,
    MatchStatus,
    ReadinessStatus,
    ScanMode,
    Severity,
)

__all__ = [
    "AIExplanation",
    "Artifact",
    "ArtifactDefinition",
    "ArtifactMatchGroup",
    "AuditRun",
    "Environment",
    "Finding",
    "MatchEvidence",
    "PenaltyLine",
    "ReadinessScore",
    "RejectedCandidate",
    "SourceMapping",
    "TenantSnapshot",
    "Workspace",
    "stable_id",
]


class _Base(BaseModel):
    """Shared configuration for every FabricGuard model."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_enum_values=False)


def stable_id(prefix: str, *parts: str | Iterable[str]) -> str:
    """Build a deterministic identifier from its business key.

    The identifier is a pure function of ``parts``: the same key always yields the
    same id, on any machine, in any process, across any Python version. That is
    what lets ``data/demo_expected_findings.json`` pin exact finding ids, and what
    lets two consecutive scans of an unchanged tenant compare byte for byte.

    Iterables are sorted before hashing so member ordering cannot change the result.
    The builtin ``hash()`` is deliberately not used: it is salted per process.
    """
    tokens: list[str] = []
    for part in parts:
        if isinstance(part, str):
            tokens.append(part)
        else:
            tokens.append(",".join(sorted(part)))
    digest = hashlib.sha256("|".join(tokens).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:12]}"


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------


class Environment(_Base):
    """A deployment stage such as DEV, TEST or PROD."""

    id: str
    name: str
    order: int = Field(ge=0, description="Promotion order; lower flows into higher.")
    description: str = ""


class Workspace(_Base):
    """A Power BI / Fabric workspace belonging to exactly one environment."""

    id: str
    environment_id: str
    display_name: str
    normalized_name: str


class SourceMapping(_Base):
    """An explicit, human-curated statement that artifacts are the same thing.

    Used when naming conventions diverged across environments and no logical id is
    available. This is evidence supplied by a human, not inferred by the engine.
    """

    key: str
    artifact_type: ArtifactType
    artifact_ids: tuple[str, ...]
    note: str = ""

    @field_validator("artifact_ids")
    @classmethod
    def _at_least_two(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) < 2:
            msg = "a source mapping must link at least two artifacts"
            raise ValueError(msg)
        return value


# ---------------------------------------------------------------------------
# Artifacts
# ---------------------------------------------------------------------------


class ArtifactDefinition(_Base):
    """A fingerprint of an artifact definition at a point in time.

    FabricGuard never stores or transmits the definition itself, only its hash.
    That keeps business logic, DAX and report layouts out of the tool entirely.
    """

    artifact_id: str
    hash: str
    source: DefinitionSource
    captured_at: datetime


class Artifact(_Base):
    """A report or semantic model observed in one workspace of one environment."""

    id: str
    """Technical identifier assigned by the platform. Unique within a tenant."""

    logical_id: str | None = None
    """Stable cross-environment identifier, when the team maintains one."""

    display_name: str
    normalized_name: str
    artifact_type: ArtifactType
    workspace_id: str
    environment_id: str

    semantic_model_ref: str | None = None
    """For a report: the logical or technical id of the semantic model it binds to."""

    definition: ArtifactDefinition | None = None
    """Fingerprint of the definition currently deployed in the workspace."""

    git_path: str | None = None
    git_commit: str | None = None
    git_definition: ArtifactDefinition | None = None
    """Fingerprint of the definition currently committed in Git, when connected."""

    last_modified_at: datetime | None = None
    last_deployed_at: datetime | None = None

    @property
    def definition_hash(self) -> str | None:
        """Hash of the deployed definition, or ``None`` when it was not captured."""
        return self.definition.hash if self.definition else None

    @property
    def git_definition_hash(self) -> str | None:
        """Hash of the committed definition, or ``None`` when Git is not connected."""
        return self.git_definition.hash if self.git_definition else None

    @property
    def is_git_connected(self) -> bool:
        """Whether this artifact declares a Git path at all."""
        return self.git_path is not None


class TenantSnapshot(_Base):
    """Everything one read-only collection pass returned.

    ``reference_date`` is the clock the rules read. It is carried in the snapshot
    rather than taken from ``datetime.now()`` so that age-based rules (FG-008)
    produce the same verdict today and next month for the same input.
    """

    organization: str
    mode: ScanMode
    reference_date: datetime
    environments: tuple[Environment, ...]
    workspaces: tuple[Workspace, ...]
    artifacts: tuple[Artifact, ...]
    source_mappings: tuple[SourceMapping, ...] = ()

    @property
    def environments_in_order(self) -> tuple[Environment, ...]:
        """Environments sorted by promotion order, then id, for stable output."""
        return tuple(sorted(self.environments, key=lambda e: (e.order, e.id)))

    @property
    def artifacts_by_id(self) -> dict[str, Artifact]:
        """Index of artifacts by technical id."""
        return {artifact.id: artifact for artifact in self.artifacts}

    @property
    def environments_by_id(self) -> dict[str, Environment]:
        """Index of environments by id."""
        return {environment.id: environment for environment in self.environments}

    @property
    def workspaces_by_id(self) -> dict[str, Workspace]:
        """Index of workspaces by id."""
        return {workspace.id: workspace for workspace in self.workspaces}


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


class MatchEvidence(_Base):
    """One reason why two artifacts were linked, or refused a link."""

    kind: EvidenceKind
    detail: str
    """Plain-language statement of the fact observed, safe to show a reviewer."""

    left_artifact_id: str
    right_artifact_id: str
    value: str | None = None
    """The concrete value compared, e.g. the shared logical id."""

    similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    """Only populated for ``SIMILARITY`` evidence."""


class RejectedCandidate(_Base):
    """An artifact that looked like a member but was deliberately not merged."""

    artifact_id: str
    reason: str
    similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    conflicting_value: str | None = None


class ArtifactMatchGroup(_Base):
    """A set of artifacts believed to be the same logical thing across environments."""

    group_id: str
    artifact_type: ArtifactType
    display_name: str
    """Representative name, taken from the member in the earliest environment."""

    member_ids: tuple[str, ...]
    environment_ids: tuple[str, ...]
    """Distinct environments the members live in, in promotion order."""

    members_by_environment: dict[str, tuple[str, ...]]
    """Environment id -> artifact ids. More than one id means ambiguity."""

    confidence: int = Field(ge=0, le=100)
    evidence: tuple[MatchEvidence, ...]
    rejected_candidates: tuple[RejectedCandidate, ...] = ()
    requires_human_confirmation: bool = False
    status: MatchStatus
    identity_conflict_group_ids: tuple[str, ...] = ()
    """Groups this one was refused a merge with, because identities clashed."""

    @property
    def is_ambiguous(self) -> bool:
        """Whether any environment holds more than one candidate member."""
        return any(len(ids) > 1 for ids in self.members_by_environment.values())

    def missing_environments(self, expected: Sequence[str]) -> tuple[str, ...]:
        """Expected environments where no member of this group was found."""
        present = set(self.environment_ids)
        return tuple(env_id for env_id in expected if env_id not in present)


# ---------------------------------------------------------------------------
# Findings and scoring
# ---------------------------------------------------------------------------


class Finding(_Base):
    """One deterministic observation produced by one rule."""

    id: str
    rule_id: str
    rule_version: str
    severity: Severity
    title: str

    artifact_ids: tuple[str, ...]
    environment_ids: tuple[str, ...]
    group_id: str | None = None

    evidence: dict[str, str]
    """Machine-checkable facts, keys sorted on serialisation."""

    reason: str
    """Plain-language explanation of what is wrong and why it matters."""

    recommended_action: str
    """What a human should do next. Never an automated write operation."""

    match_confidence: int | None = Field(default=None, ge=0, le=100)
    base_penalty: int = Field(ge=0)
    penalty: int = Field(ge=0)
    """``base_penalty`` weighted by ``match_confidence``, before per-rule capping."""

    suppresses: tuple[str, ...] = ()
    """Rule ids deliberately not raised for the same root cause."""

    @property
    def sort_key(self) -> tuple[int, str, str]:
        """Deterministic ordering: severity, then rule, then id."""
        return (self.severity.rank, self.rule_id, self.id)


class PenaltyLine(_Base):
    """How one rule contributed to the score."""

    rule_id: str
    severity: Severity
    finding_count: int = Field(ge=0)
    raw_penalty: int = Field(ge=0)
    """Sum of the individual finding penalties before the per-rule cap."""

    cap: int = Field(ge=0)
    applied_penalty: int = Field(ge=0)
    """What actually left the score: ``min(raw_penalty, cap)``."""

    capped: bool = False
    note: str = ""


class ReadinessScore(_Base):
    """The release verdict and the full arithmetic behind it."""

    base_score: int = 100
    penalty_lines: tuple[PenaltyLine, ...]
    total_penalty: int = Field(ge=0)
    score: int = Field(ge=0, le=100)
    status: ReadinessStatus
    blocking_finding_ids: tuple[str, ...] = ()
    counts_by_severity: dict[str, int]
    explanation: str

    @property
    def has_blockers(self) -> bool:
        """Whether at least one critical finding forces a No-Go."""
        return bool(self.blocking_finding_ids)


class AIExplanation(_Base):
    """A narrative summary of findings the engine already produced.

    The AI layer never creates a finding and never changes the score. It receives
    structured findings and returns prose. In this milestone the only provider is
    a deterministic offline template engine.
    """

    provider: str
    prompt_version: str
    generated_at: datetime
    subject: str
    """What was summarised: an audit run id, or a finding id."""

    summary: str
    details: tuple[str, ...] = ()
    deterministic: bool = True
    used_external_service: bool = False


class AuditRun(_Base):
    """One complete scan: input snapshot, matches, findings, verdict."""

    id: str
    started_at: datetime
    completed_at: datetime
    mode: ScanMode
    organization: str
    product_version: str
    rule_catalog_version: str
    environment_order: tuple[str, ...]
    reference_date: datetime

    artifacts: tuple[Artifact, ...]
    match_groups: tuple[ArtifactMatchGroup, ...]
    findings: tuple[Finding, ...]
    score: ReadinessScore
    explanation: AIExplanation | None = None

    @property
    def artifact_count(self) -> int:
        """Number of artifacts observed in this run."""
        return len(self.artifacts)

    @property
    def findings_by_severity(self) -> dict[Severity, tuple[Finding, ...]]:
        """Findings grouped by severity, each list in deterministic order."""
        grouped: dict[Severity, list[Finding]] = {severity: [] for severity in Severity}
        for finding in self.findings:
            grouped[finding.severity].append(finding)
        return {
            severity: tuple(sorted(items, key=lambda f: f.sort_key))
            for severity, items in grouped.items()
        }
