"""Local persistence for scan history.

The repository is the only place that translates between the immutable Pydantic
domain model and the SQLAlchemy rows in :mod:`fabricguard.storage.models`. Every
write is one transaction per run: either a full audit run lands, or none of it
does, so a crash mid-save can never leave a run half-written in history.

Nothing here ever stores a secret; see ``storage/models.py`` for why the schema
has no column that could hold one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, delete, event, select
from sqlalchemy.orm import Session

from fabricguard.domain.enums import (
    ArtifactType,
    DefinitionSource,
    MatchStatus,
    ReadinessStatus,
    ScanMode,
    Severity,
)
from fabricguard.domain.models import (
    AIExplanation,
    Artifact,
    ArtifactDefinition,
    ArtifactMatchGroup,
    AuditRun,
    Finding,
    MatchEvidence,
    PenaltyLine,
    ReadinessScore,
    RejectedCandidate,
)
from fabricguard.storage.models import (
    ArtifactSnapshotRow,
    AuditRunRow,
    Base,
    ExplanationRow,
    FindingRow,
    MatchGroupRow,
    ScoreLineRow,
)

__all__ = ["RunSummary", "ScanRepository"]


@dataclass(frozen=True, slots=True)
class RunSummary:
    """Lightweight row for a history list, without loading every child table."""

    id: str
    organization: str
    mode: str
    started_at: datetime
    completed_at: datetime
    score: int
    status: ReadinessStatus
    artifact_count: int
    finding_count: int


def _enable_sqlite_foreign_keys(engine: Engine) -> None:
    """Turn on foreign-key enforcement for every connection this engine opens.

    SQLite ships with foreign keys **disabled**, and silently ignores
    ``ON DELETE CASCADE`` until the pragma is set - per connection, not per
    database. Without this, deleting an audit run leaves its artifacts, findings
    and score lines behind as orphans, and the next save of the same run id
    collides with them.
    """
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _set_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class ScanRepository:
    """Reads and writes :class:`AuditRun` instances against a local SQLite file."""

    def __init__(self, db_path: Path, *, engine: Engine | None = None) -> None:
        self._db_path = db_path
        if engine is not None:
            self._engine = engine
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._engine = create_engine(f"sqlite:///{db_path}", future=True)
        _enable_sqlite_foreign_keys(self._engine)
        Base.metadata.create_all(self._engine)

    @property
    def db_path(self) -> Path:
        """Where this repository's SQLite file lives on disk."""
        return self._db_path

    # -- writes --------------------------------------------------------------

    def save(self, run: AuditRun) -> None:
        """Persist one completed audit run, replacing any prior row with the same id.

        Re-saving the same run id is idempotent: scanning an unchanged tenant twice
        yields the same deterministic run id (see ``ScanService._run_id``), and the
        second save simply overwrites the first with identical content.

        The existing row is removed through the ORM rather than with a bulk
        ``DELETE``, so the ``delete-orphan`` cascades on the relationships run and
        every child row goes with it. The explicit ``flush`` then forces those
        DELETEs to reach the database before the new INSERTs, which is what keeps
        the per-run unique constraints from firing against rows on their way out.
        """
        with Session(self._engine) as session, session.begin():
            existing = session.get(AuditRunRow, run.id)
            if existing is not None:
                session.delete(existing)
                session.flush()
            session.add(_to_row(run))

    # -- reads -----------------------------------------------------------------

    def get_run(self, run_id: str) -> AuditRun | None:
        """Load one complete audit run, or ``None`` if no run has that id."""
        with Session(self._engine) as session:
            row = session.get(AuditRunRow, run_id)
            return _from_row(row) if row is not None else None

    def list_runs(self, limit: int = 50) -> tuple[RunSummary, ...]:
        """Most recent runs first, without loading their findings or artifacts."""
        stmt = (
            select(AuditRunRow)
            .order_by(AuditRunRow.completed_at.desc(), AuditRunRow.id.desc())
            .limit(limit)
        )
        with Session(self._engine) as session:
            rows = session.execute(stmt).scalars().all()
            return tuple(
                RunSummary(
                    id=row.id,
                    organization=row.organization,
                    mode=row.mode,
                    started_at=_parse_dt(row.started_at),
                    completed_at=_parse_dt(row.completed_at),
                    score=row.score,
                    status=ReadinessStatus(row.status),
                    artifact_count=row.artifact_count,
                    finding_count=row.finding_count,
                )
                for row in rows
            )

    def latest(self) -> AuditRun | None:
        """The most recently completed run, or ``None`` when history is empty."""
        stmt = (
            select(AuditRunRow)
            .order_by(AuditRunRow.completed_at.desc(), AuditRunRow.id.desc())
            .limit(1)
        )
        with Session(self._engine) as session:
            row = session.execute(stmt).scalars().first()
            return _from_row(row) if row is not None else None

    def count(self) -> int:
        """Number of runs currently in history."""
        with Session(self._engine) as session:
            return len(session.execute(select(AuditRunRow.id)).all())

    # -- maintenance -------------------------------------------------------

    def reset(self) -> None:
        """Delete every stored run. Used by the 'reset local database' workflow."""
        with Session(self._engine) as session, session.begin():
            session.execute(delete(AuditRunRow))


