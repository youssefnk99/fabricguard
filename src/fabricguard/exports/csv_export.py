"""Deterministic CSV exports of an audit run: findings and the score breakdown.

Findings carry different evidence keys per rule (a definition-hash mismatch and a
missing dependency have nothing in common to put in fixed columns), so evidence
is serialised into one JSON-text column rather than pivoted - lossless, and still
one row per finding for a spreadsheet filter or pivot table.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from fabricguard.domain.models import AuditRun, Finding, PenaltyLine

__all__ = [
    "findings_dataframe",
    "findings_to_csv",
    "score_breakdown_dataframe",
    "score_breakdown_to_csv",
    "write_findings_csv",
    "write_score_breakdown_csv",
]

_FINDINGS_COLUMNS = [
    "finding_id",
    "rule_id",
    "rule_version",
    "severity",
    "title",
    "artifact_ids",
    "environment_ids",
    "group_id",
    "match_confidence",
    "base_penalty",
    "penalty",
    "reason",
    "recommended_action",
    "suppresses",
    "evidence",
]

_SCORE_COLUMNS = [
    "rule_id",
    "severity",
    "finding_count",
    "raw_penalty",
    "cap",
    "applied_penalty",
    "capped",
    "note",
]


def _finding_row(finding: Finding) -> dict[str, object]:
    return {
        "finding_id": finding.id,
        "rule_id": finding.rule_id,
        "rule_version": finding.rule_version,
        "severity": finding.severity.value,
        "title": finding.title,
        "artifact_ids": "; ".join(finding.artifact_ids),
        "environment_ids": "; ".join(finding.environment_ids),
        "group_id": finding.group_id or "",
        "match_confidence": finding.match_confidence,
        "base_penalty": finding.base_penalty,
        "penalty": finding.penalty,
        "reason": finding.reason,
        "recommended_action": finding.recommended_action,
        "suppresses": "; ".join(finding.suppresses),
        "evidence": json.dumps(dict(sorted(finding.evidence.items())), sort_keys=True),
    }


def _score_row(line: PenaltyLine) -> dict[str, object]:
    return {
        "rule_id": line.rule_id,
        "severity": line.severity.value,
        "finding_count": line.finding_count,
        "raw_penalty": line.raw_penalty,
        "cap": line.cap,
        "applied_penalty": line.applied_penalty,
        "capped": line.capped,
        "note": line.note,
    }


def findings_dataframe(run: AuditRun) -> pd.DataFrame:
    """One row per finding, in the run's stable severity/rule/id order."""
    findings = sorted(run.findings, key=lambda f: f.sort_key)
    rows = [_finding_row(finding) for finding in findings]
    return pd.DataFrame(rows, columns=_FINDINGS_COLUMNS)


def score_breakdown_dataframe(run: AuditRun) -> pd.DataFrame:
    """One row per rule that contributed a penalty, in rule-id order."""
    lines = sorted(run.score.penalty_lines, key=lambda line: line.rule_id)
    rows = [_score_row(line) for line in lines]
    return pd.DataFrame(rows, columns=_SCORE_COLUMNS)


def findings_to_csv(run: AuditRun) -> str:
    """Render the findings table as CSV text with a Unix line terminator."""
    return findings_dataframe(run).to_csv(index=False, lineterminator="\n")


def score_breakdown_to_csv(run: AuditRun) -> str:
    """Render the score breakdown table as CSV text with a Unix line terminator."""
    return score_breakdown_dataframe(run).to_csv(index=False, lineterminator="\n")


def write_findings_csv(run: AuditRun, path: Path) -> Path:
    """Write the findings CSV to ``path`` and return it, for convenience in the UI."""
    path.write_text(findings_to_csv(run), encoding="utf-8")
    return path


def write_score_breakdown_csv(run: AuditRun, path: Path) -> Path:
    """Write the score breakdown CSV to ``path`` and return it, for convenience in the UI."""
    path.write_text(score_breakdown_to_csv(run), encoding="utf-8")
    return path
