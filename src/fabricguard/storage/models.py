"""SQLAlchemy 2.x tables for local scan history.

Design notes
------------
**Timestamps are stored as ISO-8601 text, not as ``DateTime``.** SQLite has no
native timestamp type, and the DBAPI adapter silently drops the timezone on the
way in. Storing the ISO string keeps a run byte-identical across a save/load
round-trip, which the determinism tests depend on.

**Collections are stored as JSON.** Member id lists and evidence maps are read
back whole and never queried field by field, so a JSON column is the honest
representation. Anything the UI filters on - severity, rule id, status - is a
real column with a real index.

**Nothing here holds a secret.** There is no credential, token or connection
string column, because no layer above ever produces one.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

__all__ = [
    "ArtifactSnapshotRow",
    "AuditRunRow",
    "Base",
    "ExplanationRow",
    "FindingRow",
    "MatchGroupRow",
    "ScoreLineRow",
]


class Base(DeclarativeBase):
    """Declarative base for every FabricGuard table."""


class AuditRunRow(Base):
    """One completed scan."""

    __tablename__ = "audit_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    started_at: Mapped[str] = mapped_column(String(40))
    completed_at: Mapped[str] = mapped_column(String(40))
    reference_date: Mapped[str] = mapped_column(String(40))

    mode: Mapped[str] = mapped_column(String(32))
    organization: Mapped[str] = mapped_column(String(200))
    product_version: Mapped[str] = mapped_column(String(32))
    rule_catalog_version: Mapped[str] = mapped_column(String(32))
    environment_order: Mapped[list[str]] = mapped_column(JSON)

    score: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    base_score: Mapped[int] = mapped_column(Integer)
    total_penalty: Mapped[int] = mapped_column(Integer)
    counts_by_severity: Mapped[dict[str, int]] = mapped_column(JSON)
    blocking_finding_ids: Mapped[list[str]] = mapped_column(JSON)
    score_explanation: Mapped[str] = mapped_column(Text)

    artifact_count: Mapped[int] = mapped_column(Integer)
    match_group_count: Mapped[int] = mapped_column(Integer)
    finding_count: Mapped[int] = mapped_column(Integer)

    artifacts: Mapped[list[ArtifactSnapshotRow]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )
    match_groups: Mapped[list[MatchGroupRow]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )
    findings: Mapped[list[FindingRow]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )
    score_lines: Mapped[list[ScoreLineRow]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )
    explanation: Mapped[ExplanationRow | None] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin", uselist=False
    )

    __table_args__ = (Index("ix_audit_runs_completed_at", "completed_at"),)


class ArtifactSnapshotRow(Base):
    """One artifact as observed during one run."""

    __tablename__ = "artifact_snapshots"

    row_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id", ondelete="CASCADE"))

    artifact_id: Mapped[str] = mapped_column(String(128))
    logical_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    display_name: Mapped[str] = mapped_column(String(400))
    normalized_name: Mapped[str] = mapped_column(String(400))
    artifact_type: Mapped[str] = mapped_column(String(32))
    workspace_id: Mapped[str] = mapped_column(String(128))
    environment_id: Mapped[str] = mapped_column(String(64))

    semantic_model_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    definition_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    git_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    git_commit: Mapped[str | None] = mapped_column(String(128), nullable=True)
    git_definition_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    definition_captured_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_modified_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_deployed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    run: Mapped[AuditRunRow] = relationship(back_populates="artifacts")

    __table_args__ = (
        UniqueConstraint("run_id", "artifact_id", name="uq_artifact_per_run"),
        Index("ix_artifact_env", "run_id", "environment_id"),
    )


class MatchGroupRow(Base):
    """One cross-environment match group produced during one run."""

    __tablename__ = "match_groups"

    row_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id", ondelete="CASCADE"))

    group_id: Mapped[str] = mapped_column(String(64))
    artifact_type: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(400))
    member_ids: Mapped[list[str]] = mapped_column(JSON)
    environment_ids: Mapped[list[str]] = mapped_column(JSON)
    members_by_environment: Mapped[dict[str, list[str]]] = mapped_column(JSON)
    confidence: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    requires_human_confirmation: Mapped[bool] = mapped_column(Boolean)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    rejected_candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    identity_conflict_group_ids: Mapped[list[str]] = mapped_column(JSON)

    run: Mapped[AuditRunRow] = relationship(back_populates="match_groups")

    __table_args__ = (UniqueConstraint("run_id", "group_id", name="uq_group_per_run"),)


class FindingRow(Base):
    """One rule finding produced during one run."""

    __tablename__ = "findings"

    row_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id", ondelete="CASCADE"))

    finding_id: Mapped[str] = mapped_column(String(64))
    rule_id: Mapped[str] = mapped_column(String(16))
    rule_version: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(300))

    artifact_ids: Mapped[list[str]] = mapped_column(JSON)
    environment_ids: Mapped[list[str]] = mapped_column(JSON)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence: Mapped[dict[str, str]] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text)
    recommended_action: Mapped[str] = mapped_column(Text)
    match_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_penalty: Mapped[int] = mapped_column(Integer)
    penalty: Mapped[int] = mapped_column(Integer)
    suppresses: Mapped[list[str]] = mapped_column(JSON)

    run: Mapped[AuditRunRow] = relationship(back_populates="findings")

    __table_args__ = (
        UniqueConstraint("run_id", "finding_id", name="uq_finding_per_run"),
        Index("ix_finding_rule", "run_id", "rule_id"),
        Index("ix_finding_severity", "run_id", "severity"),
    )


class ScoreLineRow(Base):
    """One rule's contribution to a run's score."""

    __tablename__ = "score_lines"

    row_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id", ondelete="CASCADE"))

    rule_id: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16))
    finding_count: Mapped[int] = mapped_column(Integer)
    raw_penalty: Mapped[int] = mapped_column(Integer)
    cap: Mapped[int] = mapped_column(Integer)
    applied_penalty: Mapped[int] = mapped_column(Integer)
    capped: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str] = mapped_column(Text)

    run: Mapped[AuditRunRow] = relationship(back_populates="score_lines")

    __table_args__ = (UniqueConstraint("run_id", "rule_id", name="uq_score_line_per_run"),)


class ExplanationRow(Base):
    """The optional narrative attached to a run.

    ``used_external_service`` is persisted deliberately. If a remote provider is
    ever added, the audit trail must be able to answer "did this summary leave the
    machine?" for any historical run, not just the current configuration.
    """

    __tablename__ = "ai_explanations"

    row_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("audit_runs.id", ondelete="CASCADE"), unique=True
    )

    provider: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    generated_at: Mapped[str] = mapped_column(String(40))
    subject: Mapped[str] = mapped_column(String(128))
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[list[str]] = mapped_column(JSON)
    deterministic: Mapped[bool] = mapped_column(Boolean)
    used_external_service: Mapped[bool] = mapped_column(Boolean)

    run: Mapped[AuditRunRow] = relationship(back_populates="explanation")
