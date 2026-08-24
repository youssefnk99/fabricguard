"""Finding Detail: evidence, identifiers, environments and the recommended action."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from fabricguard.domain.enums import Severity
from fabricguard.domain.models import AuditRun, Finding
from fabricguard.ui._shared import (
    SELECTED_FINDING_KEY,
    confidence_text,
    environments_text,
    severity_badge,
)

__all__ = ["render"]

_SEVERITY_CALLOUT = {
    Severity.CRITICAL: st.error,
    Severity.HIGH: st.warning,
    Severity.MEDIUM: st.warning,
    Severity.LOW: st.info,
}


def render(run: AuditRun) -> None:
    st.header("Finding Detail")

    if not run.findings:
        st.write("No finding was raised against this snapshot. Nothing to inspect here.")
        return

    findings = sorted(run.findings, key=lambda f: f.sort_key)
    labels = {_label(f): f for f in findings}

    pending_jump = st.session_state.get(SELECTED_FINDING_KEY)
    default_index = 0
    for index, finding in enumerate(findings):
        if finding.id == pending_jump:
            default_index = index
            break

    # The widget key changes with the pending jump target so a deep link from
    # another screen always wins, while a manual re-selection in between two
    # jumps is preserved (Streamlit remembers state per key, not per index).
    widget_key = f"finding-detail-select-{pending_jump}"
    chosen_label = st.selectbox("Finding", list(labels), index=default_index, key=widget_key)
    _detail(labels[chosen_label])


def _label(finding: Finding) -> str:
    return (
        f"{finding.rule_id} | {finding.severity.value.upper()} | {finding.title} "
        f"({', '.join(finding.environment_ids)})"
    )


def _detail(finding: Finding) -> None:
    st.markdown(f"### {finding.title}")
    st.markdown(severity_badge(finding.severity), unsafe_allow_html=True)

    col_a, col_b, col_c, col_d = st.columns(4)
    col_a.metric("Rule", finding.rule_id)
    col_b.metric("Rule version", finding.rule_version)
    col_c.metric("Match confidence", confidence_text(finding.match_confidence))
    col_d.metric("Penalty applied", f"{finding.penalty} / {finding.base_penalty}")

    st.write(f"**Environments:** {environments_text(finding.environment_ids)}")
    st.write(f"**Artifacts:** {', '.join(finding.artifact_ids)}")
    if finding.group_id:
        st.caption(f"Match group: `{finding.group_id}`")
    st.caption(f"Finding id: `{finding.id}`")

    callout = _SEVERITY_CALLOUT[finding.severity]
    callout(f"**Why this matters:** {finding.reason}")
    st.success(f"**Recommended action:** {finding.recommended_action}")

    if finding.suppresses:
        st.caption("Suppresses for the same root cause: " + ", ".join(finding.suppresses))

    st.markdown("**Evidence**")
    st.dataframe(
        pd.DataFrame(
            [{"Key": key, "Value": value} for key, value in sorted(finding.evidence.items())]
        ),
        hide_index=True,
        use_container_width=True,
    )
