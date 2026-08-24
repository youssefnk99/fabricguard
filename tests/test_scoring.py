"""Tests for release-readiness scoring: arithmetic, caps, and critical blocking."""

from __future__ import annotations

from fabricguard.domain.enums import ReadinessStatus, Severity
from fabricguard.domain.models import Finding
from fabricguard.rules.catalog import rule_for
from fabricguard.scoring.readiness import (
    BASE_SCORE,
    READY_THRESHOLD,
    REVIEW_THRESHOLD,
    calculate_readiness,
    status_for,
)


def _finding(
    finding_id: str,
    rule_id: str,
    severity: Severity,
    penalty: int,
    *,
    base_penalty: int | None = None,
) -> Finding:
    return Finding(
        id=finding_id,
        rule_id=rule_id,
        rule_version="1.0.0",
        severity=severity,
        title="Test finding",
        artifact_ids=("a-1",),
        environment_ids=("DEV",),
        evidence={},
        reason="reason",
        recommended_action="action",
        base_penalty=base_penalty if base_penalty is not None else penalty,
        penalty=penalty,
    )


class TestStatusBands:
    def test_ready_at_the_top_of_the_range(self) -> None:
        assert status_for(100, has_critical=False) is ReadinessStatus.READY
        assert status_for(READY_THRESHOLD, has_critical=False) is ReadinessStatus.READY

    def test_review_required_just_below_ready(self) -> None:
        assert (
            status_for(READY_THRESHOLD - 1, has_critical=False) is ReadinessStatus.REVIEW_REQUIRED
        )
        assert status_for(REVIEW_THRESHOLD, has_critical=False) is ReadinessStatus.REVIEW_REQUIRED

    def test_not_ready_below_review_threshold(self) -> None:
        assert status_for(REVIEW_THRESHOLD - 1, has_critical=False) is ReadinessStatus.NOT_READY
        assert status_for(0, has_critical=False) is ReadinessStatus.NOT_READY

    def test_a_critical_finding_blocks_regardless_of_a_high_score(self) -> None:
        # Score alone would read "Ready", but a critical finding is a hard No-Go.
        assert status_for(99, has_critical=True) is ReadinessStatus.NOT_READY
        assert status_for(100, has_critical=True) is ReadinessStatus.NOT_READY


class TestCalculateReadiness:
    def test_no_findings_is_a_perfect_score(self) -> None:
        score = calculate_readiness([])
        assert score.score == BASE_SCORE
        assert score.status is ReadinessStatus.READY
        assert score.total_penalty == 0
        assert score.penalty_lines == ()
        assert not score.has_blockers

    def test_penalties_from_different_rules_accumulate(self) -> None:
        findings = [
            _finding("f1", "FG-007", Severity.MEDIUM, 3),
            _finding("f2", "FG-008", Severity.LOW, 1),
        ]
        score = calculate_readiness(findings)
        assert score.total_penalty == 4
        assert score.score == BASE_SCORE - 4

    def test_a_single_critical_finding_forces_not_ready_even_with_a_high_score(self) -> None:
        findings = [_finding("f1", "FG-002", Severity.CRITICAL, 1)]
        score = calculate_readiness(findings)
        assert score.score == BASE_SCORE - 1
        assert score.status is ReadinessStatus.NOT_READY
        assert score.blocking_finding_ids == ("f1",)
        assert score.has_blockers

    def test_score_never_drops_below_zero(self) -> None:
        # An off-catalog rule id carries no cap, isolating the floor-at-zero guard
        # in calculate_readiness from the separately-tested per-rule cap behaviour.
        findings = [_finding(f"f{i}", "FG-999", Severity.CRITICAL, 1000) for i in range(3)]
        score = calculate_readiness(findings)
        assert score.score == 0
        assert score.status is ReadinessStatus.NOT_READY

    def test_a_rule_absent_from_the_active_catalog_is_uncapped(self) -> None:
        findings = [_finding("f1", "FG-999", Severity.HIGH, 40)]
        score = calculate_readiness(findings)
        line = next(line for line in score.penalty_lines if line.rule_id == "FG-999")
        assert line.cap == 40  # falls back to the raw penalty; nothing to cap against
        assert line.capped is False
        assert "not present in the active catalog" in line.note

    def test_duplicate_finding_ids_are_not_double_counted(self) -> None:
        finding = _finding("f1", "FG-007", Severity.MEDIUM, 3)
        score = calculate_readiness([finding, finding, finding])
        assert score.total_penalty == 3
        assert score.counts_by_severity[Severity.MEDIUM.value] == 1

    def test_a_rule_is_capped_at_its_declared_maximum(self) -> None:
        rule = rule_for("FG-001")  # max_penalty = 25, base_penalty = 10
        findings = [
            _finding(f"f{i}", rule.rule_id, rule.severity, rule.base_penalty) for i in range(4)
        ]
        score = calculate_readiness(findings)

        line = next(line for line in score.penalty_lines if line.rule_id == "FG-001")
        assert line.raw_penalty == 40  # 4 findings x 10
        assert line.cap == 25
        assert line.applied_penalty == 25
        assert line.capped is True
        assert score.total_penalty == 25

    def test_an_uncapped_rule_charges_its_full_raw_penalty(self) -> None:
        rule = rule_for("FG-008")  # max_penalty = 5, base_penalty = 1
        findings = [
            _finding(f"f{i}", rule.rule_id, rule.severity, rule.base_penalty) for i in range(3)
        ]
        score = calculate_readiness(findings)

        line = next(line for line in score.penalty_lines if line.rule_id == "FG-008")
        assert line.raw_penalty == 3
        assert line.applied_penalty == 3
        assert line.capped is False

    def test_counts_by_severity_lists_every_level_even_at_zero(self) -> None:
        score = calculate_readiness([_finding("f1", "FG-007", Severity.MEDIUM, 3)])
        assert score.counts_by_severity == {
            Severity.CRITICAL.value: 0,
            Severity.HIGH.value: 0,
            Severity.MEDIUM.value: 1,
            Severity.LOW.value: 0,
        }

    def test_explanation_mentions_the_score_and_status(self) -> None:
        score = calculate_readiness([_finding("f1", "FG-002", Severity.CRITICAL, 5)])
        assert str(score.score) in score.explanation
        assert score.status.label in score.explanation
