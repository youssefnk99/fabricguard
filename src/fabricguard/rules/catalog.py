"""The FabricGuard rule catalog: FG-001 through FG-008.

Two design decisions run through the whole catalog and are worth stating once.

**One root cause, one finding.** Rules aggregate at the level of a match group,
not of an individual artifact. A report bound to a missing model in three
environments is one broken binding, so it is one FG-002 finding listing three
environments - not three findings that would triple the penalty for a single
mistake.

**Explicit precedence between overlapping rules.** Some conditions are two views
of the same underlying problem. Rather than let both fire and quietly
double-charge the score, the narrower rule stands down and the finding that does
fire records what it suppressed, so the reviewer can see the reasoning:

============================  ==========================  ==========================
Situation                     Rule that fires             Rules that stand down
============================  ==========================  ==========================
Present in exactly one env    FG-007 (orphan)             FG-001
Present in 2+, missing some   FG-001 (missing env)        -
Incompatible logical ids      FG-006 (identity)           FG-001, FG-007
============================  ==========================  ==========================

An artifact that exists only in DEV is not "missing from TEST and PROD" in any
useful sense - it was never promoted at all. Reporting it once as an orphan is
both cheaper and more honest than reporting two critical absences.
"""

from __future__ import annotations

from collections.abc import Iterator

from fabricguard.domain.enums import ArtifactType, Severity
from fabricguard.domain.models import Artifact, ArtifactMatchGroup, Finding
from fabricguard.rules.base import Rule, RuleContext

__all__ = [
    "ALL_RULES",
    "RULES_BY_ID",
    "MissingEnvironmentRule",
    "rule_for",
]


def _env_list(environment_ids: tuple[str, ...]) -> str:
    """Render environments for a human: ``'TEST'`` or ``'DEV, TEST and PROD'``."""
    if not environment_ids:
        return "no environment"
    if len(environment_ids) == 1:
        return environment_ids[0]
    return f"{', '.join(environment_ids[:-1])} and {environment_ids[-1]}"


def _in_identity_conflict(group: ArtifactMatchGroup) -> bool:
    """Whether FG-006 already owns this group's story."""
    return bool(group.identity_conflict_group_ids)


# ---------------------------------------------------------------------------
# FG-001
# ---------------------------------------------------------------------------


class MissingEnvironmentRule(Rule):
    """An artifact promoted through part of the pipeline but absent further along."""

    rule_id = "FG-001"
    severity = Severity.CRITICAL
    title = "Artifact missing from an expected environment"
    condition = (
        "A match group is present in at least two environments but absent from at "
        "least one expected environment. Groups present in exactly one environment "
        "are reported by FG-007 instead, and groups in identity conflict by FG-006."
    )
    base_penalty = 10
    max_penalty = 25

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        for group in context.groups:
            if _in_identity_conflict(group):
                continue
            if len(group.environment_ids) < 2:
                continue  # An orphan was never promoted: FG-007 owns this.
            missing = group.missing_environments(context.expected_environments)
            if not missing:
                continue

            present = context.in_promotion_order(group.environment_ids)
            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=group.member_ids,
                environment_ids=missing,
                match_confidence=group.confidence,
                evidence={
                    "artifact_type": group.artifact_type.value,
                    "display_name": group.display_name,
                    "environments_missing": ", ".join(missing),
                    "environments_present": ", ".join(present),
                    "expected_environments": ", ".join(context.expected_environments),
                    "match_confidence": str(group.confidence),
                },
                reason=(
                    f"'{group.display_name}' ({group.artifact_type.value}) exists in "
                    f"{_env_list(present)} but was not found in {_env_list(missing)}. "
                    f"A partial promotion means the environments no longer tell the same "
                    f"story, and anything downstream that expects this artifact will fail."
                ),
                recommended_action=(
                    f"Confirm whether '{group.display_name}' was deliberately withheld from "
                    f"{_env_list(missing)}. If it was not, promote it through the deployment "
                    f"pipeline. If it was, record the exclusion so future scans stay quiet."
                ),
            )


