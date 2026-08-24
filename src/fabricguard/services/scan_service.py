"""Orchestrates one complete scan: collect, match, evaluate, score, explain.

This is the only place the five stages are wired together. Each dependency is
injected, so a test can swap the connector for a hand-built snapshot or the rule
set for a single rule without touching Streamlit, SQLite or the filesystem.

Determinism
-----------
A run is reproducible except for its two wall-clock fields, ``started_at`` and
``completed_at``, which record when the scan happened and are excluded from every
equality check. The run *id* is derived from the content of the verdict, not from
the clock, so scanning an unchanged tenant twice yields the same id - which is
also what makes it obvious in the history table that nothing changed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from fabricguard import PRODUCT_VERSION, RULE_CATALOG_VERSION
from fabricguard.config import AppSettings
from fabricguard.connectors.base import Connector
from fabricguard.connectors.mock_connector import MockConnector
from fabricguard.domain.enums import ScanMode
from fabricguard.domain.models import AuditRun, Finding, TenantSnapshot, stable_id
from fabricguard.matching.matcher import Matcher, MatchOptions
from fabricguard.rules.base import Rule
from fabricguard.rules.engine import RuleEngine
from fabricguard.scoring.readiness import calculate_readiness
from fabricguard.services.ai_explainer import (
    ExplanationProvider,
    ExplanationRequest,
    get_explainer,
)

__all__ = ["ScanService", "build_connector", "run_demo_scan"]


def build_connector(settings: AppSettings) -> Connector:
    """Select a connector for the configured mode.

    Only ``demo`` returns a working connector. The other modes construct their
    stub, which raises a clear error on ``collect()``. They are never silently
    replaced by demo data: a caller that asked for a live tenant must not be
    handed synthetic artifacts.
    """
    if settings.mode is ScanMode.DEMO:
        return MockConnector(settings.demo_fixture)

    # Imported lazily so the demo path never even loads the stubs.
    if settings.mode is ScanMode.FABRIC:
        from fabricguard.connectors.fabric_connector import FabricConnector

        return FabricConnector()

    from fabricguard.connectors.azure_devops_connector import AzureDevOpsConnector

    return AzureDevOpsConnector()


@dataclass(frozen=True, slots=True)
class ScanService:
    """Runs scans. Holds no mutable state, so one instance can serve many runs."""

    settings: AppSettings
    connector: Connector
    matcher: Matcher
    engine: RuleEngine
    explainer: ExplanationProvider

    @classmethod
    def create(
        cls,
        settings: AppSettings,
        *,
        connector: Connector | None = None,
        rules: Sequence[Rule] | None = None,
    ) -> ScanService:
        """Build a service with the standard wiring, overridable for tests."""
        return cls(
            settings=settings,
            connector=connector or build_connector(settings),
            matcher=Matcher(
                MatchOptions(
                    environment_order=settings.environment_order,
                    similarity_threshold=settings.similarity_threshold,
                )
            ),
            engine=RuleEngine(rules),
            explainer=get_explainer(ai_enabled=settings.ai_enabled),
        )

    # -- public API --------------------------------------------------------

    def run(self) -> AuditRun:
        """Collect a snapshot from the connector and audit it."""
        started_at = _now()
        snapshot = self.connector.collect()
        return self.audit(snapshot, started_at=started_at)

    def audit(self, snapshot: TenantSnapshot, *, started_at: datetime | None = None) -> AuditRun:
        """Audit an already-collected snapshot.

        Split out from :meth:`run` so tests can feed a hand-built snapshot through
        the exact pipeline the application uses, with no fixture on disk.
        """
        started = started_at or _now()

        groups = self.matcher.match(snapshot)
        findings = self.engine.evaluate(
            snapshot,
            groups,
            expected_environments=self.settings.environment_order,
            stale_deployment_days=self.settings.stale_deployment_days,
        )
        score = calculate_readiness(findings, self.engine.rules)
        completed = _now()

        run_id = _run_id(snapshot, findings, score.score)

        explanation = None
        if self.settings.ai_enabled:
            explanation = self.explainer.explain(
                ExplanationRequest(
                    subject=run_id,
                    organization=snapshot.organization,
                    score=score,
                    findings=findings,
                    environment_order=self.settings.environment_order,
                    generated_at=completed,
                )
            )

        return AuditRun(
            id=run_id,
            started_at=started,
            completed_at=completed,
            mode=snapshot.mode,
            organization=snapshot.organization,
            product_version=PRODUCT_VERSION,
            rule_catalog_version=RULE_CATALOG_VERSION,
            environment_order=self.settings.environment_order,
            reference_date=snapshot.reference_date,
            artifacts=snapshot.artifacts,
            match_groups=groups,
            findings=findings,
            score=score,
            explanation=explanation,
        )


def run_demo_scan(settings: AppSettings) -> AuditRun:
    """One-line entry point used by the UI and by the demo-contract tests."""
    return ScanService.create(settings).run()


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _now() -> datetime:
    """Timezone-aware UTC. The only wall-clock read in the pipeline."""
    return datetime.now(UTC)


def _run_id(snapshot: TenantSnapshot, findings: Sequence[Finding], score: int) -> str:
    """Derive a run id from what the run found, never from when it ran."""
    return stable_id(
        "RUN",
        snapshot.organization,
        snapshot.mode.value,
        snapshot.reference_date.isoformat(),
        str(score),
        [finding.id for finding in findings],
    )
