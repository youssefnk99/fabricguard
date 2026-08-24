"""Release Readiness: the Go/No-Go verdict, blockers, and every applied penalty."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from fabricguard.domain.models import AuditRun
from fabricguard.rules.catalog import ALL_RULES
from fabricguard.ui._shared import environments_text, goto_finding, status_badge

__all__ = ["render"]


def render(run: AuditRun) -> None:
    st.header("Release Readiness")
    score = run.score

    st.markdown(f"## {score.score}/100 &nbsp; {status_badge(score.status)}", unsafe_allow_html=True)
    st.write(score.explanation)

    st.divider()
    _blockers(run)
    st.divider()
    _penalty_breakdown(run)
    st.divider()
    _rule_catalog_checklist(run)


def _blockers(run: AuditRun) -> None:
    score = run.score
    st.subheader("Blockers")
    if not score.has_blockers:
        st.success("No critical finding. Nothing blocks this release outright.")
        return

    st.error(
        f"{len(score.blocking_finding_ids)} critical finding"
        f"{'s' if len(score.blocking_finding_ids) != 1 else ''} block this release, "
        f"independently of the numeric score."
    )
    blockers = [f for f in run.findings if f.id in score.blocking_finding_ids]
    for finding in sorted(blockers, key=lambda f: f.sort_key):
        col_text, col_button = st.columns([5, 1])
        with col_text:
            st.write(
                f"**{finding.rule_id}** - {finding.title} "
                f"({environments_text(finding.environment_ids)})"
            )
        with col_button:
            if st.button("View", key=f"readiness-blocker-{finding.id}"):
                goto_finding(finding.id)
                st.rerun()


def _penalty_breakdown(run: AuditRun) -> None:
    st.subheader("Score breakdown")
    score = run.score
    st.write(f"Base score: {score.base_score}")

    if not score.penalty_lines:
        st.write("No penalty was applied. Every rule in the catalog is clean.")
        return

    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Rule": line.rule_id,
                    "Severity": line.severity.value,
                    "Findings": line.finding_count,
                    "Raw penalty": line.raw_penalty,
                    "Cap": line.cap,
                    "Applied": line.applied_penalty,
                    "Capped": "yes" if line.capped else "",
                    "Note": line.note,
                }
                for line in sorted(score.penalty_lines, key=lambda ln: ln.rule_id)
            ]
        ),
        hide_index=True,
        use_container_width=True,
    )
    st.write(f"Total penalty: **-{score.total_penalty}** -> Final score: **{score.score}/100**")


def _rule_catalog_checklist(run: AuditRun) -> None:
    st.subheader("Full rule catalog")
    applied = {line.rule_id: line for line in run.score.penalty_lines}
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Rule": rule.rule_id,
                    "Severity": rule.severity.value,
                    "Condition": rule.condition,
                    "Max penalty": rule.max_penalty,
                    "Status": "Triggered" if rule.rule_id in applied else "Clean",
                    "Applied penalty": applied[rule.rule_id].applied_penalty
                    if rule.rule_id in applied
                    else 0,
                }
                for rule in ALL_RULES
            ]
        ),
        hide_index=True,
        use_container_width=True,
    )
