"""Tests for deterministic JSON/CSV export and the printable HTML report."""

from __future__ import annotations

import io
import json

import pandas as pd

from fabricguard import PRODUCT_VERSION, RULE_CATALOG_VERSION
from fabricguard.domain.enums import ArtifactType
from fabricguard.domain.models import AuditRun, TenantSnapshot, stable_id
from fabricguard.exports.csv_export import findings_to_csv, score_breakdown_to_csv
from fabricguard.exports.html_export import run_to_html
from fabricguard.exports.json_export import run_to_json
from fabricguard.matching.matcher import Matcher
from fabricguard.rules.engine import evaluate_rules
from fabricguard.scoring.readiness import calculate_readiness

from .factories import artifact, snapshot

EXPECTED_ENVIRONMENTS = ("DEV", "TEST", "PROD")

DANGEROUS_NAME = 'Legacy Report <script>alert(1)</script> & "Co"'


def _build_run(snap: TenantSnapshot) -> AuditRun:
    groups = Matcher().match(snap)
    findings = evaluate_rules(
        snap, groups, expected_environments=EXPECTED_ENVIRONMENTS, stale_deployment_days=180
    )
    score = calculate_readiness(findings)
    return AuditRun(
        id=stable_id("RUN", snap.organization, [f.id for f in findings]),
        started_at=snap.reference_date,
        completed_at=snap.reference_date,
        mode=snap.mode,
        organization=snap.organization,
        product_version=PRODUCT_VERSION,
        rule_catalog_version=RULE_CATALOG_VERSION,
        environment_order=EXPECTED_ENVIRONMENTS,
        reference_date=snap.reference_date,
        artifacts=snap.artifacts,
        match_groups=groups,
        findings=findings,
        score=score,
        explanation=None,
    )


def _sample_run() -> AuditRun:
    artifacts = [
        artifact("dev-1", "Vendor Report", environment_id="DEV", logical_id="lg-vendor"),
        artifact("test-1", "Vendor Report", environment_id="TEST", logical_id="lg-vendor"),
        artifact("dev-2", DANGEROUS_NAME, environment_id="DEV"),
    ]
    return _build_run(snapshot(artifacts, organization="Northstar Analytics"))


class TestJsonExport:
    def test_is_valid_json_with_the_expected_top_level_shape(self) -> None:
        run = _sample_run()
        payload = json.loads(run_to_json(run))

        assert payload["product_version"] == PRODUCT_VERSION
        assert payload["rule_catalog_version"] == RULE_CATALOG_VERSION
        assert payload["organization"] == "Northstar Analytics"
        assert payload["environment_order"] == list(EXPECTED_ENVIRONMENTS)
        assert len(payload["findings"]) == len(run.findings)
        assert "score" in payload and "penalty_lines" in payload["score"]
        assert len(payload["artifacts"]) == 3

    def test_two_exports_of_the_same_run_are_byte_identical(self) -> None:
        run = _sample_run()
        assert run_to_json(run) == run_to_json(run)

    def test_exporting_two_equivalent_runs_is_byte_identical(self) -> None:
        first = _sample_run()
        second = _sample_run()
        assert run_to_json(first) == run_to_json(second)


class TestCsvExport:
    def test_findings_csv_has_one_row_per_finding(self) -> None:
        run = _sample_run()
        text = findings_to_csv(run)
        frame = pd.read_csv(io.StringIO(text))
        assert len(frame) == len(run.findings)
        assert list(frame.columns)[:3] == ["finding_id", "rule_id", "rule_version"]

    def test_findings_csv_is_deterministic(self) -> None:
        run = _sample_run()
        assert findings_to_csv(run) == findings_to_csv(run)

    def test_score_breakdown_csv_has_one_row_per_rule(self) -> None:
        run = _sample_run()
        text = score_breakdown_to_csv(run)
        frame = pd.read_csv(io.StringIO(text))
        assert len(frame) == len(run.score.penalty_lines)

    def test_evidence_column_is_lossless_json(self) -> None:
        run = _sample_run()
        frame = pd.read_csv(io.StringIO(findings_to_csv(run)))
        for raw_evidence, finding in zip(
            frame["evidence"], sorted(run.findings, key=lambda f: f.sort_key), strict=True
        ):
            assert json.loads(raw_evidence) == finding.evidence


class TestHtmlExport:
    def test_contains_the_audit_summary_and_every_finding(self) -> None:
        run = _sample_run()
        html = run_to_html(run)

        assert html.startswith("<!doctype html>")
        assert html.rstrip().endswith("</html>")
        assert "Northstar Analytics" in html
        assert f"{run.score.score}/100" in html
        assert run.score.status.label in html
        for finding in run.findings:
            assert finding.rule_id in html
            assert finding.id in html

    def test_untrusted_names_are_escaped_not_executed(self) -> None:
        run = _sample_run()
        html = run_to_html(run)

        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_two_exports_of_the_same_run_are_byte_identical(self) -> None:
        run = _sample_run()
        assert run_to_html(run) == run_to_html(run)

    def test_a_run_with_no_findings_still_renders(self) -> None:
        artifacts = [
            artifact(
                "sem-1",
                "Clean Model",
                environment_id="DEV",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-clean",
            ),
            artifact(
                "sem-2",
                "Clean Model",
                environment_id="TEST",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-clean",
            ),
            artifact(
                "sem-3",
                "Clean Model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
                logical_id="lg-clean",
            ),
        ]
        run = _build_run(snapshot(artifacts))
        html = run_to_html(run)
        assert "No finding was raised" in html
