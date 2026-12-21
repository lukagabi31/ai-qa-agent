"""Writes the results: Markdown and HTML reports, JSON, and Jira-ready bug tickets (REST payloads and CSV)."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path

from .agent import RunResult
from .scoring import Score, SeededBug
from .types import PRIORITY, SEVERITY_WEIGHT, Finding


def rel(url: str, base: str) -> str:
    base = base.rstrip("/")
    return url[len(base) :] or "/" if url.startswith(base) else url


def steps_text(f: Finding, base: str) -> list[str]:
    out = []
    for s in f.steps:
        line = s.describe()
        if s.action == "goto":
            line = f"Open {rel(s.url, base)}"
        out.append(line)
    return out


def environment(run: RunResult) -> str:
    browser = "Chromium (Playwright), headless" if run.driver == "browser" else "HTTP client, no JavaScript"
    return f"Base URL {run.start_url} · {browser} · found by ai-qa-agent ({run.started})"


# --------------------------------------------------------------------------- Jira


def jira_description(f: Finding, run: RunResult) -> str:
    """Jira wiki markup, the format Jira's REST API v2 and CSV import accept for descriptions."""
    base = run.start_url
    lines = ["h3. Steps to reproduce"]
    lines += [f"# {s}" for s in steps_text(f, base)]
    lines += ["", "h3. Expected result", f.expected, "", "h3. Actual result", f.actual, ""]
    if f.occurrences:
        lines += ["h3. Also seen on"] + [f"* {rel(u, base)}" for u in f.occurrences[:10]] + [""]
    lines += ["h3. Environment", environment(run), ""]
    refs = " · ".join(x for x in (f.owasp, f.wcag) if x)
    if refs:
        lines += ["h3. Reference", refs, ""]
    ev = {k: v for k, v in f.evidence.items() if k != "file" and v not in ("", [], None)}
    if ev:
        lines += ["h3. Evidence", "{code:json}", json.dumps(ev, ensure_ascii=False, indent=2)[:3000], "{code}", ""]
    if f.evidence.get("file"):
        lines += [f"Attachment: {f.evidence['file']}", ""]
    lines += ["h3. Suggested fix", f.fix]
    return "\n".join(lines)


def labels(f: Finding) -> list[str]:
    out = ["ai-qa-agent", f.detector.replace("_", "-")]
    if f.wcag:
        out.append("accessibility")
    if f.owasp:
        out.append("security")
    if f.detector.startswith("llm_"):
        out.append("needs-triage")
    return out


def jira_issues(run: RunResult, project_key: str) -> list[dict]:
    return [
        {
            "fields": {
                "project": {"key": project_key},
                "issuetype": {"name": "Bug"},
                "summary": f.title[:250],
                "priority": {"name": PRIORITY.get(f.severity, "Medium")},
                "labels": labels(f),
                "components": [{"name": f.component}] if f.component else [],
                "description": jira_description(f, run),
            },
            "qa_agent": {"id": f.id, "severity": f.severity, "detector": f.detector, "signature": f.signature},
        }
        for f in run.findings
    ]


