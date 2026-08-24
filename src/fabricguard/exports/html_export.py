"""Self-contained, printable HTML audit report.

One file, no external stylesheet, no script, no network reference - it must
still be readable from a laptop with no connectivity a year from now. Every
piece of run data is HTML-escaped before insertion, since the same renderer
will one day face names typed by a real customer, not only the synthetic demo.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from pathlib import Path

from fabricguard.domain.enums import ReadinessStatus, Severity
from fabricguard.domain.models import AuditRun, Finding

__all__ = ["run_to_html", "write_html"]

_STATUS_CLASS = {
    ReadinessStatus.READY: "status-ready",
    ReadinessStatus.REVIEW_REQUIRED: "status-review",
    ReadinessStatus.NOT_READY: "status-blocked",
}

_SEVERITY_CLASS = {
    Severity.CRITICAL: "sev-critical",
    Severity.HIGH: "sev-high",
    Severity.MEDIUM: "sev-medium",
    Severity.LOW: "sev-low",
}


def run_to_html(run: AuditRun) -> str:
    """Render a complete, self-contained HTML report for ``run``."""
    findings = sorted(run.findings, key=lambda f: f.sort_key)
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>FabricGuard audit - {escape(run.organization)} - {escape(run.id)}</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        f"{_header(run)}\n"
        f"{_score_section(run)}\n"
        f"{_findings_section(findings)}\n"
        f"{_coverage_section(run)}\n"
        f"{_footer(run)}\n"
        "</body>\n"
        "</html>\n"
    )


def write_html(run: AuditRun, path: Path) -> Path:
    """Write the HTML export to ``path`` and return it, for convenience in the UI."""
    path.write_text(run_to_html(run), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def _header(run: AuditRun) -> str:
    return f"""
<header>
  <h1>FabricGuard release audit</h1>
  <table class="meta">
    <tr><th>Organization</th><td>{escape(run.organization)}</td></tr>
    <tr><th>Run id</th><td>{escape(run.id)}</td></tr>
    <tr><th>Mode</th><td>{escape(run.mode.value)}</td></tr>
    <tr><th>Started</th><td>{escape(run.started_at.isoformat())}</td></tr>
    <tr><th>Completed</th><td>{escape(run.completed_at.isoformat())}</td></tr>
    <tr><th>Reference date</th><td>{escape(run.reference_date.isoformat())}</td></tr>
    <tr><th>Environment order</th><td>{escape(" -> ".join(run.environment_order))}</td></tr>
    <tr><th>Product version</th><td>{escape(run.product_version)}</td></tr>
    <tr><th>Rule catalog version</th><td>{escape(run.rule_catalog_version)}</td></tr>
    <tr><th>Artifacts scanned</th><td>{run.artifact_count}</td></tr>
  </table>
</header>
""".strip()


def _score_section(run: AuditRun) -> str:
    score = run.score
    status_class = _STATUS_CLASS[score.status]
    rows = "\n".join(
        f"<tr><td>{escape(line.rule_id)}</td><td>{escape(line.severity.value)}</td>"
        f"<td>{line.finding_count}</td><td>{line.raw_penalty}</td><td>{line.cap}</td>"
        f"<td>{line.applied_penalty}</td><td>{'yes' if line.capped else ''}</td>"
        f"<td>{escape(line.note)}</td></tr>"
        for line in sorted(score.penalty_lines, key=lambda line: line.rule_id)
    )
    if not rows:
        rows = '<tr><td colspan="8">No rule produced a finding.</td></tr>'

    counts = (
        "".join(
            f'<span class="chip {_SEVERITY_CLASS[Severity(sev)]}">{sev}: {count}</span>'
            for sev, count in sorted(score.counts_by_severity.items())
            if count
        )
        or '<span class="chip">No findings</span>'
    )

    return f"""
<section>
  <h2>Release readiness</h2>
  <p class="score-line">
    <span class="score-number {status_class}">{score.score}/100</span>
    <span class="status-label {status_class}">{escape(score.status.label)}</span>
  </p>
  <p class="counts">{counts}</p>
  <p class="explanation">{escape(score.explanation)}</p>
  <table class="data">
    <thead><tr><th>Rule</th><th>Severity</th><th>Findings</th><th>Raw penalty</th>
      <th>Cap</th><th>Applied</th><th>Capped</th><th>Note</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
</section>
""".strip()


def _findings_section(findings: Sequence[Finding]) -> str:
    if not findings:
        body = "<p>No finding was raised against this snapshot.</p>"
    else:
        body = "\n".join(_finding_card(finding) for finding in findings)
    return f"""
<section>
  <h2>Findings ({len(findings)})</h2>
  {body}
</section>
""".strip()


def _finding_card(finding: Finding) -> str:
    sev_class = _SEVERITY_CLASS[finding.severity]
    evidence_rows = "\n".join(
        f"<tr><th>{escape(key)}</th><td>{escape(value)}</td></tr>"
        for key, value in sorted(finding.evidence.items())
    )
    confidence = f"{finding.match_confidence}%" if finding.match_confidence is not None else "n/a"
    suppresses = (
        f'<p class="suppresses">Suppresses: {escape(", ".join(finding.suppresses))}</p>'
        if finding.suppresses
        else ""
    )
    return f"""