# ---------------------------------------------------------------------------
# FG-002
# ---------------------------------------------------------------------------


class MissingDependencyRule(Rule):
    """A report bound to a semantic model that does not exist beside it."""

    rule_id = "FG-002"
    severity = Severity.CRITICAL
    title = "Report dependency points to a missing semantic model"
    condition = (
        "A report declares a semantic-model reference that resolves to no semantic "
        "model in the report's own environment, by logical id or by technical id."
    )
    base_penalty = 12
    max_penalty = 25

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        for group in context.groups:
            if group.artifact_type is not ArtifactType.REPORT:
                continue

            broken: list[Artifact] = [
                member
                for member in context.members(group)
                if member.semantic_model_ref is not None
                and context.resolve_semantic_model(member) is None
            ]
            if not broken:
                continue

            environments = context.in_promotion_order([member.environment_id for member in broken])
            references = sorted({member.semantic_model_ref or "" for member in broken})
            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=[member.id for member in broken],
                environment_ids=environments,
                match_confidence=group.confidence,
                evidence={
                    "display_name": group.display_name,
                    "environments_affected": ", ".join(environments),
                    "unresolved_reference": ", ".join(references),
                    "resolution_scope": "same environment, by logical id or technical id",
                },
                reason=(
                    f"The report '{group.display_name}' binds to semantic model "
                    f"'{', '.join(references)}', which does not exist in "
                    f"{_env_list(environments)}. The report cannot refresh or render there: "
                    f"this is a broken deployment, not a cosmetic difference."
                ),
                recommended_action=(
                    f"Deploy the missing semantic model to {_env_list(environments)}, or "
                    f"repoint the report to the model that environment actually holds. "
                    f"Verify the binding after the fix, then rescan."
                ),
            )


# ---------------------------------------------------------------------------
# FG-003
# ---------------------------------------------------------------------------


class ReleaseDefinitionDriftRule(Rule):
    """The release candidate and production disagree about the definition."""

    rule_id = "FG-003"
    severity = Severity.HIGH
    title = "Definition differs between the release candidate and production"
    condition = (
        "For the last two environments of the promotion order - TEST and PROD by "
        "default - the same match group carries different definition hashes."
    )
    base_penalty = 8
    max_penalty = 20

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        pair = context.release_pair
        if pair is None:
            return
        candidate_env, production_env = pair

        for group in context.groups:
            candidate = self._hashes(context, group, candidate_env)
            production = self._hashes(context, group, production_env)
            if not candidate or not production or candidate == production:
                continue

            affected = [
                member.id
                for member in context.members(group)
                if member.environment_id in (candidate_env, production_env)
            ]
            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=affected,
                environment_ids=[candidate_env, production_env],
                match_confidence=group.confidence,
                evidence={
                    "display_name": group.display_name,
                    f"{candidate_env}_definition_hash": ", ".join(sorted(candidate)),
                    f"{production_env}_definition_hash": ", ".join(sorted(production)),
                    "comparison": f"{candidate_env} vs {production_env}",
                },
                reason=(
                    f"'{group.display_name}' does not carry the same definition in "
                    f"{candidate_env} and {production_env}. What was validated in "
                    f"{candidate_env} is therefore not what is running in {production_env}, "
                    f"so the sign-off does not cover the deployed artifact."
                ),
                recommended_action=(
                    f"Compare the two definitions and establish which one is intended. "
                    f"Re-promote from {candidate_env} if {production_env} has drifted, or "
                    f"investigate the direct change made to {production_env} if it has not."
                ),
            )

    @staticmethod
    def _hashes(context: RuleContext, group: ArtifactMatchGroup, environment_id: str) -> set[str]:
        """Distinct deployed definition hashes this group has in one environment."""
        return {
            member.definition_hash
            for member in context.members(group)
            if member.environment_id == environment_id and member.definition_hash is not None
        }


