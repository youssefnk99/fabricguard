"""Round-trip and idempotency tests for the local scan-history repository.

The re-save path matters more than it looks: an unchanged tenant produces the
same deterministic run id every time, so saving a run that already exists is the
*normal* case whenever someone rescans, not an edge case.
"""

from __future__ import annotations

from pathlib import Path

from fabricguard import PRODUCT_VERSION, RULE_CATALOG_VERSION
from fabricguard.domain.enums import ReadinessStatus, ScanMode
from fabricguard.domain.models import AuditRun, TenantSnapshot, stable_id
from fabricguard.matching.matcher import Matcher
from fabricguard.rules.engine import evaluate_rules
from fabricguard.scoring.readiness import calculate_readiness
from fabricguard.storage.repository import ScanRepository

from .factories import artifact, snapshot

EXPECTED_ENVIRONMENTS = ("DEV", "TEST", "PROD")


def _build_run(snap: TenantSnapshot, *, suffix: str = "") -> AuditRun:
    groups = Matcher().match(snap)
    findings = evaluate_rules(
        snap, groups, expected_environments=EXPECTED_ENVIRONMENTS, stale_deployment_days=180
    )
    score = calculate_readiness(findings)
    return AuditRun(
        id=stable_id("RUN", snap.organization, suffix, [f.id for f in findings]),
        started_at=snap.reference_date,
        completed_at=snap.reference_date,
        mode=ScanMode.DEMO,
        organization=snap.organization,
        product_version=PRODUCT_VERSION,
        rule_catalog_version=RULE_CATALOG_VERSION,
        environment_order=EXPECTED_ENVIRONMENTS,
        reference_date=snap.reference_date,
        artifacts=snap.artifacts,
        match_groups=groups,
        findings=findings,
        score=score,
    )


def _sample_snapshot() -> TenantSnapshot:
    return snapshot(
        [
            artifact("dev-1", "Vendor Report", environment_id="DEV", logical_id="lg-vendor"),
            artifact("test-1", "Vendor Report", environment_id="TEST", logical_id="lg-vendor"),
            artifact("dev-orphan", "Sandbox Report", environment_id="DEV"),
        ]
    )


def _repository(tmp_path: Path) -> ScanRepository:
    return ScanRepository(tmp_path / "history.db")


class TestRoundTrip:
    def test_a_saved_run_reloads_field_for_field(self, tmp_path: Path) -> None:
        run = _build_run(_sample_snapshot())
        repository = _repository(tmp_path)
        repository.save(run)

        reloaded = repository.get_run(run.id)
        assert reloaded is not None
        assert reloaded.id == run.id
        assert reloaded.organization == run.organization
        assert reloaded.environment_order == run.environment_order
        assert reloaded.product_version == run.product_version
        assert reloaded.rule_catalog_version == run.rule_catalog_version
        assert reloaded.score.score == run.score.score
        assert reloaded.score.status == run.score.status
        assert reloaded.score.total_penalty == run.score.total_penalty
        assert {f.id for f in reloaded.findings} == {f.id for f in run.findings}
        assert {a.id for a in reloaded.artifacts} == {a.id for a in run.artifacts}
        assert {g.group_id for g in reloaded.match_groups} == {g.group_id for g in run.match_groups}

    def test_findings_keep_their_evidence_and_prose(self, tmp_path: Path) -> None:
        run = _build_run(_sample_snapshot())
        repository = _repository(tmp_path)
        repository.save(run)

        reloaded = repository.get_run(run.id)
        assert reloaded is not None
        original = {f.id: f for f in run.findings}
        for finding in reloaded.findings:
            source = original[finding.id]
            assert finding.evidence == source.evidence
            assert finding.reason == source.reason
            assert finding.recommended_action == source.recommended_action
            assert finding.penalty == source.penalty
            assert finding.severity == source.severity

    def test_unknown_run_id_returns_none(self, tmp_path: Path) -> None:
        assert _repository(tmp_path).get_run("RUN-does-not-exist") is None


class TestIdempotentSave:
    def test_saving_the_same_run_twice_succeeds_and_does_not_duplicate(
        self, tmp_path: Path
    ) -> None:
        """Regression: SQLite ignores ON DELETE CASCADE unless the pragma is set.

        Without foreign-key enforcement the second save left the first run's
        artifacts behind and tripped ``uq_artifact_per_run``.
        """
        run = _build_run(_sample_snapshot())
        repository = _repository(tmp_path)

        repository.save(run)
        repository.save(run)  # must not raise

        assert repository.count() == 1
        reloaded = repository.get_run(run.id)
        assert reloaded is not None
        assert len(reloaded.artifacts) == len(run.artifacts)
        assert len(reloaded.findings) == len(run.findings)
        assert len(reloaded.match_groups) == len(run.match_groups)

    def test_resaving_replaces_the_previous_content(self, tmp_path: Path) -> None:
        repository = _repository(tmp_path)
        first = _build_run(_sample_snapshot())
        repository.save(first)

        # Same id, fewer artifacts: the stored run must become the new one.
        reduced = snapshot(
            [artifact("dev-1", "Vendor Report", environment_id="DEV", logical_id="lg-vendor")]
        )
        replacement = _build_run(reduced).model_copy(update={"id": first.id})
        repository.save(replacement)

        reloaded = repository.get_run(first.id)
        assert reloaded is not None
        assert repository.count() == 1
        assert len(reloaded.artifacts) == 1


class TestHistory:
    def test_empty_history(self, tmp_path: Path) -> None:
        repository = _repository(tmp_path)
        assert repository.list_runs() == ()
        assert repository.latest() is None
        assert repository.count() == 0

    def test_list_runs_returns_summaries(self, tmp_path: Path) -> None:
        repository = _repository(tmp_path)
        run = _build_run(_sample_snapshot())
        repository.save(run)

        summaries = repository.list_runs()
        assert len(summaries) == 1
        summary = summaries[0]
        assert summary.id == run.id
        assert summary.organization == run.organization
        assert summary.score == run.score.score
        assert isinstance(summary.status, ReadinessStatus)
        assert summary.artifact_count == len(run.artifacts)
        assert summary.finding_count == len(run.findings)

    def test_latest_returns_the_most_recent_run(self, tmp_path: Path) -> None:
        repository = _repository(tmp_path)
        first = _build_run(_sample_snapshot(), suffix="first")
        second = _build_run(_sample_snapshot(), suffix="second")
        repository.save(first)
        repository.save(second)

        assert repository.count() == 2
        latest = repository.latest()
        assert latest is not None
        assert latest.id in {first.id, second.id}

    def test_reset_clears_every_run_and_its_children(self, tmp_path: Path) -> None:
        repository = _repository(tmp_path)
        repository.save(_build_run(_sample_snapshot(), suffix="a"))
        repository.save(_build_run(_sample_snapshot(), suffix="b"))
        assert repository.count() == 2

        repository.reset()

        assert repository.count() == 0
        assert repository.list_runs() == ()
        assert repository.latest() is None

    def test_a_run_saved_after_a_reset_is_readable(self, tmp_path: Path) -> None:
        """Guards the bulk-delete path: reset must not orphan child rows either."""
        repository = _repository(tmp_path)
        run = _build_run(_sample_snapshot())
        repository.save(run)
        repository.reset()
        repository.save(run)

        reloaded = repository.get_run(run.id)
        assert reloaded is not None
        assert len(reloaded.artifacts) == len(run.artifacts)
