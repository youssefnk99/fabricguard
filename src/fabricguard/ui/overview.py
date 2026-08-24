"""Overview screen: score, counts by severity, and environment coverage."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from fabricguard.domain.enums import Severity
from fabricguard.domain.models import AuditRun
from fabricguard.ui._shared import goto_finding, severity_badge, status_badge

__all__ = ["render"]

_SEVERITY_ORDER = [s.value for s in Severity]
_SEVERITY_COLOR_MAP = {
    Severity.CRITICAL.value: "#a4262c",
    Severity.HIGH.value: "#c26a00",
    Severity.MEDIUM.value: "#8a7a00",
    Severity.LOW.value: "#5b6472",
}


def render(run: AuditRun) -> None:
    st.header("Overview")
    st.caption(
        f"{run.organization} - {run.mode.value} scan - "
        f"reference date {run.reference_date.date().isoformat()}"
    )

    _score_row(run)
    st.divider()
    _severity_chart(run)
    st.divider()
    _coverage_table(run)
    st.divider()
    _top_findings(run)


def _score_row(run: AuditRun) -> None:
    score = run.score
    left, right = st.columns([1, 2])
    with left:
        st.metric("Readiness score", f"{score.score}/100")
        st.markdown(status_badge(score.status), unsafe_allow_html=True)
    with right:
        st.markdown("**Why**")
        st.write(score.explanation)

    counts = score.counts_by_severity
    columns = st.columns(4)
    for column, severity in zip(columns, Severity, strict=True):
        with column:
            st.metric(severity.value.capitalize(), counts.get(severity.value, 0))


def _severity_chart(run: AuditRun) -> None:
    counts = run.score.counts_by_severity
    total = sum(counts.values())
    st.subheader("Findings by severity")
    if total == 0:
        st.write("No finding was raised against this snapshot.")
        return

    frame = pd.DataFrame(
        {
            "severity": [s for s in _SEVERITY_ORDER if counts.get(s, 0) > 0],
            "count": [counts[s] for s in _SEVERITY_ORDER if counts.get(s, 0) > 0],
        }
    )
    fig = px.bar(
        frame,
        x="count",
        y="severity",
        orientation="h",
        color="severity",
        color_discrete_map=_SEVERITY_COLOR_MAP,
        category_orders={"severity": _SEVERITY_ORDER},
    )
    fig.update_layout(
        showlegend=False,
        height=220,
        margin={"l": 0, "r": 0, "t": 10, "b": 0},
        yaxis_title=None,
        xaxis_title="Findings",
    )
    st.plotly_chart(fig, use_container_width=True)


def _coverage_table(run: AuditRun) -> None:
    st.subheader("Environment coverage")
    rows = []
    for environment_id in run.environment_order:
        artifact_count = sum(1 for a in run.artifacts if a.environment_id == environment_id)
        complete_groups = sum(
            1
            for group in run.match_groups
            if environment_id in group.environment_ids and group.status.value == "complete"
        )
        rows.append(
            {
                "Environment": environment_id,
                "Artifacts observed": artifact_count,
                "Complete match groups touching it": complete_groups,
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)


def _top_findings(run: AuditRun) -> None:
    st.subheader("Critical and high-severity findings")
    urgent = [f for f in run.findings if f.severity in (Severity.CRITICAL, Severity.HIGH)]
    urgent = sorted(urgent, key=lambda f: f.sort_key)
    if not urgent:
        st.write("None. The remaining findings, if any, are medium or low severity.")
        return

    for finding in urgent:
        col_text, col_button = st.columns([5, 1])
        with col_text:
            st.markdown(
                f"{severity_badge(finding.severity)} **{finding.rule_id}** - {finding.title} "
                f"({', '.join(finding.environment_ids)})",
                unsafe_allow_html=True,
            )
        with col_button:
            if st.button("View", key=f"overview-view-{finding.id}"):
                goto_finding(finding.id)
                st.rerun()