# ---------------------------------------------------------------------------
# FG-004
# ---------------------------------------------------------------------------


class AmbiguousMatchRule(Rule):
    """More than one artifact could be the same thing, and nothing settles it."""

    rule_id = "FG-004"
    severity = Severity.HIGH
    title = "Multiple candidates exist for the same match"
    condition = (
        "A match group holds more than one member in a single environment, or carries "
        "an unconfirmed look-alike proposed by name similarity. Refusals caused by a "
        "hard identity conflict are reported by FG-006 instead."
    )
    base_penalty = 7
    max_penalty = 20

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        for group in context.groups:
            if _in_identity_conflict(group):
                continue

            duplicated = {
                env_id: ids for env_id, ids in group.members_by_environment.items() if len(ids) > 1
            }
            look_alikes = group.rejected_candidates
            if not duplicated and not look_alikes:
                continue

            environments = context.in_promotion_order(
                list(duplicated) or list(group.environment_ids)
            )
            evidence = {
                "display_name": group.display_name,
                "match_confidence": str(group.confidence),
                "requires_human_confirmation": str(group.requires_human_confirmation).lower(),
            }
            if duplicated:
                evidence["duplicate_members"] = "; ".join(
                    f"{env_id}: {', '.join(ids)}" for env_id, ids in sorted(duplicated.items())
                )
            if look_alikes:
                evidence["unconfirmed_candidates"] = "; ".join(
                    f"{candidate.artifact_id}"
                    + (f" ({candidate.similarity:.0%} similar)" if candidate.similarity else "")
                    for candidate in look_alikes
                )

            reason = (
                f"'{group.display_name}' cannot be matched to exactly one counterpart. "
                + (
                    f"{_env_list(tuple(sorted(duplicated)))} holds several artifacts with the "
                    f"same normalised name but different technical ids. "
                    if duplicated
                    else ""
                )
                + (
                    "A similarly named artifact was proposed but no logical id, mapping or "
                    "exact name confirms it is the same thing. "
                    if look_alikes
                    else ""
                )
                + "Every downstream verdict about this artifact rests on a guess until a "
                "human settles which one is which."
            )
            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=group.member_ids,
                environment_ids=environments,
                match_confidence=group.confidence,
                evidence=evidence,
                reason=reason,
                recommended_action=(
                    f"Confirm which artifact is the real '{group.display_name}'. Assign a "
                    f"logical id, or add an explicit source mapping, so the next scan matches "
                    f"it without guessing. Retire or rename the duplicate."
                ),
            )


# ---------------------------------------------------------------------------
# FG-005
# ---------------------------------------------------------------------------


class GitOutOfSyncRule(Rule):
    """The workspace and the repository hold different definitions."""

    rule_id = "FG-005"
    severity = Severity.HIGH
    title = "Workspace definition is out of sync with Git"
    condition = (
        "An artifact declares a Git path, and either no committed definition was "
        "captured for it, or the committed hash differs from the deployed hash."
    )
    base_penalty = 5
    max_penalty = 15

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        for group in context.groups:
            drifted = [
                member
                for member in context.members(group)
                if member.is_git_connected and self._is_out_of_sync(member)
            ]
            if not drifted:
                continue

            environments = context.in_promotion_order([m.environment_id for m in drifted])
            evidence = {
                "display_name": group.display_name,
                "environments_affected": ", ".join(environments),
            }
            for member in drifted:
                evidence[f"{member.environment_id}_git_path"] = member.git_path or ""
                evidence[f"{member.environment_id}_workspace_hash"] = (
                    member.definition_hash or "(none)"
                )
                evidence[f"{member.environment_id}_git_hash"] = (
                    member.git_definition_hash or "(not committed)"
                )
                if member.git_commit:
                    evidence[f"{member.environment_id}_git_commit"] = member.git_commit

            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=[member.id for member in drifted],
                environment_ids=environments,
                match_confidence=group.confidence,
                evidence=evidence,
                reason=(
                    f"'{group.display_name}' is connected to Git in {_env_list(environments)}, "
                    f"but the deployed definition and the committed definition are not the "
                    f"same. The repository is no longer a reliable record of what is running, "
                    f"so a redeploy from source would silently change behaviour."
                ),
                recommended_action=(
                    "Open the Git status for this item and decide which side is authoritative. "
                    "Commit the workspace change, or update the workspace from source. Do not "
                    "release while the two disagree."
                ),
            )

    @staticmethod
    def _is_out_of_sync(artifact: Artifact) -> bool:
        if artifact.git_definition_hash is None:
            return True
        return artifact.git_definition_hash != artifact.definition_hash


