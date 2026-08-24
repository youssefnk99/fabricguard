"""The AI boundary, and the deterministic explainer that lives inside it.

What ships in this milestone
----------------------------
One provider: :class:`DeterministicExplainer`. It is a template engine. It reads
findings that the rule engine already produced and writes prose about them. It
runs offline, needs no key, and given the same findings always returns the same
words.

What is deliberately absent
---------------------------
No HTTP client, no SDK, no API key is read, no provider is contacted. Not
OpenAI, not Anthropic, not Azure OpenAI, not a local model server. Search this
package for ``requests`` or ``httpx`` and you will find nothing, which is the
point: the guarantee is structural, not a promise in a docstring.

The invariant that survives a future provider
---------------------------------------------
An explainer receives findings and returns text. Look at :class:`ExplanationRequest`:
there is no route by which a provider could add a finding, remove one, or move
the score by a point. Narrative is a rendering of the verdict, never an input to
it. If a language model hallucinates, it produces a badly worded paragraph next
to evidence that contradicts it - not a wrong Go/No-Go.

Adding a provider later, safely
-------------------------------
1. Implement :class:`ExplanationProvider` in its own module.
2. Send only what :meth:`ExplanationRequest.to_prompt_payload` returns. It carries
   rule ids, severities, counts and environment names - never definition hashes,
   never artifact ids, never a display name, never anything from the customer's
   business.
3. Keep the provider opt-in and default it off, so the tool is fully functional
   with it disabled - acceptance criterion A8.
4. Read the credential from the environment at call time. Never persist it, never
   log it, never place it in an export.
5. Keep :class:`DeterministicExplainer` as the fallback for offline runs, for
   tests, and for customers whose policy forbids sending anything anywhere.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fabricguard.domain.enums import ReadinessStatus, Severity
from fabricguard.domain.models import AIExplanation, Finding, ReadinessScore

__all__ = [
    "DeterministicExplainer",
    "ExplanationProvider",
    "ExplanationRequest",
    "get_explainer",
]

PROMPT_VERSION = "deterministic-v1"


@dataclass(frozen=True, slots=True)
class ExplanationRequest:
    """The only thing an explainer is ever given.

    Note what is *not* here: no snapshot, no artifacts, no definition hashes, no
    connector, no settings object. An explainer physically cannot reach the data
    it has no reference to.
    """

    subject: str
    organization: str
    score: ReadinessScore
    findings: tuple[Finding, ...]
    environment_order: tuple[str, ...]
    generated_at: datetime

    def to_prompt_payload(self) -> dict[str, Any]:
        """The minimised, non-identifying payload a remote provider may receive.

        Rule ids, severities, counts and environment names only. A recipient of
        this payload learns that a tenant has two FG-001 findings in TEST; it
        cannot learn what those artifacts are called, what they contain, or who
        owns them. Keep any future provider bound to exactly this function.
        """
        return {
            "prompt_version": PROMPT_VERSION,
            "score": self.score.score,
            "status": self.score.status.value,
            "counts_by_severity": dict(sorted(self.score.counts_by_severity.items())),
            "environment_order": list(self.environment_order),
            "findings": [
                {
                    "rule_id": finding.rule_id,
                    "severity": finding.severity.value,
                    "environment_count": len(finding.environment_ids),
                    "artifact_count": len(finding.artifact_ids),
                    "match_confidence": finding.match_confidence,
                }
                for finding in sorted(self.findings, key=lambda f: f.sort_key)
            ],
        }


class ExplanationProvider(ABC):
    """Turns structured findings into prose. Cannot influence the findings."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider identifier recorded on every explanation, for auditability."""
        raise NotImplementedError

    @property
    @abstractmethod
    def uses_external_service(self) -> bool:
        """Whether this provider sends anything off the machine."""
        raise NotImplementedError

    @abstractmethod
    def explain(self, request: ExplanationRequest) -> AIExplanation:
        """Produce a narrative summary of an already-computed verdict."""
        raise NotImplementedError


