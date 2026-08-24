"""Minimal builders for hand-crafted snapshots in unit tests.

Not a test module itself (no ``test_`` prefix, pytest will not collect it). Every
default is deliberately inert - a fresh artifact from :func:`artifact` triggers no
rule - so a test only has to override the two or three fields relevant to what it
is checking.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from fabricguard.domain.enums import ArtifactType, DefinitionSource, ScanMode
from fabricguard.domain.models import (
    Artifact,
    ArtifactDefinition,
    Environment,
    SourceMapping,
    TenantSnapshot,
    Workspace,
)
from fabricguard.matching.normalizer import normalize_name

__all__ = [
    "DEFAULT_ENVIRONMENTS",
    "DEFAULT_REFERENCE_DATE",
    "artifact",
    "environment",
    "mapping",
    "snapshot",
    "workspace",
]

DEFAULT_REFERENCE_DATE = datetime.fromisoformat("2026-06-15T00:00:00+00:00")


def environment(env_id: str, order: int) -> Environment:
    return Environment(id=env_id, name=env_id.title(), order=order)


DEFAULT_ENVIRONMENTS: tuple[Environment, ...] = (
    environment("DEV", 0),
    environment("TEST", 1),
    environment("PROD", 2),
)


def workspace(workspace_id: str, environment_id: str, display_name: str | None = None) -> Workspace:
    name = display_name or f"{environment_id} workspace"
    return Workspace(
        id=workspace_id,
        environment_id=environment_id,
        display_name=name,
        normalized_name=normalize_name(name),
    )


def _definition(
    artifact_id: str, hash_value: str | None, *, source: DefinitionSource, captured_at: datetime
) -> ArtifactDefinition | None:
    if hash_value is None:
        return None
    return ArtifactDefinition(
        artifact_id=artifact_id, hash=hash_value, source=source, captured_at=captured_at
    )


def artifact(
    artifact_id: str,
    display_name: str,
    *,
    environment_id: str,
    workspace_id: str | None = None,
    artifact_type: ArtifactType = ArtifactType.REPORT,
    logical_id: str | None = None,
    semantic_model_ref: str | None = None,
    definition_hash: str | None = "h-default",
    git_path: str | None = None,
    git_commit: str | None = None,
    git_definition_hash: str | None = None,
    last_modified_at: datetime | None = DEFAULT_REFERENCE_DATE,
    last_deployed_at: datetime | None = DEFAULT_REFERENCE_DATE,
    captured_at: datetime = DEFAULT_REFERENCE_DATE,
) -> Artifact:
    """Build one artifact. Every field not passed is a value that triggers no rule."""
    resolved_workspace_id = workspace_id or f"ws-{environment_id.lower()}"
    return Artifact(
        id=artifact_id,
        logical_id=logical_id,
        display_name=display_name,
        normalized_name=normalize_name(display_name),
        artifact_type=artifact_type,
        workspace_id=resolved_workspace_id,
        environment_id=environment_id,
        semantic_model_ref=semantic_model_ref,
        definition=_definition(
            artifact_id, definition_hash, source=DefinitionSource.WORKSPACE, captured_at=captured_at
        ),
        git_path=git_path,
        git_commit=git_commit,
        git_definition=_definition(
            artifact_id, git_definition_hash, source=DefinitionSource.GIT, captured_at=captured_at
        ),
        last_modified_at=last_modified_at,
        last_deployed_at=last_deployed_at,
    )


def mapping(
    key: str, artifact_ids: Sequence[str], *, artifact_type: ArtifactType, note: str = ""
) -> SourceMapping:
    return SourceMapping(
        key=key, artifact_type=artifact_type, artifact_ids=tuple(artifact_ids), note=note
    )


def snapshot(
    artifacts: Iterable[Artifact],
    *,
    environments: Sequence[Environment] = DEFAULT_ENVIRONMENTS,
    workspaces: Sequence[Workspace] | None = None,
    source_mappings: Sequence[SourceMapping] = (),
    reference_date: datetime = DEFAULT_REFERENCE_DATE,
    organization: str = "Test Org",
) -> TenantSnapshot:
    """Build a snapshot. Default workspaces are one per environment, id ``ws-<env>``."""
    resolved_workspaces = (
        tuple(workspaces)
        if workspaces is not None
        else tuple(workspace(f"ws-{env.id.lower()}", env.id) for env in environments)
    )
    return TenantSnapshot(
        organization=organization,
        mode=ScanMode.DEMO,
        reference_date=reference_date,
        environments=tuple(environments),
        workspaces=resolved_workspaces,
        artifacts=tuple(artifacts),
        source_mappings=tuple(source_mappings),
    )