# ---------------------------------------------------------------------------
# FG-006
# ---------------------------------------------------------------------------


class IdentityConflictRule(Rule):
    """Same name, contradictory identity claims."""

    rule_id = "FG-006"
    severity = Severity.HIGH
    title = "Technical identity is incompatible"
    condition = (
        "Two artifacts share a normalised name and a type but declare different "
        "logical ids, so the matcher refused to merge them."
    )
    base_penalty = 7
    max_penalty = 15

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        groups_by_id = {group.group_id: group for group in context.groups}
        reported: set[frozenset[str]] = set()

        for group in context.groups:
            for other_id in group.identity_conflict_group_ids:
                other = groups_by_id.get(other_id)
                if other is None:
                    continue
                pair_key = frozenset({group.group_id, other_id})
                if pair_key in reported:
                    continue
                reported.add(pair_key)

                members = context.members(group) + context.members(other)
                environments = context.in_promotion_order([m.environment_id for m in members])
                logical_ids = sorted(
                    {member.logical_id for member in members if member.logical_id is not None}
                )
                yield self.build_finding(
                    group_id=group.group_id,
                    artifact_ids=[member.id for member in members],
                    environment_ids=environments,
                    match_confidence=None,
                    suppresses=("FG-001", "FG-007"),
                    evidence={
                        "display_name": group.display_name,
                        "conflicting_logical_ids": ", ".join(logical_ids),
                        "environments_affected": ", ".join(environments),
                        "artifacts": ", ".join(
                            f"{member.id} ({member.environment_id}, logical_id="
                            f"{member.logical_id or 'none'})"
                            for member in members
                        ),
                        "merge_decision": "refused - identity evidence contradicts the name",
                    },
                    reason=(
                        f"'{group.display_name}' appears in {_env_list(environments)} under "
                        f"incompatible logical ids ({', '.join(logical_ids)}). The name says "
                        f"these are the same artifact; the identity metadata says they are "
                        f"not. FabricGuard refuses to guess, so no drift comparison between "
                        f"them is trustworthy until this is resolved."
                    ),
                    recommended_action=(
                        "Decide which logical id is correct and align the artifacts on it. If "
                        "they really are different artifacts, rename one so the collision "
                        "stops hiding a genuine comparison."
                    ),
                )


# ---------------------------------------------------------------------------
# FG-007
# ---------------------------------------------------------------------------


