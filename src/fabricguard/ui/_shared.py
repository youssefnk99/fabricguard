"""Small, shared building blocks for the Streamlit screens.

Not one of the four mandated screen modules - a private helper the screens import
so severity colours, badges and the finding-detail deep link are defined once.
Kept deliberately plain: B2B legibility over decoration, per the product brief.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

import streamlit as st

from fabricguard.domain.enums import ReadinessStatus, Severity

__all__ = [
    "NAV_AUDIT_EXPORT",
    "NAV_CONFIGURATION",
    "NAV_EXPLORER",
    "NAV_FINDING_DETAIL",
    "NAV_KEY",
    "NAV_OVERVIEW",
    "NAV_RELEASE_READINESS",
    "NAV_SCREENS",
    "PENDING_NAV_KEY",
    "RUN_KEY",
    "SELECTED_FINDING_KEY",
    "SERVICE_KEY",
    "SETTINGS_KEY",
    "apply_pending_nav",
    "confidence_text",
    "environments_text",
    "goto_finding",
    "request_nav",
    "severity_badge",
    "status_badge",
]

# -- session-state keys, shared between app.py and every screen module -------

NAV_KEY = "fabricguard_nav"
"""Bound to the sidebar radio. Streamlit forbids writing to it once that widget
has been instantiated, so nothing may assign to it except
:func:`apply_pending_nav`, which runs before the radio each script run."""

PENDING_NAV_KEY = "fabricguard_pending_nav"
"""Where a screen parks the navigation it wants. See :func:`request_nav`."""

RUN_KEY = "fabricguard_run"
SERVICE_KEY = "fabricguard_service"
SETTINGS_KEY = "fabricguard_settings"
SELECTED_FINDING_KEY = "fabricguard_selected_finding_id"

NAV_CONFIGURATION = "Configuration"
NAV_OVERVIEW = "Overview"
NAV_EXPLORER = "Artifact Explorer"
NAV_FINDING_DETAIL = "Finding Detail"
NAV_RELEASE_READINESS = "Release Readiness"
NAV_AUDIT_EXPORT = "Audit Export"

NAV_SCREENS: tuple[str, ...] = (
    NAV_CONFIGURATION,
    NAV_OVERVIEW,
    NAV_EXPLORER,
    NAV_FINDING_DETAIL,
    NAV_RELEASE_READINESS,
    NAV_AUDIT_EXPORT,
)

# -- colours -------------------------------------------------------------

_SEVERITY_COLOR: dict[Severity, str] = {
    Severity.CRITICAL: "#a4262c",
    Severity.HIGH: "#c26a00",
    Severity.MEDIUM: "#8a7a00",
    Severity.LOW: "#5b6472",
}

_STATUS_COLOR: dict[ReadinessStatus, str] = {
    ReadinessStatus.READY: "#0b6b3a",
    ReadinessStatus.REVIEW_REQUIRED: "#8a5a00",
    ReadinessStatus.NOT_READY: "#a4262c",
}

_BADGE_STYLE = (
    "display:inline-block;padding:0.15rem 0.6rem;border-radius:999px;"
    "font-size:0.8rem;font-weight:600;color:#ffffff;background:{color};"
)


def severity_badge(severity: Severity) -> str:
    """Small HTML chip for one severity level, for use inside ``st.markdown``."""
    color = _SEVERITY_COLOR[severity]
    return (
        f'<span style="{_BADGE_STYLE.format(color=color)}">{escape(severity.value.upper())}</span>'
    )


def status_badge(status: ReadinessStatus) -> str:
    """Small HTML chip for a readiness status, for use inside ``st.markdown``."""
    color = _STATUS_COLOR[status]
    return f'<span style="{_BADGE_STYLE.format(color=color)}">{escape(status.label)}</span>'


def environments_text(environment_ids: Sequence[str]) -> str:
    """Render an environment list as ``DEV -> TEST -> PROD``."""
    return " -> ".join(environment_ids) if environment_ids else "(none)"


def confidence_text(value: int | None) -> str:
    """Render a match confidence, or an explicit "n/a" when none applies."""
    return f"{value}%" if value is not None else "n/a"


def request_nav(screen: str) -> None:
    """Ask to move to ``screen`` on the next script run.

    Streamlit refuses any write to a key that is already bound to an
    instantiated widget, and the sidebar radio owns ``NAV_KEY`` from the top of
    every run. So a screen body - which renders *after* the sidebar - cannot set
    it directly. It parks the request here instead, calls ``st.rerun()``, and
    :func:`apply_pending_nav` transfers it before the radio is rebuilt.
    """
    st.session_state[PENDING_NAV_KEY] = screen


def apply_pending_nav() -> None:
    """Consume a parked navigation request. Must run before the sidebar radio."""
    pending = st.session_state.pop(PENDING_NAV_KEY, None)
    if pending is not None:
        st.session_state[NAV_KEY] = pending


def goto_finding(finding_id: str) -> None:
    """Deep-link into Finding Detail, pre-selecting ``finding_id``.

    Called from a button on Overview, Explorer or Release Readiness. The caller
    must ``st.rerun()`` afterwards: a button's own script run has already drawn
    everything above it, so only a fresh run can honour the jump.
    """
    st.session_state[SELECTED_FINDING_KEY] = finding_id
    request_nav(NAV_FINDING_DETAIL)
