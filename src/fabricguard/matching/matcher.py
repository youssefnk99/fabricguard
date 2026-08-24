"""Deterministic, explainable cross-environment artifact matching.

The matcher answers one question: *which artifacts in DEV, TEST and PROD are the
same logical thing?* Everything downstream depends on that answer, so it is built
to be conservative and auditable rather than clever.

Evidence is applied in the priority order fixed by the specification:

1. ``LOGICAL_ID``     - same logical identifier and a compatible type (100).
2. ``NORMALIZED_NAME``- same normalised display name and a compatible type (85).
3. ``SOURCE_MAPPING`` - an explicit human-curated mapping (95).
4. ``SIMILARITY``     - close names. Proposes a candidate, never merges.

Two guarantees hold for every result:

* **Similarity never establishes identity.** A close name produces a candidate
  attached to the group and a request for human confirmation, nothing more.
* **A technical-identity conflict always wins.** If two artifacts share a name but
  declare different logical ids, the merge is refused and recorded, even when a
  human mapping asks for it. The identity has to be fixed first.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from fabricguard.domain.enums import ArtifactType, EvidenceKind, MatchStatus
from fabricguard.domain.models import (
    Artifact,
    ArtifactMatchGroup,
    MatchEvidence,
    RejectedCandidate,
    SourceMapping,
    TenantSnapshot,
    stable_id,
)
from fabricguard.matching.normalizer import normalize_identifier, similarity

__all__ = ["MatchOptions", "Matcher", "match_snapshot"]

#: Confidence deducted when one environment holds several candidate members.
AMBIGUITY_PENALTY = 15

#: Confidence deducted when an unconfirmed look-alike is attached to the group.
CANDIDATE_PENALTY = 10

#: At or above this confidence a group is accepted without human confirmation.
CONFIRMATION_THRESHOLD = 90


@dataclass(frozen=True, slots=True)
class MatchOptions:
    """Tunable, documented knobs for one matching pass."""

    environment_order: tuple[str, ...] = ("DEV", "TEST", "PROD")
    similarity_threshold: float = 0.88


class _UnionFind:
    """Minimal union-find over artifact ids, with deterministic root selection.

    The root of a set is always its lexicographically smallest member, so the
    partition produced does not depend on the order unions were requested in.
    """

    def __init__(self, items: list[str]) -> None:
        self._parent: dict[str, str] = {item: item for item in items}

    def find(self, item: str) -> str:
        root = item
        while self._parent[root] != root:
            root = self._parent[root]
        # Path compression, without changing which element is the root.
        while self._parent[item] != root:
            self._parent[item], item = root, self._parent[item]
        return root

    def union(self, left: str, right: str) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root == right_root:
            return
        low, high = sorted((left_root, right_root))
        self._parent[high] = low

    def sets(self) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = defaultdict(list)
        for item in sorted(self._parent):
            grouped[self.find(item)].append(item)
        return dict(grouped)


@dataclass
class _Workbench:
    """Mutable state accumulated while the passes run."""

    evidence: list[MatchEvidence] = field(default_factory=list)
    conflicts: list[tuple[str, str, str, str]] = field(default_factory=list)
    """(left_id, right_id, left_logical, right_logical) refusals."""


class Matcher:
    """Builds match groups from a tenant snapshot."""

    def __init__(self, options: MatchOptions | None = None) -> None:
        self._options = options or MatchOptions()

    # -- public API --------------------------------------------------------

    def match(self, snapshot: TenantSnapshot) -> tuple[ArtifactMatchGroup, ...]:
        """Partition the snapshot's artifacts into explainable match groups."""
        artifacts = self._sorted_artifacts(snapshot)
        if not artifacts:
            return ()

        by_id = {artifact.id: artifact for artifact in artifacts}
        union = _UnionFind([artifact.id for artifact in artifacts])
        bench = _Workbench()

        self._pass_logical_id(artifacts, union, bench)
        self._pass_normalized_name(artifacts, union, bench)
        self._pass_source_mappings(snapshot.source_mappings, by_id, union, bench)

        groups = self._build_groups(by_id, union, bench)
        groups = self._pass_similarity_candidates(groups, bench)
        return self._attach_conflicts(groups, by_id, bench)

    # -- pass 1: logical id ------------------------------------------------

    def _pass_logical_id(
        self, artifacts: list[Artifact], union: _UnionFind, bench: _Workbench
    ) -> None:
        """Union artifacts declaring the same logical id and a compatible type."""
        for (artifact_type, logical), members in self._bucket_by_logical_id(artifacts).items():
            anchor = members[0]
            for member in members[1:]:
                union.union(anchor.id, member.id)
                bench.evidence.append(
                    MatchEvidence(
                        kind=EvidenceKind.LOGICAL_ID,
                        detail=(
                            f"Both artifacts declare logical id '{logical}' "
                            f"and type '{artifact_type.value}'."
                        ),
                        left_artifact_id=anchor.id,
                        right_artifact_id=member.id,
                        value=logical,
                    )
                )

    # -- pass 2: normalised name -------------------------------------------

    def _pass_normalized_name(
        self, artifacts: list[Artifact], union: _UnionFind, bench: _Workbench
    ) -> None:
        """Union artifacts sharing a normalised name, unless identities clash.

        A name bucket holding two or more distinct logical ids is a technical
        identity conflict: the artifacts are called the same thing but claim to be
        different things. The merge is refused and every clashing pair recorded so
        rule FG-006 can report it with evidence.
        """
        for (artifact_type, name), members in self._bucket_by_name(artifacts).items():
            distinct_logicals = sorted(
                {
                    logical
                    for member in members
                    if (logical := normalize_identifier(member.logical_id)) is not None
                }
            )

            if len(distinct_logicals) > 1:
                self._record_identity_conflicts(members, bench)
                continue

            anchor = members[0]
            for member in members[1:]:
                union.union(anchor.id, member.id)
                bench.evidence.append(
                    MatchEvidence(
                        kind=EvidenceKind.NORMALIZED_NAME,
                        detail=(
                            f"Both artifacts normalise to the name '{name}' "
                            f"and share type '{artifact_type.value}'."
                        ),
                        left_artifact_id=anchor.id,
                        right_artifact_id=member.id,
                        value=name,
                    )
                )

    @staticmethod
    def _record_identity_conflicts(members: list[Artifact], bench: _Workbench) -> None:
        """Record every clashing pair inside a name bucket, in a stable order."""
        for index, left in enumerate(members):
            left_logical = normalize_identifier(left.logical_id)
            for right in members[index + 1 :]:
                right_logical = normalize_identifier(right.logical_id)
                if left_logical is None or right_logical is None:
                    continue
                if left_logical == right_logical:
                    continue
                bench.conflicts.append((left.id, right.id, left_logical, right_logical))
                bench.evidence.append(
                    MatchEvidence(
                        kind=EvidenceKind.IDENTITY_CONFLICT,
                        detail=(
                            f"Same normalised name but incompatible logical ids: "
                            f"'{left_logical}' and '{right_logical}'. Merge refused."
                        ),
                        left_artifact_id=left.id,
                        right_artifact_id=right.id,
                        value=f"{left_logical} != {right_logical}",
                    )
                )

    # -- pass 3: explicit source mappings ----------------------------------

    def _pass_source_mappings(
        self,
        mappings: tuple[SourceMapping, ...],
        by_id: dict[str, Artifact],
        union: _UnionFind,
        bench: _Workbench,
    ) -> None:
        """Apply human-curated mappings, refusing any that would hide a conflict."""
        for mapping in sorted(mappings, key=lambda m: m.key):
            members = [by_id[aid] for aid in sorted(mapping.artifact_ids) if aid in by_id]
            if len(members) < 2:
                continue

            logicals = sorted(
                {
                    logical
                    for member in members
                    if (logical := normalize_identifier(member.logical_id)) is not None
                }
            )
            if len(logicals) > 1:
                # A human mapping cannot paper over incompatible technical identities.
                self._record_identity_conflicts(members, bench)
                continue

            anchor = members[0]
            for member in members[1:]:
                union.union(anchor.id, member.id)
                bench.evidence.append(
                    MatchEvidence(
                        kind=EvidenceKind.SOURCE_MAPPING,
                        detail=(
                            f"Linked by explicit source mapping '{mapping.key}'"
                            + (f": {mapping.note}" if mapping.note else ".")
                        ),
                        left_artifact_id=anchor.id,
                        right_artifact_id=member.id,
                        value=mapping.key,
                    )
                )

    # -- pass 4: similarity candidates -------------------------------------

    def _pass_similarity_candidates(
        self,
        groups: tuple[ArtifactMatchGroup, ...],
        bench: _Workbench,
    ) -> tuple[ArtifactMatchGroup, ...]:
        """Attach look-alike proposals to incomplete groups without merging them.

        Only groups that are missing at least one expected environment are worth
        proposing a partner for, and only when the two occupy disjoint
        environments - two groups already present in the same stage cannot be the
        same artifact promoted through it.
        """
        expected = set(self._options.environment_order)
        incomplete = [
            group
            for group in groups
            if set(group.environment_ids) != expected and not group.identity_conflict_group_ids
        ]

        proposals: dict[str, list[RejectedCandidate]] = defaultdict(list)
        for index, left in enumerate(incomplete):
            for right in incomplete[index + 1 :]:
                if left.artifact_type is not right.artifact_type:
                    continue
                if set(left.environment_ids) & set(right.environment_ids):
                    continue
                ratio = similarity(left.display_name, right.display_name)
                if ratio < self._options.similarity_threshold or ratio >= 1.0:
                    continue

                for source, target in ((left, right), (right, left)):
                    proposals[source.group_id].append(
                        RejectedCandidate(
                            artifact_id=target.member_ids[0],
                            reason=(
                                f"Name '{target.display_name}' is {ratio:.0%} similar but no "
                                f"logical id, mapping or exact name confirms identity. "
                                f"Human confirmation required."
                            ),
                            similarity=ratio,
                        )
                    )
                    bench.evidence.append(
                        MatchEvidence(
                            kind=EvidenceKind.SIMILARITY,
                            detail=(
                                f"'{source.display_name}' and '{target.display_name}' are "
                                f"{ratio:.0%} similar. Proposed as a candidate only."
                            ),
                            left_artifact_id=source.member_ids[0],
                            right_artifact_id=target.member_ids[0],
                            similarity=ratio,
                        )
                    )

        if not proposals:
            return groups

        return tuple(
            self._with_candidates(group, tuple(proposals[group.group_id]))
            if group.group_id in proposals
            else group
            for group in groups
        )

    @staticmethod
    def _with_candidates(
        group: ArtifactMatchGroup, candidates: tuple[RejectedCandidate, ...]
    ) -> ArtifactMatchGroup:
        """Return a copy of ``group`` carrying look-alike candidates and its new score."""
        ordered = tuple(sorted(candidates, key=lambda c: (-(c.similarity or 0.0), c.artifact_id)))
        return group.model_copy(
            update={
                "rejected_candidates": group.rejected_candidates + ordered,
                "confidence": max(0, group.confidence - CANDIDATE_PENALTY),
                "requires_human_confirmation": True,
                "status": MatchStatus.AMBIGUOUS,
            }
        )

    # -- group assembly ----------------------------------------------------

    def _build_groups(
        self,
        by_id: dict[str, Artifact],
        union: _UnionFind,
        bench: _Workbench,
    ) -> tuple[ArtifactMatchGroup, ...]:
        """Turn the union-find partition into fully described match groups."""
        order = self._environment_rank()
        evidence_by_member: dict[str, list[MatchEvidence]] = defaultdict(list)
        for item in bench.evidence:
            if item.kind is EvidenceKind.IDENTITY_CONFLICT:
                continue
            evidence_by_member[item.left_artifact_id].append(item)

        groups: list[ArtifactMatchGroup] = []
        for member_ids in union.sets().values():
            members = sorted(
                (by_id[member_id] for member_id in member_ids),
                key=lambda a: (order(a.environment_id), a.workspace_id, a.id),
            )
            groups.append(self._assemble(members, evidence_by_member))

        return tuple(
            sorted(groups, key=lambda g: (g.artifact_type.value, g.display_name, g.group_id))
        )

    def _assemble(
        self, members: list[Artifact], evidence_by_member: dict[str, list[MatchEvidence]]
    ) -> ArtifactMatchGroup:
        member_ids = tuple(member.id for member in members)
        artifact_type = members[0].artifact_type

        by_environment: dict[str, list[str]] = defaultdict(list)
        for member in members:
            by_environment[member.environment_id].append(member.id)

        environment_ids = tuple(self._ordered_environment_ids(by_environment))
        members_by_environment = {
            env_id: tuple(sorted(by_environment[env_id])) for env_id in environment_ids
        }

        evidence: list[MatchEvidence] = []
        for member_id in member_ids:
            evidence.extend(evidence_by_member.get(member_id, []))
        evidence = [item for item in evidence if item.right_artifact_id in set(member_ids)]
        evidence.sort(key=lambda e: (e.kind.value, e.left_artifact_id, e.right_artifact_id))

        is_ambiguous = any(len(ids) > 1 for ids in members_by_environment.values())
        confidence = self._confidence(evidence, len(members), is_ambiguous=is_ambiguous)

        if len(members) == 1:
            evidence = [
                MatchEvidence(
                    kind=EvidenceKind.SINGLETON,
                    detail=(
                        "No counterpart was found in any other environment: no shared "
                        "logical id, no shared normalised name, no source mapping."
                    ),
                    left_artifact_id=members[0].id,
                    right_artifact_id=members[0].id,
                )
            ]

        return ArtifactMatchGroup(
            group_id=stable_id("MG", artifact_type.value, member_ids),
            artifact_type=artifact_type,
            display_name=members[0].display_name,
            member_ids=member_ids,
            environment_ids=environment_ids,
            members_by_environment=members_by_environment,
            confidence=confidence,
            evidence=tuple(evidence),
            rejected_candidates=(),
            requires_human_confirmation=is_ambiguous or confidence < CONFIRMATION_THRESHOLD,
            status=self._status(environment_ids, is_ambiguous=is_ambiguous),
        )

    def _confidence(
        self, evidence: list[MatchEvidence], member_count: int, *, is_ambiguous: bool
    ) -> int:
        """Confidence of the group, from its strongest identity evidence."""
        if member_count == 1:
            return EvidenceKind.SINGLETON.base_confidence

        establishing = [
            item.kind.base_confidence for item in evidence if item.kind.can_establish_identity
        ]
        base = max(establishing) if establishing else EvidenceKind.NORMALIZED_NAME.base_confidence
        if is_ambiguous:
            base -= AMBIGUITY_PENALTY
        return max(0, min(100, base))

    def _status(self, environment_ids: tuple[str, ...], *, is_ambiguous: bool) -> MatchStatus:
        if is_ambiguous:
            return MatchStatus.AMBIGUOUS
        if len(environment_ids) == 1:
            return MatchStatus.ORPHAN
        if set(self._options.environment_order).issubset(environment_ids):
            return MatchStatus.COMPLETE
        return MatchStatus.PARTIAL

    # -- conflicts ---------------------------------------------------------

    def _attach_conflicts(
        self,
        groups: tuple[ArtifactMatchGroup, ...],
        by_id: dict[str, Artifact],
        bench: _Workbench,
    ) -> tuple[ArtifactMatchGroup, ...]:
        """Cross-reference groups that were refused a merge, and record why."""
        if not bench.conflicts:
            return groups

        group_of: dict[str, str] = {}
        for group in groups:
            for member_id in group.member_ids:
                group_of[member_id] = group.group_id

        conflict_groups: dict[str, set[str]] = defaultdict(set)
        rejections: dict[str, list[RejectedCandidate]] = defaultdict(list)
        conflict_evidence = [
            item for item in bench.evidence if item.kind is EvidenceKind.IDENTITY_CONFLICT
        ]

        for left_id, right_id, left_logical, right_logical in bench.conflicts:
            left_group, right_group = group_of.get(left_id), group_of.get(right_id)
            if left_group is None or right_group is None or left_group == right_group:
                continue
            conflict_groups[left_group].add(right_group)
            conflict_groups[right_group].add(left_group)
            for source_group, target_id, own, other in (
                (left_group, right_id, left_logical, right_logical),
                (right_group, left_id, right_logical, left_logical),
            ):
                rejections[source_group].append(
                    RejectedCandidate(
                        artifact_id=target_id,
                        reason=(
                            f"Shares the display name '{by_id[target_id].display_name}' but "
                            f"declares logical id '{other}' instead of '{own}'. Merging them "
                            f"would assert an identity the metadata contradicts."
                        ),
                        conflicting_value=f"{own} != {other}",
                    )
                )

        updated: list[ArtifactMatchGroup] = []
        for group in groups:
            if group.group_id not in conflict_groups:
                updated.append(group)
                continue
            own_evidence = tuple(
                item
                for item in conflict_evidence
                if group_of.get(item.left_artifact_id) == group.group_id
                or group_of.get(item.right_artifact_id) == group.group_id
            )
            updated.append(
                group.model_copy(
                    update={
                        "identity_conflict_group_ids": tuple(
                            sorted(conflict_groups[group.group_id])
                        ),
                        "rejected_candidates": tuple(
                            sorted(rejections[group.group_id], key=lambda c: c.artifact_id)
                        ),
                        "evidence": tuple(
                            sorted(
                                group.evidence + own_evidence,
                                key=lambda e: (
                                    e.kind.value,
                                    e.left_artifact_id,
                                    e.right_artifact_id,
                                ),
                            )
                        ),
                        "requires_human_confirmation": True,
                        "status": MatchStatus.AMBIGUOUS,
                    }
                )
            )
        return tuple(updated)

    # -- helpers -----------------------------------------------------------

    def _environment_rank(self) -> Callable[[str], tuple[int, str]]:
        """Sort key placing known environments in promotion order, others last."""
        ranks = {name: index for index, name in enumerate(self._options.environment_order)}
        fallback = len(ranks)

        def rank(environment_id: str) -> tuple[int, str]:
            return (ranks.get(environment_id, fallback), environment_id)

        return rank

    def _ordered_environment_ids(self, environment_ids: Iterable[str]) -> list[str]:
        rank = self._environment_rank()
        return sorted(environment_ids, key=rank)

    def _sorted_artifacts(self, snapshot: TenantSnapshot) -> list[Artifact]:
        rank = self._environment_rank()
        return sorted(
            snapshot.artifacts,
            key=lambda a: (rank(a.environment_id), a.workspace_id, a.id),
        )

    @staticmethod
    def _bucket_by_logical_id(
        artifacts: list[Artifact],
    ) -> dict[tuple[ArtifactType, str], list[Artifact]]:
        buckets: dict[tuple[ArtifactType, str], list[Artifact]] = defaultdict(list)
        for artifact in artifacts:
            logical = normalize_identifier(artifact.logical_id)
            if logical is not None:
                buckets[(artifact.artifact_type, logical)].append(artifact)
        return {key: members for key, members in sorted(buckets.items()) if len(members) > 1}

    @staticmethod
    def _bucket_by_name(
        artifacts: list[Artifact],
    ) -> dict[tuple[ArtifactType, str], list[Artifact]]:
        buckets: dict[tuple[ArtifactType, str], list[Artifact]] = defaultdict(list)
        for artifact in artifacts:
            if artifact.normalized_name:
                buckets[(artifact.artifact_type, artifact.normalized_name)].append(artifact)
        return {key: members for key, members in sorted(buckets.items()) if len(members) > 1}


def match_snapshot(
    snapshot: TenantSnapshot, options: MatchOptions | None = None
) -> tuple[ArtifactMatchGroup, ...]:
    """Convenience wrapper around :class:`Matcher` for one-shot use."""
    return Matcher(options).match(snapshot)