class OrphanArtifactRule(Rule):
    """An artifact that never left the environment it was created in."""

    rule_id = "FG-007"
    severity = Severity.MEDIUM
    title = "Artifact is orphaned in one environment"
    condition = (
        "A match group has members in exactly one environment, more than one "
        "environment is expected, and the group is not in identity conflict."
    )
    base_penalty = 3
    max_penalty = 10

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        if len(context.expected_environments) < 2:
            return

        for group in context.groups:
            if _in_identity_conflict(group):
                continue
            if len(group.environment_ids) != 1:
                continue

            environment_id = group.environment_ids[0]
            missing = tuple(env for env in context.expected_environments if env != environment_id)
            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=group.member_ids,
                environment_ids=[environment_id],
                match_confidence=group.confidence,
                suppresses=("FG-001",),
                evidence={
                    "display_name": group.display_name,
                    "artifact_type": group.artifact_type.value,
                    "only_environment": environment_id,
                    "absent_from": ", ".join(missing),
                    "match_evidence": "no logical id, name or mapping links it to another stage",
                },
                reason=(
                    f"'{group.display_name}' exists only in {environment_id} and has no "
                    f"counterpart anywhere else. It is either work in progress, or something "
                    f"abandoned that is still consuming capacity and confusing inventories. "
                    f"Reported once as an orphan rather than as an absence from "
                    f"{_env_list(missing)}, which would charge the same problem twice."
                ),
                recommended_action=(
                    f"Decide the intent: promote '{group.display_name}' if it is meant to "
                    f"ship, mark it as {environment_id}-only if it is a sandbox item, or "
                    f"delete it if it is abandoned."
                ),
            )


# ---------------------------------------------------------------------------
# FG-008
# ---------------------------------------------------------------------------


class StaleDeploymentRule(Rule):
    """Nobody can say when this last shipped."""

    rule_id = "FG-008"
    severity = Severity.LOW
    title = "Deployment history is missing or stale"
    condition = (
        "An artifact has no recorded deployment timestamp, or its last deployment is "
        "older than the configured threshold measured from the snapshot's reference "
        "date - never from the wall clock."
    )
    base_penalty = 1
    max_penalty = 5

    def evaluate(self, context: RuleContext) -> Iterator[Finding]:
        for group in context.groups:
            stale = [member for member in context.members(group) if context.is_stale(member)]
            if not stale:
                continue

            environments = context.in_promotion_order([member.environment_id for member in stale])
            evidence = {
                "display_name": group.display_name,
                "environments_affected": ", ".join(environments),
                "threshold_days": str(context.stale_deployment_days),
                "reference_date": context.reference_date.date().isoformat(),
            }
            for member in stale:
                evidence[f"{member.environment_id}_last_deployed_at"] = (
                    member.last_deployed_at.date().isoformat()
                    if member.last_deployed_at
                    else "(never recorded)"
                )

            missing_history = [m for m in stale if m.last_deployed_at is None]
            yield self.build_finding(
                group_id=group.group_id,
                artifact_ids=[member.id for member in stale],
                environment_ids=environments,
                match_confidence=group.confidence,
                evidence=evidence,
                reason=(
                    f"'{group.display_name}' has no usable recent deployment record in "
                    f"{_env_list(environments)}"
                    + (
                        " (no deployment was ever recorded there)"
                        if missing_history
                        else f" (last deployment is more than {context.stale_deployment_days} "
                        f"days before the reference date)"
                    )
                    + ". This does not break anything on its own, but it means an incident "
                    "review cannot establish what changed or when."
                ),
                recommended_action=(
                    "Confirm the artifact is still in use. If it is, redeploy it through the "
                    "pipeline so a dated record exists. If it is not, retire it."
                ),
            )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

#: Every rule, in catalog order. This tuple is the single source of truth: the
#: engine, the documentation table and the score breakdown all read it.
ALL_RULES: tuple[Rule, ...] = (
    MissingEnvironmentRule(),
    MissingDependencyRule(),
    ReleaseDefinitionDriftRule(),
    AmbiguousMatchRule(),
    GitOutOfSyncRule(),
    IdentityConflictRule(),
    OrphanArtifactRule(),
    StaleDeploymentRule(),
)

RULES_BY_ID: dict[str, Rule] = {rule.rule_id: rule for rule in ALL_RULES}


def rule_for(rule_id: str) -> Rule:
    """Look up a rule by id, raising a clear error when it is unknown."""
    try:
        return RULES_BY_ID[rule_id]
    except KeyError as exc:
        known = ", ".join(sorted(RULES_BY_ID))
        msg = f"Unknown rule id {rule_id!r}. Known rules: {known}"
        raise KeyError(msg) from exc