# ---------------------------------------------------------------------------
# Domain -> rows
# ---------------------------------------------------------------------------


def _iso(value: datetime) -> str:
    return value.isoformat()


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _to_row(run: AuditRun) -> AuditRunRow:
    return AuditRunRow(
        id=run.id,
        started_at=_iso(run.started_at),
        completed_at=_iso(run.completed_at),
        reference_date=_iso(run.reference_date),
        mode=run.mode.value,
        organization=run.organization,
        product_version=run.product_version,
        rule_catalog_version=run.rule_catalog_version,
        environment_order=list(run.environment_order),
        score=run.score.score,
        status=run.score.status.value,
        base_score=run.score.base_score,
        total_penalty=run.score.total_penalty,
        counts_by_severity=dict(run.score.counts_by_severity),
        blocking_finding_ids=list(run.score.blocking_finding_ids),
        score_explanation=run.score.explanation,
        artifact_count=run.artifact_count,
        match_group_count=len(run.match_groups),
        finding_count=len(run.findings),
        artifacts=[_artifact_row(a) for a in run.artifacts],
        match_groups=[_group_row(g) for g in run.match_groups],
        findings=[_finding_row(f) for f in run.findings],
        score_lines=[_score_line_row(line) for line in run.score.penalty_lines],
        explanation=_explanation_row(run.explanation) if run.explanation else None,
    )


def _artifact_row(artifact: Artifact) -> ArtifactSnapshotRow:
    captured_at = (
        artifact.definition.captured_at
        if artifact.definition
        else (artifact.git_definition.captured_at if artifact.git_definition else None)
    )
    return ArtifactSnapshotRow(
        artifact_id=artifact.id,
        logical_id=artifact.logical_id,
        display_name=artifact.display_name,
        normalized_name=artifact.normalized_name,
        artifact_type=artifact.artifact_type.value,
        workspace_id=artifact.workspace_id,
        environment_id=artifact.environment_id,
        semantic_model_ref=artifact.semantic_model_ref,
        definition_hash=artifact.definition_hash,
        git_path=artifact.git_path,
        git_commit=artifact.git_commit,
        git_definition_hash=artifact.git_definition_hash,
        definition_captured_at=_iso(captured_at) if captured_at else None,
        last_modified_at=_iso(artifact.last_modified_at) if artifact.last_modified_at else None,
        last_deployed_at=_iso(artifact.last_deployed_at) if artifact.last_deployed_at else None,
    )


def _group_row(group: ArtifactMatchGroup) -> MatchGroupRow:
    return MatchGroupRow(
        group_id=group.group_id,
        artifact_type=group.artifact_type.value,
        display_name=group.display_name,
        member_ids=list(group.member_ids),
        environment_ids=list(group.environment_ids),
        members_by_environment={k: list(v) for k, v in group.members_by_environment.items()},
        confidence=group.confidence,
        status=group.status.value,
        requires_human_confirmation=group.requires_human_confirmation,
        evidence=[e.model_dump(mode="json") for e in group.evidence],
        rejected_candidates=[c.model_dump(mode="json") for c in group.rejected_candidates],
        identity_conflict_group_ids=list(group.identity_conflict_group_ids),
    )


def _finding_row(finding: Finding) -> FindingRow:
    return FindingRow(
        finding_id=finding.id,
        rule_id=finding.rule_id,
        rule_version=finding.rule_version,
        severity=finding.severity.value,
        title=finding.title,
        artifact_ids=list(finding.artifact_ids),
        environment_ids=list(finding.environment_ids),
        group_id=finding.group_id,
        evidence=dict(finding.evidence),
        reason=finding.reason,
        recommended_action=finding.recommended_action,
        match_confidence=finding.match_confidence,
        base_penalty=finding.base_penalty,
        penalty=finding.penalty,
        suppresses=list(finding.suppresses),
    )


def _score_line_row(line: PenaltyLine) -> ScoreLineRow:
    return ScoreLineRow(
        rule_id=line.rule_id,
        severity=line.severity.value,
        finding_count=line.finding_count,
        raw_penalty=line.raw_penalty,
        cap=line.cap,
        applied_penalty=line.applied_penalty,
        capped=line.capped,
        note=line.note,
    )


def _explanation_row(explanation: AIExplanation) -> ExplanationRow:
    return ExplanationRow(
        provider=explanation.provider,
        prompt_version=explanation.prompt_version,
        generated_at=_iso(explanation.generated_at),
        subject=explanation.subject,
        summary=explanation.summary,
        details=list(explanation.details),
        deterministic=explanation.deterministic,
        used_external_service=explanation.used_external_service,
    )


