"""Runs the rule catalog over a matched snapshot.

The engine is deliberately thin. It owns no detection logic of its own; it
orders the rules, hands each one an identical read-only context, de-duplicates
the result by finding id and returns a stable ordering. Anything smarter than
that belongs in a rule, where it can be tested in isolation.
"""

from __future__ import annotations

from collections.abc import Sequence

from fabricguard.domain.models import ArtifactMatchGroup, Finding, TenantSnapshot
from fabricguard.rules.base import Rule, RuleContext
from fabricguard.rules.catalog import ALL_RULES

__all__ = ["RuleEngine", "evaluate_rules"]


class RuleEngine:
    """Applies a rule catalog to a matched snapshot."""

    def __init__(self, rules: Sequence[Rule] | None = None) -> None:
        self._rules: tuple[Rule, ...] = tuple(rules) if rules is not None else ALL_RULES

    @property
    def rules(self) -> tuple[Rule, ...]:
        """The rules this engine will run, in catalog order."""
        return self._rules

    def evaluate(
        self,
        snapshot: TenantSnapshot,
        groups: Sequence[ArtifactMatchGroup],
        *,
        expected_environments: Sequence[str],
        stale_deployment_days: int,
    ) -> tuple[Finding, ...]:
        """Produce every finding for this snapshot, ordered and de-duplicated.

        De-duplication is by finding id, which is a pure function of the business
        key (rule, artifacts, environments). Two rules cannot therefore charge the
        score twice for a single identical observation, and a rule that yields the
        same finding twice is harmless.
        """
        context = RuleContext(
            snapshot=snapshot,
            groups=tuple(groups),
            expected_environments=tuple(expected_environments),
            stale_deployment_days=stale_deployment_days,
        )

        seen: dict[str, Finding] = {}
        for rule in self._rules:
            for finding in rule.evaluate(context):
                seen.setdefault(finding.id, finding)

        return tuple(sorted(seen.values(), key=lambda f: f.sort_key))


def evaluate_rules(
    snapshot: TenantSnapshot,
    groups: Sequence[ArtifactMatchGroup],
    *,
    expected_environments: Sequence[str],
    stale_deployment_days: int,
    rules: Sequence[Rule] | None = None,
) -> tuple[Finding, ...]:
    """Convenience wrapper around :class:`RuleEngine` for one-shot use."""
    return RuleEngine(rules).evaluate(
        snapshot,
        groups,
        expected_environments=expected_environments,
        stale_deployment_days=stale_deployment_days,
    )
