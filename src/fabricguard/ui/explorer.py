"""Artifact Explorer: a searchable, filterable view of match groups and artifacts."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from fabricguard.domain.models import ArtifactMatchGroup, AuditRun
from fabricguard.ui._shared import environments_text, goto_finding

__all__ = ["render"]

_ALL = "All"


def render(run: AuditRun) -> None:
    st.header("Artifact Explorer")
    tab_groups, tab_artifacts = st.tabs(["Match groups", "Raw artifacts"])
    with tab_groups:
        _render_match_groups(run)
    with tab_artifacts:
        _render_raw_artifacts(run)


def _render_match_groups(run: AuditRun) -> None:
    col_search, col_type, col_status, col_confirm = st.columns([3, 2, 2, 2])
    with col_search:
        search = st.text_input("Search by name", key="explorer-group-search")
    with col_type:
        type_filter = st.selectbox(
            "Artifact type", [_ALL, "report", "semantic_model"], key="explorer-group-type"
        )
    with col_status:
        status_filter = st.selectbox(
            "Status",
            [_ALL, "complete", "partial", "orphan", "ambiguous"],
            key="explorer-group-status",
        )
    with col_confirm:
        confirm_only = st.checkbox("Needs confirmation only", key="explorer-group-confirm")

    groups = list(run.match_groups)
    if search:
        needle = search.casefold()
        groups = [g for g in groups if needle in g.display_name.casefold()]
    if type_filter != _ALL:
        groups = [g for g in groups if g.artifact_type.value == type_filter]
    if status_filter != _ALL:
        groups = [g for g in groups if g.status.value == status_filter]
    if confirm_only:
        groups = [g for g in groups if g.requires_human_confirmation]

    st.caption(f"{len(groups)} of {len(run.match_groups)} match groups shown")
    table = pd.DataFrame(
        [
            {
                "Name": g.display_name,
                "Type": g.artifact_type.value,
                "Environments present": environments_text(g.environment_ids),
                "Confidence": g.confidence,
                "Status": g.status.value,
                "Needs confirmation": g.requires_human_confirmation,
                "Candidates rejected": len(g.rejected_candidates),
            }
            for g in groups
        ]
    )
    st.dataframe(table, hide_index=True, use_container_width=True)

    if not groups:
        return

    labels = {f"{g.display_name} ({g.group_id})": g for g in groups}
    chosen_label = st.selectbox("Inspect a group", list(labels), key="explorer-group-detail")
    if chosen_label:
        _group_detail(run, labels[chosen_label])


def _group_detail(run: AuditRun, group: ArtifactMatchGroup) -> None:
    with st.container(border=True):
        st.markdown(f"**{group.display_name}** - `{group.group_id}`")
        st.write(
            f"Type: {group.artifact_type.value} | Confidence: {group.confidence}% | "
            f"Status: {group.status.value} | "
            f"Needs confirmation: {'yes' if group.requires_human_confirmation else 'no'}"
        )

        st.markdown("**Members by environment**")
        st.json(dict(group.members_by_environment), expanded=False)

        if group.evidence:
            st.markdown("**Matching evidence**")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Kind": e.kind.value,
                            "Left": e.left_artifact_id,
                            "Right": e.right_artifact_id,
                            "Value": e.value or "",
                            "Similarity": f"{e.similarity:.0%}" if e.similarity is not None else "",
                            "Detail": e.detail,
                        }
                        for e in group.evidence
                    ]
                ),
                hide_index=True,
                use_container_width=True,
            )

        if group.rejected_candidates:
            st.markdown("**Rejected candidates**")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Artifact": c.artifact_id,
                            "Similarity": f"{c.similarity:.0%}" if c.similarity is not None else "",
                            "Reason": c.reason,
                        }
                        for c in group.rejected_candidates
                    ]
                ),
                hide_index=True,
                use_container_width=True,
            )

        related = [f for f in run.findings if f.group_id == group.group_id]
        if related:
            st.markdown("**Findings against this group**")
            for finding in sorted(related, key=lambda f: f.sort_key):
                col_text, col_button = st.columns([5, 1])
                with col_text:
                    st.write(f"{finding.rule_id} - {finding.severity.value} - {finding.title}")
                with col_button:
                    if st.button("View", key=f"explorer-view-{finding.id}"):
                        goto_finding(finding.id)
                        st.rerun()


def _render_raw_artifacts(run: AuditRun) -> None:
    col_search, col_env, col_type = st.columns([3, 2, 2])
    with col_search:
        search = st.text_input("Search by name or id", key="explorer-artifact-search")
    with col_env:
        env_filter = st.selectbox(
            "Environment", [_ALL, *run.environment_order], key="explorer-artifact-env"
        )
    with col_type:
        type_filter = st.selectbox(
            "Artifact type", [_ALL, "report", "semantic_model"], key="explorer-artifact-type"
        )

    artifacts = list(run.artifacts)
    if search:
        needle = search.casefold()
        artifacts = [
            a for a in artifacts if needle in a.display_name.casefold() or needle in a.id.casefold()
        ]
    if env_filter != _ALL:
        artifacts = [a for a in artifacts if a.environment_id == env_filter]
    if type_filter != _ALL:
        artifacts = [a for a in artifacts if a.artifact_type.value == type_filter]

    st.caption(f"{len(artifacts)} of {len(run.artifacts)} artifacts shown")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Id": a.id,
                    "Logical id": a.logical_id or "",
                    "Name": a.display_name,
                    "Type": a.artifact_type.value,
                    "Environment": a.environment_id,
                    "Workspace": a.workspace_id,
                    "Definition hash": a.definition_hash or "",
                    "Git path": a.git_path or "",
                    "Last deployed": a.last_deployed_at.date().isoformat()
                    if a.last_deployed_at
                    else "",
                }
                for a in sorted(artifacts, key=lambda a: (a.display_name, a.environment_id))
            ]
        ),
        hide_index=True,
        use_container_width=True,
    )
