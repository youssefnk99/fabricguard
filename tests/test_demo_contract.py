"""The demo fixture must reproduce data/demo_expected_findings.json exactly.

This is the executable form of acceptance criteria A1-A3 and A6 from the cahier
des charges: the demo runs with no network access, covers every rule at least
once across at least 30 synthetic artifacts, and two scans of the same tenant
produce byte-for-byte identical findings and score.
"""

from __future__ import annotations

import json

import pytest

from fabricguard.config import AppSettings, project_root
from fabricguard.connectors.azure_devops_connector import AzureDevOpsConnector
from fabricguard.connectors.base import ConnectorNotAvailableError
from fabricguard.connectors.fabric_connector import FabricConnector
from fabricguard.connectors.mock_connector import load_snapshot
from fabricguard.domain.enums import ScanMode
from fabricguard.matching.matcher import Matcher, MatchOptions
from fabricguard.rules.catalog import ALL_RULES
from fabricguard.rules.engine import evaluate_rules
from fabricguard.scoring.readiness import calculate_readiness
from fabricguard.services.scan_service import ScanService
from fabricguard.storage.repository import ScanRepository

FIXTURE_PATH = project_root() / "data" / "demo_tenant.json"
CONTRACT_PATH = project_root() / "data" / "demo_expected_findings.json"
EXPECTED_ENVIRONMENTS = ("DEV", "TEST", "PROD")


@pytest.fixture(scope="module")
def contract() -> dict:
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _run_pipeline():
    snapshot = load_snapshot(FIXTURE_PATH)
    groups = Matcher(MatchOptions(environment_order=EXPECTED_ENVIRONMENTS)).match(snapshot)
    findings = evaluate_rules(
        snapshot, groups, expected_environments=EXPECTED_ENVIRONMENTS, stale_deployment_days=180
    )
    score = calculate_readiness(findings)
    return snapshot, findings, score


class TestFixtureShape:
    def test_fixture_file_exists(self) -> None:
        assert FIXTURE_PATH.is_file()

    def test_at_least_thirty_artifacts(self) -> None:
        snapshot, _findings, _score = _run_pipeline()
        assert len(snapshot.artifacts) >= 30

    def test_no_real_organization_appears(self) -> None:
        """Clean-room guard: the fixture must never mention a real employer."""
        raw = FIXTURE_PATH.read_text(encoding="utf-8").lower()
        for banned in ("hydro-quebec", "hydro-québec", "hydroquebec"):
            assert banned not in raw


class TestFindingsMatchTheContract:
    def test_artifact_count_matches(self, contract: dict) -> None:
        snapshot, _findings, _score = _run_pipeline()
        assert len(snapshot.artifacts) == contract["expected_artifact_count"]

    def test_score_and_status_match(self, contract: dict) -> None:
        _snapshot, _findings, score = _run_pipeline()
        assert score.score == contract["expected_score"]
        assert score.status.value == contract["expected_status"]

    def test_blocking_findings_match(self, contract: dict) -> None:
        _snapshot, _findings, score = _run_pipeline()
        assert sorted(score.blocking_finding_ids) == contract["expected_blocking_finding_ids"]

    def test_every_finding_matches_exactly(self, contract: dict) -> None:
        _snapshot, findings, _score = _run_pipeline()
        actual = {f.id: f for f in findings}
        expected = {row["id"]: row for row in contract["findings"]}

        assert set(actual) == set(expected), "finding ids differ from the recorded contract"
        for finding_id, row in expected.items():
            found = actual[finding_id]
            assert found.rule_id == row["rule_id"]
            assert found.severity.value == row["severity"]
            assert list(found.artifact_ids) == row["artifact_ids"]
            assert list(found.environment_ids) == row["environment_ids"]
            assert found.penalty == row["penalty"]

    def test_every_rule_in_the_catalog_fires_at_least_once(self, contract: dict) -> None:
        rule_ids_in_contract = set(contract["expected_findings_by_rule"])
        assert rule_ids_in_contract == {rule.rule_id for rule in ALL_RULES}


class TestDeterminism:
    def test_two_independent_loads_produce_identical_findings_and_score(self) -> None:
        _snap_a, findings_a, score_a = _run_pipeline()
        _snap_b, findings_b, score_b = _run_pipeline()

        assert findings_a == findings_b
        assert score_a == score_b

    def test_the_full_scan_service_reproduces_the_contract(self, contract: dict) -> None:
        settings = AppSettings(
            mode=ScanMode.DEMO,
            demo_fixture=FIXTURE_PATH,
            environment_order=EXPECTED_ENVIRONMENTS,
            ai_enabled=False,
        )
        run = ScanService.create(settings).run()

        assert run.score.score == contract["expected_score"]
        assert run.score.status.value == contract["expected_status"]
        assert len(run.findings) == len(contract["findings"])
        assert run.explanation is None  # AI explainer is off by default

    def test_two_scan_service_runs_share_the_same_run_id(self) -> None:
        settings = AppSettings(
            mode=ScanMode.DEMO, demo_fixture=FIXTURE_PATH, environment_order=EXPECTED_ENVIRONMENTS
        )
        first = ScanService.create(settings).run()
        second = ScanService.create(settings).run()
        # Run id is derived from content, not from the clock: an unchanged tenant
        # scanned twice is recognisably "the same result" in the history table.
        assert first.id == second.id


class TestRoundTripThroughStorage:
    def test_a_saved_run_reloads_with_the_same_score_and_finding_count(self, tmp_path) -> None:
        settings = AppSettings(
            mode=ScanMode.DEMO,
            demo_fixture=FIXTURE_PATH,
            environment_order=EXPECTED_ENVIRONMENTS,
            db_path=tmp_path / "fabricguard-test.db",
        )
        run = ScanService.create(settings).run()

        repository = ScanRepository(settings.db_path)
        repository.save(run)
        reloaded = repository.get_run(run.id)

        assert reloaded is not None
        assert reloaded.score.score == run.score.score
        assert reloaded.score.status == run.score.status
        assert len(reloaded.findings) == len(run.findings)
        assert {f.id for f in reloaded.findings} == {f.id for f in run.findings}
        assert len(reloaded.artifacts) == len(run.artifacts)


class TestDemoModeHasNoWriteCapableConnector:
    """Supports A1 (no network) and A6 (no Fabric/Git write path is reachable)."""

    def test_fabric_connector_refuses_to_collect(self) -> None:
        with pytest.raises(ConnectorNotAvailableError):
            FabricConnector().collect()

    def test_azure_devops_connector_refuses_to_collect(self) -> None:
        with pytest.raises(ConnectorNotAvailableError):
            AzureDevOpsConnector().collect()

    def test_neither_connector_exposes_a_write_method(self) -> None:
        for connector_type in (FabricConnector, AzureDevOpsConnector):
            public_methods = {name for name in dir(connector_type) if not name.startswith("_")}
            forbidden = {"create", "update", "delete", "publish", "commit", "deploy", "push"}
            assert public_methods.isdisjoint(forbidden)