# ---------------------------------------------------------------------------
# Rows -> domain
# ---------------------------------------------------------------------------


def _from_row(row: AuditRunRow) -> AuditRun:
    artifacts = tuple(_artifact_from_row(r) for r in row.artifacts)
    groups = tuple(_group_from_row(r) for r in row.match_groups)
    findings = tuple(_finding_from_row(r) for r in row.findings)
    penalty_lines = tuple(
        PenaltyLine(
            rule_id=line.rule_id,
            severity=Severity(line.severity),
            finding_count=line.finding_count,
            raw_penalty=line.raw_penalty,
            cap=line.cap,
            applied_penalty=line.applied_penalty,
            capped=line.capped,
            note=line.note,
        )
        for line in sorted(row.score_lines, key=lambda line: line.rule_id)
    )
    score = ReadinessScore(
        base_score=row.base_score,
        penalty_lines=penalty_lines,
        total_penalty=row.total_penalty,
        score=row.score,
        status=ReadinessStatus(row.status),
        blocking_finding_ids=tuple(row.blocking_finding_ids),
        counts_by_severity=dict(row.counts_by_severity),
        explanation=row.score_explanation,
    )
    explanation = _explanation_from_row(row.explanation) if row.explanation else None

    return AuditRun(
        id=row.id,
        started_at=_parse_dt(row.started_at),
        completed_at=_parse_dt(row.completed_at),
        mode=ScanMode(row.mode),
        organization=row.organization,
        product_version=row.product_version,
        rule_catalog_version=row.rule_catalog_version,
        environment_order=tuple(row.environment_order),
        reference_date=_parse_dt(row.reference_date),
        artifacts=artifacts,
        match_groups=groups,
        findings=findings,
        score=score,
        explanation=explanation,
    )


def _artifact_from_row(row: ArtifactSnapshotRow) -> Artifact:
    captured_at = _parse_dt(row.definition_captured_at) if row.definition_captured_at else None
    definition = (
        ArtifactDefinition(
            artifact_id=row.artifact_id,
            hash=row.definition_hash,
            source=DefinitionSource.WORKSPACE,
            captured_at=captured_at,
        )
        if row.definition_hash and captured_at
        else None
    )
    git_definition = (
        ArtifactDefinition(
            artifact_id=row.artifact_id,
            hash=row.git_definition_hash,
            source=DefinitionSource.GIT,
            captured_at=captured_at,
        )
        if row.git_definition_hash and captured_at
        else None
    )
    return Artifact(
        id=row.artifact_id,
        logical_id=row.logical_id,
        display_name=row.display_name,
        normalized_name=row.normalized_name,
        artifact_type=ArtifactType(row.artifact_type),
        workspace_id=row.workspace_id,
        environment_id=row.environment_id,
        semantic_model_ref=row.semantic_model_ref,
        definition=definition,
        git_path=row.git_path,
        git_commit=row.git_commit,
        git_definition=git_definition,
        last_modified_at=_parse_dt(row.last_modified_at) if row.last_modified_at else None,
        last_deployed_at=_parse_dt(row.last_deployed_at) if row.last_deployed_at else None,
    )


def _group_from_row(row: MatchGroupRow) -> ArtifactMatchGroup:
    return ArtifactMatchGroup(
        group_id=row.group_id,
        artifact_type=ArtifactType(row.artifact_type),
        display_name=row.display_name,
        member_ids=tuple(row.member_ids),
        environment_ids=tuple(row.environment_ids),
        members_by_environment={k: tuple(v) for k, v in row.members_by_environment.items()},
        confidence=row.confidence,
        evidence=tuple(MatchEvidence.model_validate(e) for e in row.evidence),
        rejected_candidates=tuple(
            RejectedCandidate.model_validate(c) for c in row.rejected_candidates
        ),
        requires_human_confirmation=row.requires_human_confirmation,
        status=MatchStatus(row.status),
        identity_conflict_group_ids=tuple(row.identity_conflict_group_ids),
    )


def _finding_from_row(row: FindingRow) -> Finding:
    return Finding(
        id=row.finding_id,
        rule_id=row.rule_id,
        rule_version=row.rule_version,
        severity=Severity(row.severity),
        title=row.title,
        artifact_ids=tuple(row.artifact_ids),
        environment_ids=tuple(row.environment_ids),
        group_id=row.group_id,
        evidence=dict(row.evidence),
        reason=row.reason,
        recommended_action=row.recommended_action,
        match_confidence=row.match_confidence,
        base_penalty=row.base_penalty,
        penalty=row.penalty,
        suppresses=tuple(row.suppresses),
    )


def _explanation_from_row(row: ExplanationRow) -> AIExplanation:
    return AIExplanation(
        provider=row.provider,
        prompt_version=row.prompt_version,
        generated_at=_parse_dt(row.generated_at),
        subject=row.subject,
        summary=row.summary,
        details=tuple(row.details),
        deterministic=row.deterministic,
        used_external_service=row.used_external_service,
    )
