"""Ties a scan to local history: run, persist, list, retrieve, reset.

:class:`~fabricguard.services.scan_service.ScanService` knows how to produce one
:class:`AuditRun`. It has no opinion about SQLite. This module is the only place
that decides a completed run should be saved, which keeps the scoring pipeline
testable without a database and the storage layer testable without Streamlit.
"""

from __future__ import annotations

from dataclasses import dataclass

from fabricguard.config import AppSettings
from fabricguard.domain.models import AuditRun
from fabricguard.services.scan_service import ScanService
from fabricguard.storage.repository import RunSummary, ScanRepository

__all__ = ["AuditService"]


@dataclass(frozen=True, slots=True)
class AuditService:
    """Runs a scan through :class:`ScanService` and records it via :class:`ScanRepository`."""

    scan_service: ScanService
    repository: ScanRepository

    @classmethod
    def create(cls, settings: AppSettings) -> AuditService:
        """Build a service with the standard wiring."""
        return cls(
            scan_service=ScanService.create(settings),
            repository=ScanRepository(settings.db_path),
        )

    def run_and_store(self) -> AuditRun:
        """Execute a scan against the configured connector and persist the result."""
        run = self.scan_service.run()
        self.repository.save(run)
        return run

    def history(self, limit: int = 50) -> tuple[RunSummary, ...]:
        """Most recent runs, newest first."""
        return self.repository.list_runs(limit)

    def get(self, run_id: str) -> AuditRun | None:
        """Load one historical run by id."""
        return self.repository.get_run(run_id)

    def latest(self) -> AuditRun | None:
        """The most recently completed run, if any."""
        return self.repository.latest()

    def reset_history(self) -> None:
        """Delete every stored run, keeping the schema."""
        self.repository.reset()