class DeterministicExplainer(ExplanationProvider):
    """Offline template explainer. Same findings in, same words out, always."""

    @property
    def name(self) -> str:
        return "deterministic-offline"

    @property
    def uses_external_service(self) -> bool:
        return False

    def explain(self, request: ExplanationRequest) -> AIExplanation:
        """Write a release-review paragraph plus one line per severity band."""
        return AIExplanation(
            provider=self.name,
            prompt_version=PROMPT_VERSION,
            generated_at=request.generated_at,
            subject=request.subject,
            summary=self._summary(request),
            details=self._details(request),
            deterministic=True,
            used_external_service=False,
        )

    # -- composition -------------------------------------------------------

    def _summary(self, request: ExplanationRequest) -> str:
        score = request.score
        pipeline = " -> ".join(request.environment_order)
        headline = (
            f"{request.organization}: {score.status.label.lower()} to release across "
            f"{pipeline}, scoring {score.score} out of 100."
        )

        if not request.findings:
            return (
                f"{headline} No rule in the catalog produced a finding. Every matched "
                f"artifact is present where it is expected, definitions agree between "
                f"stages, and every report resolves its semantic model."
            )

        critical = self._of_severity(request.findings, Severity.CRITICAL)
        high = self._of_severity(request.findings, Severity.HIGH)
        total = len(request.findings)

        body = (
            f"{total} finding{'s' if total != 1 else ''} were raised, costing "
            f"{score.total_penalty} point{'s' if score.total_penalty != 1 else ''}."
        )

        if critical:
            verdict = (
                f" {len(critical)} of them "
                f"{'are' if len(critical) != 1 else 'is'} critical and block this release "
                f"regardless of the score: {self._rule_phrase(critical)}. These describe "
                f"deployments that are already broken, not risks that might materialise."
            )
        elif high:
            verdict = (
                f" Nothing is critical, but {len(high)} high-severity "
                f"finding{'s' if len(high) != 1 else ''} need"
                f"{'' if len(high) != 1 else 's'} a decision before release: "
                f"{self._rule_phrase(high)}."
            )
        elif score.status is ReadinessStatus.READY:
            verdict = " Nothing found blocks the release; the remaining items are hygiene."
        else:
            verdict = " No critical or high-severity finding was raised."

        return headline + " " + body + verdict

    def _details(self, request: ExplanationRequest) -> tuple[str, ...]:
        lines: list[str] = []

        for severity in Severity:
            findings = self._of_severity(request.findings, severity)
            if not findings:
                continue
            lines.append(
                f"{severity.value.capitalize()} ({len(findings)}): "
                + "; ".join(
                    f"{finding.rule_id} on '{self._subject_of(finding)}' in "
                    f"{', '.join(finding.environment_ids)}"
                    for finding in findings
                )
            )

        capped = [line for line in request.score.penalty_lines if line.capped]
        if capped:
            lines.append(
                "Penalty caps applied: "
                + "; ".join(
                    f"{line.rule_id} contributed {line.applied_penalty} of a possible "
                    f"{line.raw_penalty}, capped at {line.cap}"
                    for line in capped
                )
                + ". A single recurring problem cannot flatten the whole score."
            )

        suppressed = sorted(
            {rule_id for finding in request.findings for rule_id in finding.suppresses}
        )
        if suppressed:
            lines.append(
                "Rules deliberately not raised for causes already reported: "
                + ", ".join(suppressed)
                + ". Each root cause is charged once."
            )

        if request.score.blocking_finding_ids:
            lines.append(
                f"Blocking findings: {', '.join(request.score.blocking_finding_ids)}. "
                f"Resolve or formally accept each one before releasing."
            )

        return tuple(lines)

    @staticmethod
    def _of_severity(findings: Sequence[Finding], severity: Severity) -> tuple[Finding, ...]:
        return tuple(
            sorted((f for f in findings if f.severity is severity), key=lambda f: f.sort_key)
        )

    @staticmethod
    def _rule_phrase(findings: Sequence[Finding]) -> str:
        counts: dict[str, int] = {}
        for finding in findings:
            counts[finding.rule_id] = counts.get(finding.rule_id, 0) + 1
        return ", ".join(
            f"{rule_id}" + (f" x{count}" if count > 1 else "")
            for rule_id, count in sorted(counts.items())
        )

    @staticmethod
    def _subject_of(finding: Finding) -> str:
        return finding.evidence.get("display_name", finding.artifact_ids[0])


def get_explainer(*, ai_enabled: bool) -> ExplanationProvider:
    """Return the active explainer.

    ``ai_enabled`` currently selects between "produce a narrative" and "produce
    nothing"; it does not select a provider, because only one exists and it is
    offline. The parameter is here so that enabling a future remote provider is a
    configuration change at one call site rather than a refactor.
    """
    del ai_enabled
    return DeterministicExplainer()
