"""One test per rule in the catalog, plus the clean-snapshot negative case."""

from __future__ import annotations

from datetime import timedelta

from fabricguard.domain.enums import ArtifactType, Severity
from fabricguard.matching.matcher import Matcher, MatchOptions
from fabricguard.rules.base import RuleContext, weighted_penalty
from fabricguard.rules.catalog import ALL_RULES, rule_for
from fabricguard.rules.engine import RuleEngine, evaluate_rules

from .factories import DEFAULT_REFERENCE_DATE, artifact, snapshot

EXPECTED_ENVIRONMENTS = ("DEV", "TEST", "PROD")


def _context(
    snap, *, stale_deployment_days: int = 180, expected=EXPECTED_ENVIRONMENTS
) -> RuleContext:
    groups = Matcher(MatchOptions(environment_order=expected)).match(snap)
    return RuleContext(
        snapshot=snap,
        groups=groups,
        expected_environments=expected,
        stale_deployment_days=stale_deployment_days,
    )


def _findings_for(rule_id: str, snap) -> tuple:
    return tuple(rule_for(rule_id).evaluate(_context(snap)))


class TestWeightedPenalty:
    def test_full_confidence_is_unscaled(self) -> None:
        assert weighted_penalty(10, 100) == 10

    def test_half_confidence_halves_the_penalty(self) -> None:
        assert weighted_penalty(10, 50) == 5

    def test_missing_confidence_is_unscaled(self) -> None:
        assert weighted_penalty(10, None) == 10

    def test_zero_base_penalty_stays_zero(self) -> None:
        assert weighted_penalty(0, 50) == 0

    def test_a_finding_always_costs_at_least_one_point(self) -> None:
        assert weighted_penalty(10, 1) == 1


class TestNoFalsePositives:
    def test_a_fully_healthy_snapshot_raises_nothing(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Regional P&L Model",
                environment_id="DEV",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-model",
                definition_hash="h-1",
                git_path="/m.SemanticModel",
                git_definition_hash="h-1",
            ),
            artifact(
                "sem-2",
                "Regional P&L Model",
                environment_id="TEST",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-model",
                definition_hash="h-1",
                git_path="/m.SemanticModel",
                git_definition_hash="h-1",
            ),
            artifact(
                "sem-3",
                "Regional P&L Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-model",
                definition_hash="h-1",
                git_path="/m.SemanticModel",
                git_definition_hash="h-1",
            ),
            artifact(
                "rpt-1",
                "Regional P&L Report",
                environment_id="DEV",
                logical_id="lg-report",
                semantic_model_ref="lg-model",
                definition_hash="h-2",
            ),
            artifact(
                "rpt-2",
                "Regional P&L Report",
                environment_id="TEST",
                logical_id="lg-report",
                semantic_model_ref="lg-model",
                definition_hash="h-2",
            ),
            artifact(
                "rpt-3",
                "Regional P&L Report",
                environment_id="PROD",
                logical_id="lg-report",
                semantic_model_ref="lg-model",
                definition_hash="h-2",
            ),
        ]
        findings = evaluate_rules(
            snapshot(artifacts),
            Matcher().match(snapshot(artifacts)),
            expected_environments=EXPECTED_ENVIRONMENTS,
            stale_deployment_days=180,
        )
        assert findings == ()


