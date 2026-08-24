"""Release-readiness scoring.

The score starts at 100 and every finding subtracts from it. Three safeguards
stop that arithmetic from being gamed or from becoming meaningless:

**Per-rule caps.** A rule can never remove more than its declared ``max_penalty``
from the score, no matter how many findings it raises. Without a cap, a tenant
with forty artifacts missing from TEST would score zero and a tenant with four
would also score zero, and the number would stop discriminating between them.
Whenever a cap bites, the breakdown says so and shows the uncapped total.

**De-duplication by identity.** Findings are keyed by a stable id derived from
their business key, so the same observation reported twice costs once. Overlaps
between rules are handled upstream by the precedence table in
``rules/catalog.py``, and the suppressed rules are named on the finding.

**Criticals block regardless of the number.** A run holding a single critical
finding is Not ready even at 95/100. The score measures accumulated risk; a
critical finding is a fact about a broken deployment, and no amount of health
elsewhere makes it acceptable. The two are reported separately and never allowed
to cancel out.
"""

from __future__ import annotations

from collections.abc import Sequence

from fabricguard.domain.enums import ReadinessStatus, Severity
from fabricguard.domain.models import Finding, PenaltyLine, ReadinessScore
from fabricguard.rules.base import Rule
from fabricguard.rules.catalog import ALL_RULES

__all__ = [
    "BASE_SCORE",
    "READY_THRESHOLD",
    "REVIEW_THRESHOLD",
    "calculate_readiness",
    "status_for",
]

BASE_SCORE = 100

#: At or above this score, and with no critical finding, a release is Ready.
READY_THRESHOLD = 90

#: At or above this score, and with no critical finding, a release needs review.
REVIEW_THRESHOLD = 70


def status_for(score: int, *, has_critical: bool) -> ReadinessStatus:
    """Map a score and the presence of criticals onto a release verdict."""
    if has_critical:
        return ReadinessStatus.NOT_READY
    if score >= READY_THRESHOLD:
        return ReadinessStatus.READY
    if score >= REVIEW_THRESHOLD:
        return ReadinessStatus.REVIEW_REQUIRED
    return ReadinessStatus.NOT_READY


def calculate_readiness(
    findings: Sequence[Finding], rules: Sequence[Rule] | None = None
) -> ReadinessScore:
    """Turn findings into a score, a verdict and the arithmetic behind both."""
    catalog = {rule.rule_id: rule for rule in (rules if rules is not None else ALL_RULES)}
    unique = _deduplicate(findings)

    lines = _penalty_lines(unique, catalog)
    total_penalty = sum(line.applied_penalty for line in lines)
    score = max(0, min(BASE_SCORE, BASE_SCORE - total_penalty))

    blockers = tuple(sorted(finding.id for finding in unique if finding.severity.is_blocking))
    status = status_for(score, has_critical=bool(blockers))
    counts = _counts_by_severity(unique)

    return ReadinessScore(
        base_score=BASE_SCORE,
        penalty_lines=lines,
        total_penalty=total_penalty,
        score=score,
        status=status,
        blocking_finding_ids=blockers,
        counts_by_severity=counts,
        explanation=_explain(score, status, total_penalty, lines, blockers, counts),
    )


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _deduplicate(findings: Sequence[Finding]) -> tuple[Finding, ...]:
    """Keep one finding per stable id, in deterministic order."""
    unique: dict[str, Finding] = {}
    for finding in findings:
        unique.setdefault(finding.id, finding)
    return tuple(sorted(unique.values(), key=lambda f: f.sort_key))


def _penalty_lines(
    findings: Sequence[Finding], catalog: dict[str, Rule]
) -> tuple[PenaltyLine, ...]:
    """One line per rule that produced at least one finding."""
    grouped: dict[str, list[Finding]] = {}
    for finding in findings:
        grouped.setdefault(finding.rule_id, []).append(finding)

    lines: list[PenaltyLine] = []
    for rule_id in sorted(grouped):
        rule_findings = grouped[rule_id]
        severity = rule_findings[0].severity
        raw = sum(finding.penalty for finding in rule_findings)

        rule = catalog.get(rule_id)
        cap = rule.max_penalty if rule is not None else raw
        applied = min(raw, cap)
        capped = raw > cap

        note = ""
        if capped:
            note = (
                f"{len(rule_findings)} findings would have cost {raw} points; the rule is "
                f"capped at {cap} so one recurring problem cannot flatten the score."
            )
        elif rule is None:
            note = "Rule not present in the active catalog; penalty applied uncapped."

        lines.append(
            PenaltyLine(
                rule_id=rule_id,
                severity=severity,
                finding_count=len(rule_findings),
                raw_penalty=raw,
                cap=cap,
                applied_penalty=applied,
                capped=capped,
                note=note,
            )
        )
    return tuple(lines)


def _counts_by_severity(findings: Sequence[Finding]) -> dict[str, int]:
    """Finding count per severity, always listing all four levels."""
    counts = {severity.value: 0 for severity in Severity}
    for finding in findings:
        counts[finding.severity.value] += 1
    return counts


def _explain(
    score: int,
    status: ReadinessStatus,
    total_penalty: int,
    lines: Sequence[PenaltyLine],
    blockers: Sequence[str],
    counts: dict[str, int],
) -> str:
    """Plain-language justification of the verdict, safe to paste into a review."""
    if not lines:
        return (
            f"Score {score}/100 - {status.label}. No rule in the catalog produced a finding: "
            f"every matched artifact is present where it is expected, definitions agree "
            f"across environments, and dependencies resolve."
        )

    parts: list[str] = [
        f"Score {score}/100 - {status.label}. Starting from {BASE_SCORE}, "
        f"{total_penalty} point{'s' if total_penalty != 1 else ''} were deducted across "
        f"{len(lines)} rule{'s' if len(lines) != 1 else ''}."
    ]

    if blockers:
        critical_count = counts.get(Severity.CRITICAL.value, 0)
        parts.append(
            f"{critical_count} critical finding{'s' if critical_count != 1 else ''} "
            f"block{'' if critical_count != 1 else 's'} this release. A critical finding "
            f"is a No-Go on its own, independently of the numeric score."
        )
    elif status is ReadinessStatus.REVIEW_REQUIRED:
        parts.append(
            f"No critical finding was raised, but the score is below {READY_THRESHOLD}, "
            f"so a reviewer should confirm the remaining items before releasing."
        )
    else:
        parts.append("No critical finding was raised and the score clears the readiness threshold.")

    capped = [line for line in lines if line.capped]
    if capped:
        parts.append(
            "Capped rules: "
            + ", ".join(f"{line.rule_id} ({line.raw_penalty} to {line.cap})" for line in capped)
            + "."
        )

    return " ".join(parts)