def write_jira_csv(run: RunResult, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Summary", "Issue Type", "Priority", "Labels", "Component", "Description", "External ID"])
        for f in run.findings:
            w.writerow(
                [
                    f.title,
                    "Bug",
                    PRIORITY.get(f.severity, "Medium"),
                    " ".join(labels(f)),
                    f.component,
                    jira_description(f, run),
                    f.id,
                ]
            )


# --------------------------------------------------------------------------- Markdown


def finding_md(f: Finding, run: RunResult) -> str:
    base = run.start_url
    head = f"### {f.id} · {f.title}\n\n"
    meta = (
        f"| Severity | Priority | Component | Detector |{' Ground truth |' if f.matched_bug else ''}\n"
        f"|---|---|---|---|{'---|' if f.matched_bug else ''}\n"
        f"| {f.severity} | {PRIORITY.get(f.severity, 'Medium')} | {f.component} | `{f.detector}` |"
        f"{f' {f.matched_bug} |' if f.matched_bug else ''}\n\n"
    )
    body = "**Steps to reproduce**\n\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps_text(f, base), 1))
    body += f"\n\n**Expected:** {f.expected}\n\n**Actual:** {f.actual}\n\n"
    if f.occurrences:
        shown = ", ".join(f"`{rel(u, base)}`" for u in f.occurrences[:8])
        more = f" and {len(f.occurrences) - 8} more" if len(f.occurrences) > 8 else ""
        body += f"**Also seen on:** {shown}{more}\n\n"
    refs = " · ".join(x for x in (f.owasp, f.wcag) if x)
    if refs:
        body += f"**Reference:** {refs}\n\n"
    if f.evidence.get("file"):
        body += f"**Evidence:** `{f.evidence['file']}`\n\n"
    body += f"**Suggested fix:** {f.fix}\n"
    return head + meta + body


def summary_table(run: RunResult) -> str:
    s = run.summary()
    sev = s["by_severity"]
    return (
        "| Driver | LLM | Pages | Forms | Test cases | Raw signals | Bugs | critical | high | medium | low | Time |\n"
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n"
        f"| {s['driver']} | {s['llm']} | {s['pages']} | {s['forms']} | {s['cases_run']} | {s['raw_findings']} | "
        f"{s['findings']} | {sev['critical']} | {sev['high']} | {sev['medium']} | {sev['low']} | {s['seconds']} s |\n"
    )


def score_md(score: Score, bugs: list[SeededBug], run: RunResult) -> str:
    lines = [
        "## Score against the seeded bugs\n",
        "| Metric | Value |",
        "|---|---|",
        f"| Recall (bugs this configuration can detect) | **{score.recall_in_scope:.0%}** "
        f"({sum(1 for b in score.in_scope if score.found.get(b))}/{len(score.in_scope)}) |",
        f"| Recall (all {len(bugs)} seeded bugs) | {score.recall_all:.0%} |",
        f"| Precision on the buggy build | {score.precision:.0%} "
        f"({score.total_findings - len(score.false_positives)}/{score.total_findings} reports are real bugs) |",
        f"| Reports on the fixed build (false positives) | {len(score.fixed_site_findings)} |",
        "",
        "| Seeded bug | Needs | Found as |",
        "|---|---|---|",
    ]
    for b in bugs:
        ids = score.found.get(b.id, [])
        if ids:
            got = ", ".join(ids)
        elif b.id in score.in_scope:
            got = "**missed**"
        else:
            got = f"not in scope ({b.needs})"
        lines.append(f"| {b.id} {b.title} | {b.needs or '-'} | {got} |")
    if score.false_positives:
        lines += ["", "Reports that match no seeded bug: " + ", ".join(score.false_positives)]
    if score.fixed_site_findings:
        lines += ["", "Reported on the fixed build:"] + [f"- {x}" for x in score.fixed_site_findings]
    return "\n".join(lines) + "\n"


def to_markdown(
    run: RunResult, score: Score | None = None, bugs: list[SeededBug] | None = None, fixed: RunResult | None = None
) -> str:
    parts = [
        "# ai-qa-agent report\n",
        f"Target: `{run.start_url}` · started {run.started}\n",
        summary_table(run),
    ]
    if fixed is not None:
        parts.append("Fixed build of the same site:\n\n" + summary_table(fixed))
    if score is not None and bugs is not None:
        parts.append(score_md(score, bugs, run))
    parts.append("## Bug reports\n")
    if not run.findings:
        parts.append("No bugs found.\n")
    for f in run.findings:
        parts.append(finding_md(f, run))
    if run.errors:
        parts.append("## Agent errors\n\n" + "\n".join(f"- {e}" for e in run.errors[:30]) + "\n")
    return "\n".join(parts)


# --------------------------------------------------------------------------- HTML

_SEV_COLOR = {"critical": "#8b0000", "high": "#c62828", "medium": "#ef6c00", "low": "#607d8b"}


def to_html(run: RunResult, score: Score | None = None, bugs: list[SeededBug] | None = None) -> str:
    e = html.escape
    base = run.start_url
    s = run.summary()
    cards = []
    for f in run.findings:
        steps = "".join(f"<li>{e(x)}</li>" for x in steps_text(f, base))
        refs = " · ".join(x for x in (f.owasp, f.wcag) if x)
        gt = f'<span class="gt">{e(f.matched_bug)}</span>' if f.matched_bug else ""
        file = f.evidence.get("file", "")
        evidence = f'<p><b>Evidence:</b> <a href="evidence/{e(file)}">{e(file)}</a></p>' if file else ""
        color = _SEV_COLOR.get(f.severity, "#555")
        ref_html = f"<p><b>Reference:</b> {e(refs)}</p>" if refs else ""
        cards.append(
            f"""<details class="bug" open><summary>
<span class="sev" style="background:{color}">{e(f.severity)}</span> <b>{e(f.id)}</b> {e(f.title)} {gt}</summary>
<p class="meta">Priority {e(PRIORITY.get(f.severity, "Medium"))} · component {e(f.component)} ·
<code>{e(f.detector)}</code></p>
<h4>Steps to reproduce</h4><ol>{steps}</ol>
<h4>Expected</h4><p>{e(f.expected)}</p><h4>Actual</h4><p>{e(f.actual)}</p>
{ref_html}{evidence}
<p><b>Suggested fix:</b> {e(f.fix)}</p></details>"""
        )
    score_html = ""
    if score is not None and bugs is not None:
        rows = "".join(
            f"<tr><td>{e(b.id)}</td><td>{e(b.title)}</td><td>{e(b.needs or '-')}</td>"
            f"<td>{e(', '.join(score.found.get(b.id, [])) or ('missed' if b.id in score.in_scope else 'not in scope'))}"
            f"</td></tr>"
            for b in bugs
        )
        score_html = f"""<h2>Score against the seeded bugs</h2>
<p>Recall <b>{score.recall_in_scope:.0%}</b> of the bugs this configuration can detect ·
{score.recall_all:.0%} of all {len(bugs)} · precision {score.precision:.0%} ·
{len(score.fixed_site_findings)} reports on the fixed build</p>
<table><tr><th>Bug</th><th>Title</th><th>Needs</th><th>Found as</th></tr>{rows}</table>"""
    sev = s["by_severity"]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ai-qa-agent report</title>
<style>body{{font-family:system-ui,sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#222}}
.sev{{color:#fff;border-radius:4px;padding:1px 8px;font-size:12px;text-transform:uppercase}}
.bug{{border:1px solid #ddd;border-radius:8px;padding:8px 14px;margin:10px 0}}.bug summary{{cursor:pointer}}
.meta{{color:#666;font-size:13px}}
.gt{{background:#e8f5e9;color:#1b5e20;border-radius:4px;padding:1px 6px;font-size:12px}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ddd;padding:4px 8px;text-align:left;font-size:14px}}
.tiles{{display:flex;gap:12px}}.tile{{background:#f5f5f5;border-radius:8px;padding:10px 16px}}
.tile b{{display:block;font-size:24px}}</style></head><body>
<h1>ai-qa-agent report</h1><p>{e(environment(run))}</p>
<div class="tiles"><div class="tile"><b>{s["pages"]}</b>pages</div>
<div class="tile"><b>{s["cases_run"]}</b>form tests</div><div class="tile"><b>{s["findings"]}</b>bugs</div>
<div class="tile"><b>{sev["high"] + sev["critical"]}</b>high or critical</div>
<div class="tile"><b>{s["seconds"]} s</b>run time</div></div>
{score_html}<h2>Bug reports</h2>{"".join(cards) or "<p>No bugs found.</p>"}</body></html>"""


# --------------------------------------------------------------------------- everything


def write_all(
    run: RunResult,
    out: Path,
    *,
    project_key: str = "QA",
    score: Score | None = None,
    bugs: list[SeededBug] | None = None,
    fixed: RunResult | None = None,
) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "report.md": to_markdown(run, score, bugs, fixed),
        "report.html": to_html(run, score, bugs),
        "jira_issues.json": json.dumps(jira_issues(run, project_key), ensure_ascii=False, indent=2),
    }
    results = {
        "summary": run.summary(),
        "findings": [f.to_dict() for f in run.findings],
        "pages": [{"url": p.url, "status": p.status, "title": p.title, "load_ms": round(p.load_ms)} for p in run.pages],
    }
    if fixed is not None:
        results["fixed_build"] = {"summary": fixed.summary(), "findings": [f.to_dict() for f in fixed.findings]}
    if score is not None:
        results["score"] = score.to_dict()
    files["results.json"] = json.dumps(results, ensure_ascii=False, indent=2)
    written = []
    for name, content in files.items():
        (out / name).write_text(content, encoding="utf-8")
        written.append(out / name)
    write_jira_csv(run, out / "jira_import.csv")
    written.append(out / "jira_import.csv")
    return written


def severity_counts(findings: list[Finding]) -> dict[str, int]:
    return {s: sum(1 for f in findings if f.severity == s) for s in SEVERITY_WEIGHT}
