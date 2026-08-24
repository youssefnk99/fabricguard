"""FabricGuard - Streamlit entry point.

Read-only, fully synthetic demonstration. This process makes no network call and
performs no write, publish, delete, commit or deploy operation against Fabric,
Power BI or Git - see docs/clean_room_policy.md.

The four analysis screens live in ``fabricguard.ui``. Configuration and Audit
Export stay here because they are the only screens that touch process-level
concerns - settings, the repository, and file downloads - rather than rendering a
completed run.
"""

from __future__ import annotations

from datetime import datetime

import streamlit as st
import streamlit.components.v1 as components

from fabricguard import PRODUCT_VERSION, RULE_CATALOG_VERSION
from fabricguard.config import AppSettings, load_settings
from fabricguard.connectors.base import ConnectorNotAvailableError
from fabricguard.domain.models import AuditRun
from fabricguard.exports.csv_export import findings_to_csv, score_breakdown_to_csv
from fabricguard.exports.html_export import run_to_html
from fabricguard.exports.json_export import run_to_json
from fabricguard.services.audit_service import AuditService
from fabricguard.ui import explorer, finding_detail, overview, release_readiness
from fabricguard.ui._shared import (
    NAV_AUDIT_EXPORT,
    NAV_CONFIGURATION,
    NAV_EXPLORER,
    NAV_FINDING_DETAIL,
    NAV_KEY,
    NAV_OVERVIEW,
    NAV_RELEASE_READINESS,
    NAV_SCREENS,
    RUN_KEY,
    SERVICE_KEY,
    SETTINGS_KEY,
    apply_pending_nav,
    request_nav,
)

st.set_page_config(page_title="FabricGuard", page_icon="\N{SHIELD}", layout="wide")


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def _settings() -> AppSettings:
    if SETTINGS_KEY not in st.session_state:
        st.session_state[SETTINGS_KEY] = load_settings()
    settings: AppSettings = st.session_state[SETTINGS_KEY]
    return settings


def _service() -> AuditService:
    if SERVICE_KEY not in st.session_state:
        st.session_state[SERVICE_KEY] = AuditService.create(_settings())
    service: AuditService = st.session_state[SERVICE_KEY]
    return service


def _run_scan(settings: AppSettings) -> None:
    """Rebuild the service for possibly-changed settings, scan, and store."""
    st.session_state[SETTINGS_KEY] = settings
    service = AuditService.create(settings)
    st.session_state[SERVICE_KEY] = service

    try:
        with st.spinner("Scanning..."):
            run = service.run_and_store()
    except ConnectorNotAvailableError as exc:
        st.error(str(exc))
        return

    st.session_state[RUN_KEY] = run
    request_nav(NAV_OVERVIEW)
    st.rerun()


# ---------------------------------------------------------------------------
# Screen: Configuration
# ---------------------------------------------------------------------------


def render_configuration() -> None:
    st.header("Configuration")
    st.info(
        "This milestone runs in **Demo mode only**: a local, fully synthetic tenant, "
        "no Microsoft account, no network access. The Fabric and Azure DevOps "
        "connectors are documented interface stubs - see docs/architecture.md."
    )

    settings = _settings()
    service = _service()

    with st.form("configuration-form"):
        col_a, col_b = st.columns(2)
        with col_a:
            st.text_input("Mode", value=settings.mode.value, disabled=True)
        with col_b:
            st.text_input("Demo fixture", value=str(settings.demo_fixture), disabled=True)

        env_order_text = st.text_input(
            "Environment order (comma-separated, in promotion order)",
            value=", ".join(settings.environment_order),
            help="The stages an artifact is expected to reach. FG-003 compares the "
            "last two; FG-001 reports absence from any of them.",
        )
        stale_days = st.number_input(
            "Stale deployment threshold (days)",
            min_value=1,
            max_value=3650,
            value=settings.stale_deployment_days,
            help="Measured from the snapshot's reference date, never from today's "
            "clock, so a stored run keeps the same verdict forever.",
        )
        similarity = st.slider(
            "Similarity threshold for candidate proposals",
            min_value=0.50,
            max_value=1.00,
            value=settings.similarity_threshold,
            step=0.01,
            help="Above this ratio two artifacts are *proposed* as a candidate "
            "match for a human to confirm. Similarity never merges anything.",
        )
        ai_enabled = st.checkbox(
            "Enable the narrative explainer",
            value=settings.ai_enabled,
            help="Deterministic, template-based and fully offline. No external AI "
            "provider is contacted in this milestone, whatever this is set to.",
        )
        submitted = st.form_submit_button("Run scan", type="primary")

    if submitted:
        environment_order = tuple(
            token.strip() for token in env_order_text.split(",") if token.strip()
        )
        if not environment_order:
            st.error("At least one environment is required.")
        elif len(set(environment_order)) != len(environment_order):
            st.error("Environment order contains duplicates.")
        else:
            _run_scan(
                settings.model_copy(
                    update={
                        "environment_order": environment_order,
                        "stale_deployment_days": int(stale_days),
                        "similarity_threshold": float(similarity),
                        "ai_enabled": ai_enabled,
                    }
                )
            )

    st.divider()
    _scan_history(service)
    st.divider()
    _reset_history(service)


