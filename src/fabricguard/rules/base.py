"""Rule abstraction and the read-only context every rule receives.

A rule is a pure function of a :class:`RuleContext`. It may not mutate the
snapshot, may not call the network, and may not read the wall clock - the clock
it is allowed to read is ``context.reference_date``, which travels inside the
snapshot. Those three constraints are what make two scans of the same input
produce byte-identical findings.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
from typing import ClassVar

from fabricguard.domain.enums import ArtifactType, Severity
from fabricguard.domain.models import (
    Artifact,
    ArtifactMatchGroup,
    Finding,
    TenantSnapshot,
    stable_id,
)
from fabricguard.matching.normalizer import normalize_identifier

__all__ = ["Rule", "RuleContext", "weighted_penalty"]


def weighted_penalty(base_penalty: int, match_confidence: int | None) -> int:
    """Scale a rule's base penalty by how sure we are the match is real.

    A drift finding built on a 70%-confidence match should not cost as much as one
    built on a certain match, because part of what it reports may be a matching
    error rather than a real problem. The arithmetic is integer-only - rounding
    half up via ``(x * c + 50) // 100`` - so it never produces a floating-point
    difference between two runs on two machines.

    A finding always costs at least 1 point: a low-confidence match is still worth
    a reviewer's attention, and a zero-cost finding would be invisible in the score
    breakdown.
    """
    if match_confidence is None:
        return base_penalty
    if base_penalty == 0:
        return 0
    return max(1, (base_penalty * match_confidence + 50) // 100)


# NOTE: no ``slots=True`` here. ``cached_property`` stores its result in the
# instance ``__dict__``, which a slotted class does not have. Frozen is still
# fine: ``cached_property`` writes to ``__dict__`` directly, bypassing the
# frozen ``__setattr__``.
@dataclass(frozen=True)
class RuleContext:
    """Everything a rule is allowed to look at."""

    snapshot: TenantSnapshot
    groups: tuple[ArtifactMatchGroup, ...]
    expected_environments: tuple[str, ...]
    stale_deployment_days: int

    # -- indices -----------------------------------------------------------

    @cached_property
    def artifacts_by_id(self) -> Mapping[str, Artifact]:
        """Every observed artifact, keyed by technical id."""
        return self.snapshot.artifacts_by_id

    @cached_property
    def reference_date(self) -> datetime:
        """The clock rules must use instead of ``datetime.now()``."""
        return self.snapshot.reference_date

    @cached_property
    def stale_before(self) -> datetime:
        """A deployment at or before this instant counts as stale."""
        return self.reference_date - timedelta(days=self.stale_deployment_days)

    @cached_property
    def release_pair(self) -> tuple[str, str] | None:
        """The two environments whose definitions must agree before a release.

        By default this is ``(TEST, PROD)``: the last two stages of the configured
        promotion order. Teams that add a UAT stage get ``(UAT, PROD)`` without a
        code change, which is the behaviour rule FG-003 actually intends.
        """
        if len(self.expected_environments) < 2:
            return None
        return (self.expected_environments[-2], self.expected_environments[-1])

    @cached_property
    def _semantic_models_by_environment(self) -> Mapping[str, Mapping[str, Artifact]]:
        """Per environment, a lookup of semantic models by logical id and by id."""
        index: dict[str, dict[str, Artifact]] = {}
        for artifact in self.snapshot.artifacts:
            if artifact.artifact_type is not ArtifactType.SEMANTIC_MODEL:
                continue
            bucket = index.setdefault(artifact.environment_id, {})
            bucket[artifact.id.casefold()] = artifact
            logical = normalize_identifier(artifact.logical_id)
            if logical is not None:
                bucket[logical] = artifact
        return index

    # -- helpers -----------------------------------------------------------

    def artifact(self, artifact_id: str) -> Artifact:
        """Look up one artifact by technical id."""
        return self.artifacts_by_id[artifact_id]

    def members(self, group: ArtifactMatchGroup) -> tuple[Artifact, ...]:
        """Resolve a group's members to artifacts, in the group's own order."""
        return tuple(self.artifacts_by_id[member_id] for member_id in group.member_ids)

    def resolve_semantic_model(self, report: Artifact) -> Artifact | None:
        """Find the semantic model a report binds to, inside its own environment.

        The reference may be a logical id or a technical id; both are accepted. A
        model living in another environment does not count: a PROD report bound to
        a model that only exists in DEV is exactly the breakage FG-002 reports.
        """
        reference = normalize_identifier(report.semantic_model_ref)
        if reference is None:
            return None
        return self._semantic_models_by_environment.get(report.environment_id, {}).get(reference)

    def is_stale(self, artifact: Artifact) -> bool:
        """Whether an artifact's last deployment is older than the threshold."""
        if artifact.last_deployed_at is None:
            return True
        return artifact.last_deployed_at <= self.stale_before

    def in_promotion_order(self, environment_ids: Sequence[str]) -> tuple[str, ...]:
        """Sort environment ids by configured promotion order, unknown ones last."""
        ranks = {name: index for index, name in enumerate(self.expected_environments)}
        fallback = len(ranks)
        return tuple(sorted(environment_ids, key=lambda e: (ranks.get(e, fallback), e)))


class Rule(ABC):
    """One deterministic check over a matched snapshot.

    Subclasses declare their identity and cost as class variables so the catalog,
    the documentation and the score breakdown all read the same numbers from one
    place. ``base_penalty`` is what a single finding costs; ``max_penalty`` is the
    ceiling on everything this rule may remove from the score in one run.
    """

    rule_id: ClassVar[str]
    version: ClassVar[str] = "1.0.0"
    severity: ClassVar[Severity]
    title: ClassVar[str]
    condition: ClassVar[str]
    base_penalty: ClassVar[int]
    max_penalty: ClassVar[int]

    @abstractmethod
    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        """Yield every finding this rule observes in ``context``."""
        raise NotImplementedError

    # -- finding construction ---------------------------------------------

    def build_finding(
        self,
        *,
        artifact_ids: Sequence[str],
        environment_ids: Sequence[str],
        evidence: Mapping[str, str],
        reason: str,
        recommended_action: str,
        group_id: str | None = None,
        match_confidence: int | None = None,
        suppresses: Sequence[str] = (),
    ) -> Finding:
        """Assemble a finding with a stable id and a confidence-weighted penalty.

        The id is derived from the business key only - rule, artifacts, environments
        - and never from the prose. Rewording a ``reason`` therefore does not change
        the identity of a finding, so a reviewer who dismissed one yesterday still
        recognises it today.
        """
        artifacts = tuple(sorted(artifact_ids))
        environments = tuple(sorted(environment_ids))
        return Finding(
            id=stable_id("FND", self.rule_id, artifacts, environments),
            rule_id=self.rule_id,
            rule_version=self.version,
            severity=self.severity,
            title=self.title,
            artifact_ids=artifacts,
            environment_ids=environments,
            group_id=group_id,
            evidence=dict(sorted(evidence.items())),
            reason=reason,
            recommended_action=recommended_action,
            match_confidence=match_confidence,
            base_penalty=self.base_penalty,
            penalty=weighted_penalty(self.base_penalty, match_confidence),
            suppresses=tuple(suppresses),
        )