class TestMissingEnvironment:
    def test_present_in_two_missing_a_third_is_critical(self) -> None:
        artifacts = [
            artifact("dev-1", "Vendor Report", environment_id="DEV", logical_id="lg-vendor"),
            artifact("test-1", "Vendor Report", environment_id="TEST", logical_id="lg-vendor"),
        ]
        findings = _findings_for("FG-001", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "FG-001"
        assert finding.severity is Severity.CRITICAL
        assert finding.environment_ids == ("PROD",)
        assert finding.artifact_ids == ("dev-1", "test-1")
        assert finding.match_confidence == 100
        assert finding.penalty == finding.base_penalty

    def test_present_in_exactly_one_environment_is_not_a_missing_environment(self) -> None:
        artifacts = [artifact("dev-1", "Sandbox Report", environment_id="DEV")]
        assert _findings_for("FG-001", snapshot(artifacts)) == ()


class TestMissingDependency:
    def test_unresolved_reference_is_critical(self) -> None:
        artifacts = [
            artifact(
                "rpt-1",
                "Executive Report",
                environment_id="DEV",
                semantic_model_ref="lg-does-not-exist",
            ),
        ]
        findings = _findings_for("FG-002", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.CRITICAL
        assert finding.artifact_ids == ("rpt-1",)
        assert finding.environment_ids == ("DEV",)

    def test_resolved_reference_raises_nothing(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Executive Model",
                environment_id="DEV",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-model",
            ),
            artifact(
                "rpt-1", "Executive Report", environment_id="DEV", semantic_model_ref="lg-model"
            ),
        ]
        assert _findings_for("FG-002", snapshot(artifacts)) == ()

    def test_reports_with_no_dependency_declared_raise_nothing(self) -> None:
        artifacts = [artifact("rpt-1", "Standalone Report", environment_id="DEV")]
        assert _findings_for("FG-002", snapshot(artifacts)) == ()


class TestReleaseDefinitionDrift:
    def test_test_and_prod_hash_mismatch_is_high(self) -> None:
        artifacts = [
            artifact(
                "dev-1",
                "Tax Model",
                environment_id="DEV",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-tax",
                definition_hash="h-dev",
            ),
            artifact(
                "test-1",
                "Tax Model",
                environment_id="TEST",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-tax",
                definition_hash="h-test",
            ),
            artifact(
                "prod-1",
                "Tax Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-tax",
                definition_hash="h-prod",
            ),
        ]
        findings = _findings_for("FG-003", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.HIGH
        assert finding.environment_ids == ("PROD", "TEST")

    def test_matching_hash_raises_nothing(self) -> None:
        artifacts = [
            artifact(
                "test-1",
                "Tax Model",
                environment_id="TEST",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-tax",
                definition_hash="h-same",
            ),
            artifact(
                "prod-1",
                "Tax Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-tax",
                definition_hash="h-same",
            ),
        ]
        assert _findings_for("FG-003", snapshot(artifacts)) == ()


class TestAmbiguousMatch:
    def test_duplicate_members_in_one_environment(self) -> None:
        artifacts = [
            artifact("dev-a", "Customer Churn Report", environment_id="DEV"),
            artifact("dev-b", "Customer Churn Report", environment_id="DEV"),
        ]
        findings = _findings_for("FG-004", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.HIGH
        assert finding.environment_ids == ("DEV",)
        assert set(finding.artifact_ids) == {"dev-a", "dev-b"}

    def test_unconfirmed_look_alike_also_counts_as_ambiguous(self) -> None:
        artifacts = [
            artifact("dev-1", "Regional Sales Report", environment_id="DEV"),
            artifact("prod-1", "Regional Sales Report v2", environment_id="PROD"),
        ]
        groups = Matcher(MatchOptions(similarity_threshold=0.80)).match(snapshot(artifacts))
        context = RuleContext(
            snapshot=snapshot(artifacts),
            groups=groups,
            expected_environments=EXPECTED_ENVIRONMENTS,
            stale_deployment_days=180,
        )
        findings = tuple(rule_for("FG-004").evaluate(context))
        assert len(findings) == 2  # one finding per incomplete group carrying a look-alike


class TestGitOutOfSync:
    def test_committed_hash_differs_from_deployed_hash(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Inventory Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                definition_hash="h-deployed",
                git_path="/m.SemanticModel",
                git_definition_hash="h-committed",
            ),
        ]
        findings = _findings_for("FG-005", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.HIGH
        assert finding.environment_ids == ("PROD",)

    def test_matching_git_hash_raises_nothing(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Inventory Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                definition_hash="h-same",
                git_path="/m.SemanticModel",
                git_definition_hash="h-same",
            ),
        ]
        assert _findings_for("FG-005", snapshot(artifacts)) == ()

    def test_no_git_path_raises_nothing(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Inventory Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                definition_hash="h-x",
            ),
        ]
        assert _findings_for("FG-005", snapshot(artifacts)) == ()


class TestIdentityConflict:
    def _conflicting_snapshot(self):
        artifacts = [
            artifact(
                "dev-1", "Supply Chain Risk Report", environment_id="DEV", logical_id="lg-original"
            ),
            artifact(
                "test-1",
                "Supply Chain Risk Report",
                environment_id="TEST",
                logical_id="lg-recreated",
            ),
        ]
        return snapshot(artifacts)

    def test_incompatible_logical_ids_raise_exactly_one_finding(self) -> None:
        findings = _findings_for("FG-006", self._conflicting_snapshot())

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.HIGH
        assert set(finding.artifact_ids) == {"dev-1", "test-1"}
        assert finding.environment_ids == ("DEV", "TEST")
        assert set(finding.suppresses) == {"FG-001", "FG-007"}

    def test_conflict_actually_suppresses_missing_environment_and_orphan(self) -> None:
        snap = self._conflicting_snapshot()
        groups = Matcher().match(snap)
        all_findings = RuleEngine(ALL_RULES).evaluate(
            snap, groups, expected_environments=EXPECTED_ENVIRONMENTS, stale_deployment_days=180
        )
        rule_ids = {f.rule_id for f in all_findings}
        assert rule_ids == {"FG-006"}


class TestOrphanArtifact:
    def test_single_environment_member_is_medium(self) -> None:
        artifacts = [artifact("dev-1", "Marketing Sandbox Report", environment_id="DEV")]
        findings = _findings_for("FG-007", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.MEDIUM
        assert finding.environment_ids == ("DEV",)

    def test_with_fewer_than_two_expected_environments_the_rule_is_silent(self) -> None:
        artifacts = [artifact("dev-1", "Marketing Sandbox Report", environment_id="DEV")]
        snap = snapshot(artifacts)
        groups = Matcher(MatchOptions(environment_order=("DEV",))).match(snap)
        context = RuleContext(
            snapshot=snap, groups=groups, expected_environments=("DEV",), stale_deployment_days=180
        )
        assert tuple(rule_for("FG-007").evaluate(context)) == ()


class TestStaleDeployment:
    def test_deployment_older_than_threshold_is_low(self) -> None:
        old = DEFAULT_REFERENCE_DATE - timedelta(days=400)
        artifacts = [
            artifact(
                "sem-1",
                "Budget Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                last_deployed_at=old,
            ),
        ]
        findings = _findings_for("FG-008", snapshot(artifacts))

        assert len(findings) == 1
        finding = findings[0]
        assert finding.severity is Severity.LOW
        assert finding.environment_ids == ("PROD",)

    def test_never_deployed_is_also_stale(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Budget Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                last_deployed_at=None,
            ),
        ]
        findings = _findings_for("FG-008", snapshot(artifacts))
        assert len(findings) == 1
        assert "never recorded" in findings[0].evidence["PROD_last_deployed_at"]

    def test_recent_deployment_raises_nothing(self) -> None:
        recent = DEFAULT_REFERENCE_DATE - timedelta(days=5)
        artifacts = [
            artifact(
                "sem-1",
                "Budget Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                last_deployed_at=recent,
            ),
        ]
        assert _findings_for("FG-008", snapshot(artifacts)) == ()

    def test_threshold_is_measured_from_the_snapshot_reference_date_not_the_wall_clock(
        self,
    ) -> None:
        just_inside = DEFAULT_REFERENCE_DATE - timedelta(days=179)
        artifacts = [
            artifact(
                "sem-1",
                "Budget Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                last_deployed_at=just_inside,
            ),
        ]
        assert _findings_for("FG-008", snapshot(artifacts)) == ()


def test_every_catalog_rule_has_a_dedicated_test_class() -> None:
    """Guard against a rule being added to the catalog without matching coverage."""
    covered = {
        "FG-001",
        "FG-002",
        "FG-003",
        "FG-004",
        "FG-005",
        "FG-006",
        "FG-007",
        "FG-008",
    }
    assert {rule.rule_id for rule in ALL_RULES} == covered
