"""Loads a synthetic tenant from a local JSON fixture.

This is the only connector implemented in this milestone. It reads a file from
disk, validates it against the domain model and returns it. There is no network
call, no credential, no cache and no clock: the fixture carries its own
``reference_date`` so that age-based rules give the same answer forever.

The fixture is entirely invented. See ``docs/clean_room_policy.md``.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from fabricguard.connectors.base import Connector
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

__all__ = ["MockConnector", "load_snapshot"]


class FixtureError(ValueError):
    """The fixture on disk is missing, malformed or internally inconsistent."""


class MockConnector(Connector):
    """Serves a :class:`TenantSnapshot` from a JSON fixture on disk."""

    def __init__(self, fixture_path: Path) -> None:
        self._fixture_path = fixture_path

    @property
    def mode(self) -> ScanMode:
        return ScanMode.DEMO

    @property
    def description(self) -> str:
        return f"Synthetic demo fixture ({self._fixture_path.name}) - offline, read-only"

    @property
    def fixture_path(self) -> Path:
        """Where this connector reads from."""
        return self._fixture_path

    def collect(self) -> TenantSnapshot:
        """Read and validate the fixture."""
        return load_snapshot(self._fixture_path)


def load_snapshot(fixture_path: Path) -> TenantSnapshot:
    """Parse a demo fixture into a validated snapshot.

    Normalised names are computed here rather than stored in the fixture. Keeping
    the derived form out of the file means the fixture cannot drift from the
    normaliser, and a change to normalisation rules is immediately visible in the
    matching tests instead of being masked by a stale cached value.
    """
    if not fixture_path.is_file():
        msg = f"Demo fixture not found at {fixture_path}. Expected a JSON file."
        raise FixtureError(msg)

    try:
        raw: Any = json.loads(fixture_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        msg = f"Demo fixture at {fixture_path} is not valid JSON: {exc}"
        raise FixtureError(msg) from exc

    if not isinstance(raw, dict):
        msg = f"Demo fixture at {fixture_path} must contain a JSON object at the top level."
        raise FixtureError(msg)

    reference_date = _parse_datetime(raw.get("reference_date"), field="reference_date")

    environments = tuple(
        Environment(
            id=str(item["id"]),
            name=str(item.get("name", item["id"])),
            order=int(item.get("order", index)),
            description=str(item.get("description", "")),
        )
        for index, item in enumerate(_expect_list(raw, "environments"))
    )

    workspaces = tuple(
        Workspace(
            id=str(item["id"]),
            environment_id=str(item["environment_id"]),
            display_name=str(item["display_name"]),
            normalized_name=normalize_name(str(item["display_name"])),
        )
        for item in _expect_list(raw, "workspaces")
    )

    artifacts = tuple(
        _build_artifact(item, reference_date) for item in _expect_list(raw, "artifacts")
    )

    source_mappings = tuple(
        SourceMapping(
            key=str(item["key"]),
            artifact_type=ArtifactType(str(item["artifact_type"])),
            artifact_ids=tuple(str(value) for value in item["artifact_ids"]),
            note=str(item.get("note", "")),
        )
        for item in raw.get("source_mappings", [])
    )

    snapshot = TenantSnapshot(
        organization=str(raw.get("organization", "Unknown organization")),
        mode=ScanMode.DEMO,
        reference_date=reference_date,
        environments=environments,
        workspaces=workspaces,
        artifacts=artifacts,
        source_mappings=source_mappings,
    )
    _validate_referential_integrity(snapshot, fixture_path)
    return snapshot


def _build_artifact(item: dict[str, Any], captured_at: datetime) -> Artifact:
    artifact_id = str(item["id"])
    display_name = str(item["display_name"])

    definition = _build_definition(
        artifact_id, item.get("definition_hash"), DefinitionSource.WORKSPACE, captured_at
    )
    git_definition = _build_definition(
        artifact_id, item.get("git_definition_hash"), DefinitionSource.GIT, captured_at
    )

    return Artifact(
        id=artifact_id,
        logical_id=_optional_str(item.get("logical_id")),
        display_name=display_name,
        normalized_name=normalize_name(display_name),
        artifact_type=ArtifactType(str(item["artifact_type"])),
        workspace_id=str(item["workspace_id"]),
        environment_id=str(item["environment_id"]),
        semantic_model_ref=_optional_str(item.get("semantic_model_ref")),
        definition=definition,
        git_path=_optional_str(item.get("git_path")),
        git_commit=_optional_str(item.get("git_commit")),
        git_definition=git_definition,
        last_modified_at=_parse_optional_datetime(item.get("last_modified_at")),
        last_deployed_at=_parse_optional_datetime(item.get("last_deployed_at")),
    )


def _build_definition(
    artifact_id: str, hash_value: Any, source: DefinitionSource, captured_at: datetime
) -> ArtifactDefinition | None:
    text = _optional_str(hash_value)
    if text is None:
        return None
    return ArtifactDefinition(
        artifact_id=artifact_id, hash=text, source=source, captured_at=captured_at
    )


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_datetime(value: Any, *, field: str) -> datetime:
    parsed = _parse_optional_datetime(value)
    if parsed is None:
        msg = f"Fixture field '{field}' is required and must be an ISO-8601 timestamp."
        raise FixtureError(msg)
    return parsed


def _parse_optional_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        msg = f"Not a valid ISO-8601 timestamp: {text!r}"
        raise FixtureError(msg) from exc


def _expect_list(raw: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = raw.get(key)
    if not isinstance(value, list):
        msg = f"Fixture field '{key}' is required and must be a list."
        raise FixtureError(msg)
    return value


def _validate_referential_integrity(snapshot: TenantSnapshot, fixture_path: Path) -> None:
    """Fail loudly on a fixture that would silently produce nonsense findings.

    A workspace pointing at a non-existent environment, or an artifact at a
    non-existent workspace, would quietly distort environment coverage and the
    readiness score. Better to refuse the file than to audit a broken map.
    """
    environment_ids = {environment.id for environment in snapshot.environments}
    workspace_ids = {workspace.id for workspace in snapshot.workspaces}
    artifact_ids = {artifact.id for artifact in snapshot.artifacts}
    problems: list[str] = []

    if len(artifact_ids) != len(snapshot.artifacts):
        problems.append("artifact ids are not unique")

    for workspace in snapshot.workspaces:
        if workspace.environment_id not in environment_ids:
            problems.append(
                f"workspace '{workspace.id}' references unknown environment "
                f"'{workspace.environment_id}'"
            )

    workspace_environment = {ws.id: ws.environment_id for ws in snapshot.workspaces}
    for artifact in snapshot.artifacts:
        if artifact.workspace_id not in workspace_ids:
            problems.append(
                f"artifact '{artifact.id}' references unknown workspace '{artifact.workspace_id}'"
            )
        elif workspace_environment[artifact.workspace_id] != artifact.environment_id:
            problems.append(
                f"artifact '{artifact.id}' claims environment '{artifact.environment_id}' "
                f"but its workspace belongs to "
                f"'{workspace_environment[artifact.workspace_id]}'"
            )

    for mapping in snapshot.source_mappings:
        unknown = [aid for aid in mapping.artifact_ids if aid not in artifact_ids]
        if unknown:
            problems.append(
                f"source mapping '{mapping.key}' references unknown artifacts: "
                f"{', '.join(sorted(unknown))}"
            )

    if problems:
        detail = "\n  - ".join(problems)
        msg = f"Demo fixture at {fixture_path} is inconsistent:\n  - {detail}"
        raise FixtureError(msg)