<article class="finding {sev_class}">
  <h3>{escape(finding.rule_id)} - {escape(finding.title)}
    <span class="badge {sev_class}">{escape(finding.severity.value)}</span></h3>
  <table class="meta small">
    <tr><th>Finding id</th><td>{escape(finding.id)}</td></tr>
    <tr><th>Rule version</th><td>{escape(finding.rule_version)}</td></tr>
    <tr><th>Environments</th><td>{escape(", ".join(finding.environment_ids))}</td></tr>
    <tr><th>Artifacts</th><td>{escape(", ".join(finding.artifact_ids))}</td></tr>
    <tr><th>Match confidence</th><td>{confidence}</td></tr>
    <tr><th>Penalty</th><td>{finding.penalty} (base {finding.base_penalty})</td></tr>
  </table>
  <p class="reason"><strong>Why:</strong> {escape(finding.reason)}</p>
  <p class="action"><strong>Recommended action:</strong> {escape(finding.recommended_action)}</p>
  {suppresses}
  <table class="data small">
    <thead><tr><th>Evidence</th><th>Value</th></tr></thead>
    <tbody>{evidence_rows}</tbody>
  </table>
</article>
""".strip()


def _coverage_section(run: AuditRun) -> str:
    rows = "\n".join(
        f"<tr><td>{escape(group.display_name)}</td><td>{escape(group.artifact_type.value)}</td>"
        f"<td>{escape(', '.join(group.environment_ids))}</td>"
        f"<td>{group.confidence}%</td><td>{escape(group.status.value)}</td>"
        f"<td>{'yes' if group.requires_human_confirmation else ''}</td></tr>"
        for group in sorted(
            run.match_groups, key=lambda g: (g.artifact_type.value, g.display_name, g.group_id)
        )
    )
    return f"""
<section>
  <h2>Artifact coverage ({len(run.match_groups)} match groups)</h2>
  <table class="data">
    <thead><tr><th>Artifact</th><th>Type</th><th>Environments present</th>
      <th>Match confidence</th><th>Status</th><th>Needs confirmation</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
</section>
""".strip()


def _footer(run: AuditRun) -> str:
    return f"""
<footer>
  <p>Generated by FabricGuard {escape(run.product_version)} - rule catalog
    {escape(run.rule_catalog_version)}. Read-only synthetic audit; no artifact was
    modified, published or deployed to produce this report.</p>
</footer>
""".strip()


_CSS = """
:root { color-scheme: light; }
body { font-family: "Segoe UI", Arial, sans-serif; margin: 2rem auto; max-width: 960px;
  color: #1a1f2b; background: #ffffff; line-height: 1.45; }
h1 { font-size: 1.5rem; margin-bottom: 0.25rem; }
h2 { font-size: 1.15rem; margin-top: 2rem; border-bottom: 1px solid #d8dde3; padding-bottom: 0.25rem; }
h3 { font-size: 1rem; margin-bottom: 0.5rem; }
table.meta { border-collapse: collapse; margin: 0.5rem 0 1rem; }
table.meta th { text-align: left; color: #5b6472; padding: 0.15rem 1rem 0.15rem 0; font-weight: 600; }
table.meta td { padding: 0.15rem 0; }
table.meta.small th, table.meta.small td { font-size: 0.85rem; }
table.data { border-collapse: collapse; width: 100%; font-size: 0.85rem; margin: 0.5rem 0 1rem; }
table.data th, table.data td { border: 1px solid #d8dde3; padding: 0.35rem 0.5rem; text-align: left;
  vertical-align: top; }
table.data th { background: #f3f5f8; }
.score-line { display: flex; align-items: baseline; gap: 0.75rem; }
.score-number { font-size: 2rem; font-weight: 700; }
.status-label { font-weight: 600; padding: 0.15rem 0.6rem; border-radius: 999px; font-size: 0.85rem; }
.status-ready { color: #0b6b3a; }
.status-review { color: #8a5a00; }
.status-blocked { color: #a4262c; }
.status-label.status-ready { background: #e6f4ea; }
.status-label.status-review { background: #fdf0d5; }
.status-label.status-blocked { background: #fbe6e7; }
.chip { display: inline-block; padding: 0.15rem 0.6rem; border-radius: 999px; background: #eef1f5;
  margin-right: 0.4rem; font-size: 0.8rem; }
.explanation { color: #3a4150; }
.finding { border: 1px solid #d8dde3; border-left-width: 6px; border-radius: 6px; padding: 0.75rem 1rem;
  margin-bottom: 1rem; }
.finding.sev-critical { border-left-color: #a4262c; }
.finding.sev-high { border-left-color: #c26a00; }
.finding.sev-medium { border-left-color: #8a7a00; }
.finding.sev-low { border-left-color: #5b6472; }
.badge { font-size: 0.7rem; text-transform: uppercase; padding: 0.1rem 0.5rem; border-radius: 999px;
  margin-left: 0.5rem; background: #eef1f5; }
.reason, .action, .suppresses { margin: 0.4rem 0; }
footer { margin-top: 2.5rem; padding-top: 0.75rem; border-top: 1px solid #d8dde3; color: #5b6472;
  font-size: 0.8rem; }
@media print { body { margin: 0.5in; } .finding { break-inside: avoid; } }
"""