def _scan_history(service: AuditService) -> None:
    st.subheader("Recent scans")
    history = service.history(10)
    if not history:
        st.caption("No scan has been stored in the local database yet.")
        return

    for summary in history:
        col_a, col_b, col_c, col_d = st.columns([3, 2, 2, 1])
        col_a.write(f"**{summary.organization}**  \n`{summary.id}`")
        col_b.write(summary.completed_at.isoformat(timespec="seconds"))
        col_c.write(f"{summary.score}/100 - {summary.status.label}")
        if col_d.button("Load", key=f"load-{summary.id}"):
            run = service.get(summary.id)
            if run is not None:
                st.session_state[RUN_KEY] = run
                request_nav(NAV_OVERVIEW)
                st.rerun()


def _reset_history(service: AuditService) -> None:
    with st.expander("Reset local scan history"):
        st.write(
            "Deletes every stored scan from the local SQLite database at "
            f"`{service.repository.db_path}`. The demo fixture on disk is untouched."
        )
        confirmed = st.checkbox("I understand this cannot be undone", key="confirm-reset")
        if st.button("Delete all local scan history", disabled=not confirmed):
            service.reset_history()
            st.session_state.pop(RUN_KEY, None)
            st.success("Local scan history cleared.")
            st.rerun()


# ---------------------------------------------------------------------------
# Screen: Audit Export
# ---------------------------------------------------------------------------


def render_audit_export(run: AuditRun) -> None:
    st.header("Audit Export")
    st.write(
        f"Run `{run.id}` - {run.organization} - product v{run.product_version} - "
        f"rule catalog v{run.rule_catalog_version}"
    )
    st.caption(
        f"Started {run.started_at.isoformat(timespec='seconds')} - "
        f"completed {run.completed_at.isoformat(timespec='seconds')} - "
        f"reference date {run.reference_date.date().isoformat()}"
    )
    st.caption(
        "Every export is deterministic: the same run exports byte-for-byte "
        "identically, so two audits can be diffed directly."
    )

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    col_json, col_csv, col_html = st.columns(3)
    with col_json:
        st.download_button(
            "Download JSON",
            data=run_to_json(run),
            file_name=f"fabricguard-audit-{stamp}.json",
            mime="application/json",
            use_container_width=True,
        )
        st.caption("Complete run: artifacts, match groups, findings, evidence, score.")
    with col_csv:
        st.download_button(
            "Download findings CSV",
            data=findings_to_csv(run),
            file_name=f"fabricguard-findings-{stamp}.csv",
            mime="text/csv",
            use_container_width=True,
        )
        st.download_button(
            "Download score breakdown CSV",
            data=score_breakdown_to_csv(run),
            file_name=f"fabricguard-score-{stamp}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with col_html:
        st.download_button(
            "Download printable HTML report",
            data=run_to_html(run),
            file_name=f"fabricguard-audit-{stamp}.html",
            mime="text/html",
            use_container_width=True,
        )
        st.caption("Self-contained: no external stylesheet, script or network asset.")

    st.divider()
    st.subheader("Report preview")
    components.html(run_to_html(run), height=900, scrolling=True)


# ---------------------------------------------------------------------------
# Shell
# ---------------------------------------------------------------------------


def main() -> None:
    _service()
    # Honour any navigation a screen requested last run. This must happen before
    # the radio below is instantiated, because Streamlit locks NAV_KEY to that
    # widget for the remainder of the script run.
    apply_pending_nav()
    st.session_state.setdefault(NAV_KEY, NAV_CONFIGURATION)

    with st.sidebar:
        st.title("FabricGuard")
        st.caption(f"v{PRODUCT_VERSION} - rule catalog v{RULE_CATALOG_VERSION}")
        st.radio("Navigate", NAV_SCREENS, key=NAV_KEY)
        st.divider()
        run = st.session_state.get(RUN_KEY)
        if run is not None:
            st.metric("Current run", f"{run.score.score}/100")
            st.caption(run.score.status.label)
        st.divider()
        st.caption(
            "Read-only synthetic demo. No Fabric, Power BI or Git write operation "
            "exists anywhere in this build."
        )

    screen = st.session_state[NAV_KEY]

    if screen == NAV_CONFIGURATION:
        render_configuration()
        return

    run = st.session_state.get(RUN_KEY)
    if run is None:
        st.warning("Run a scan from **Configuration** first to see results here.")
        return

    if screen == NAV_OVERVIEW:
        overview.render(run)
    elif screen == NAV_EXPLORER:
        explorer.render(run)
    elif screen == NAV_FINDING_DETAIL:
        finding_detail.render(run)
    elif screen == NAV_RELEASE_READINESS:
        release_readiness.render(run)
    elif screen == NAV_AUDIT_EXPORT:
        render_audit_export(run)


main()
