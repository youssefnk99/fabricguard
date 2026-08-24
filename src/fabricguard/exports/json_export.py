"""Deterministic JSON export of a complete audit run.

The export is the domain model itself, JSON-encoded: every artifact, match group,
finding, its evidence and the full score breakdown, plus the product and rule
catalog versions so a historical export can always be read against the rules
that produced it. Keys are sorted so that scanning an unchanged tenant twice
produces byte-identical output, which is what ``tests/test_exports.py`` checks.
"""

from __future__ import annotations

import json
from pathlib import Path

from fabricguard.domain.models import AuditRun

__all__ = ["run_to_json", "write_json"]


def run_to_json(run: AuditRun) -> str:
    """Render ``run`` as a pretty-printed, deterministically ordered JSON document."""
    payload = run.model_dump(mode="json")
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_json(run: AuditRun, path: Path) -> Path:
    """Write the JSON export to ``path`` and return it, for convenience in the UI."""
    path.write_text(run_to_json(run), encoding="utf-8")
    return path
