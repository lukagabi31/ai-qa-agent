"""The exploration loop.

1. **Crawl**: breadth-first over same-origin links, running every oracle on every page and recording each
   distinct form.
2. **Form testing**: for each distinct form, a fresh session opens the page, fills the form with one test case
   (heuristic cases, plus LLM-planned ones when a model is configured), submits it and runs the oracles on the
   result. With a model, the LLM judge also reads each result page.
3. **Review**: with a model, one cross-page review looks for contradictions between pages.
4. **Triage**: raw findings are deduplicated by signature, merged, ranked by severity and numbered.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as _field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urldefrag, urlparse

from . import llm as llm_mod
from .drivers import Driver, DriverError, same_origin
from .inputs import InputCase, form_signature, generate_cases
from .oracles import DETECTORS, Context, path_of, run_oracles, template
from .types import SEVERITY_WEIGHT, Finding, Form, PageState, Step

SKIP_EXT = (".pdf", ".zip", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".mp4", ".mp3", ".css", ".js", ".xml")


@dataclass
class AgentConfig:
    max_pages: int = 40
    max_cases: int = 200
    slow_ms: float = 2000.0
    read_only: bool = False  # never submit POST forms (safe mode for sites you do not control)
    delay_s: float = 0.0  # politeness delay between requests
    llm: llm_mod.LLM | None = None
    llm_cases_per_form: int = 3
    evidence_dir: Path | None = None


@dataclass
class RunResult:
    start_url: str
    driver: str
    llm: str
    started: str
    seconds: float
    pages: list[PageState]
    forms: list[tuple[str, Form]]  # (page url, form)
    cases_run: int
    findings: list[Finding]
    errors: list[str] = _field(default_factory=list)
    raw_findings: int = 0

    def summary(self) -> dict:
        by_sev = {s: sum(1 for f in self.findings if f.severity == s) for s in SEVERITY_WEIGHT}
        return {
            "start_url": self.start_url,
            "driver": self.driver,
            "llm": self.llm,
            "started": self.started,
            "seconds": round(self.seconds, 1),
            "pages": len(self.pages),
            "forms": len(self.forms),
            "cases_run": self.cases_run,
            "raw_findings": self.raw_findings,
            "findings": len(self.findings),
            "by_severity": by_sev,
            "errors": self.errors,
        }


class QAAgent:
    def __init__(self, driver: Driver, config: AgentConfig | None = None, log: Callable[[str], None] | None = None):
        self.driver = driver
        self.cfg = config or AgentConfig()
        self.log = log or (lambda _msg: None)
        self._raw: list[Finding] = []
        self._evidence: dict[str, str] = {}

    # ------------------------------------------------------------------ public
    def run(self, start_url: str) -> RunResult:
        t0 = time.perf_counter()
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        errors: list[str] = []
        pages, forms = self._crawl(start_url, errors)
        cases_run = self._test_forms(forms, errors)
        if self.cfg.llm is not None and pages:
            self._review(pages, errors)
        findings = triage(self._raw)
        for f in findings:
            f.evidence.setdefault("file", self._evidence.get(f.signature, ""))
        return RunResult(
            start_url=start_url,
            driver=self.driver.name,
            llm=self.cfg.llm.name if self.cfg.llm else "none",
            started=started,
            seconds=time.perf_counter() - t0,
            pages=pages,
            forms=forms,
            cases_run=cases_run,
            findings=findings,
            errors=errors,
            raw_findings=len(self._raw),
        )

    # ------------------------------------------------------------------ helpers
    def _record(self, findings: list[Finding]) -> None:
        for f in findings:
            if f.signature not in self._evidence and self.cfg.evidence_dir is not None:
                self.cfg.evidence_dir.mkdir(parents=True, exist_ok=True)
                safe = "".join(c if c.isalnum() else "_" for c in f.signature)[:80]
                saved = self.driver.save_evidence(self.cfg.evidence_dir / f"{len(self._evidence) + 1:03d}_{safe}")
                self._evidence[f.signature] = saved or ""
            self._raw.append(f)

    def _sleep(self) -> None:
        if self.cfg.delay_s:
            time.sleep(self.cfg.delay_s)

    # ------------------------------------------------------------------ crawl
    def _crawl(self, start_url: str, errors: list[str]) -> tuple[list[PageState], list[tuple[str, Form]]]:
        queue: deque[tuple[str, str, str]] = deque([(start_url, "", "")])
        seen = {start_url}
        pages: list[PageState] = []
        forms: dict[str, tuple[str, Form]] = {}
        while queue and len(pages) < self.cfg.max_pages:
            url, referrer, link_text = queue.popleft()
            try:
                state = self.driver.goto(url)
                if state.load_ms > self.cfg.slow_ms:  # confirm before reporting: slowness is often a one-off
                    again = self.driver.goto(url)
                    if again.load_ms < state.load_ms:
                        state = again
            except DriverError as err:
                errors.append(str(err))
                continue
            self._sleep()
            pages.append(state)
            self.log(f"  page {state.status} {path_of(state.url)}")
            ctx = Context(
                steps=[Step("goto", state.url)], referrer=referrer, link_text=link_text, slow_ms=self.cfg.slow_ms
            )
            self._record(run_oracles(state, ctx))
            if state.status >= 400:
                continue
            for form in state.forms:
                forms.setdefault(form_signature(form), (state.url, form))
            for link in state.links:
                target = urldefrag(link.href)[0]
                if (
                    target not in seen
                    and same_origin(target, start_url)
                    and not urlparse(target).path.lower().endswith(SKIP_EXT)
                ):
                    seen.add(target)
                    queue.append((target, state.url, link.text or path_of(target)))
        return pages, list(forms.values())

    # ------------------------------------------------------------------ forms
    def _find_form(self, state: PageState, wanted: Form) -> Form | None:
        sig = form_signature(wanted)
        return next((f for f in state.forms if form_signature(f) == sig), None)

    def _test_forms(self, forms: list[tuple[str, Form]], errors: list[str]) -> int:
        run = 0
        for page_url, form in forms:
            if self.cfg.read_only and form.method != "GET":
                self.log(f"  skip {form.method} {path_of(form.action)} (read-only mode)")
                continue
            cases = generate_cases(form)
            if self.cfg.llm is not None:
                try:
                    page = self.driver.goto(page_url)
                    cases += llm_mod.plan_cases(self.cfg.llm, page, form, cases[0].values, self.cfg.llm_cases_per_form)
                except (llm_mod.LLMError, OSError, KeyError, ValueError, DriverError) as err:
                    errors.append(f"LLM planner on {path_of(page_url)}: {err}")
            for case in cases:
                if run >= self.cfg.max_cases:
                    return run
                run += 1
                self._run_case(page_url, form, case, errors)
        return run

    def _run_case(self, page_url: str, form: Form, case: InputCase, errors: list[str]) -> None:
        self.driver.new_session()
        try:
            before = self.driver.goto(page_url)
            live = self._find_form(before, form)
            if live is None:
                errors.append(f"form {form_signature(form)} not found on {page_url}")
                return
            state = self.driver.submit(live, case.values)
        except DriverError as err:
            errors.append(str(err))
            return
        self._sleep()
        steps = [Step("goto", page_url)]
        for f in live.visible_fields:
            if f.name in case.values and f.kind not in ("checkbox", "radio"):
                steps.append(
                    Step(
                        "select" if f.kind == "select" else "fill",
                        form=live.index,
                        field=f.name,
                        value=case.values[f.name],
                        label=f.label or "",
                    )
                )
        steps.append(Step("submit", live.action, form=live.index, text=f'Click "{live.submit_text or "Submit"}"'))
        self.log(f"  case {case.kind:<10} {path_of(form.action)} {case.field or '(baseline)':<10} -> {state.status}")
        ctx = Context(steps=steps, case=case, form=live, slow_ms=self.cfg.slow_ms)
        self._record(run_oracles(state, ctx))
        if self.cfg.llm is not None:
            try:
                verdict = llm_mod.judge_page(
                    self.cfg.llm,
                    state,
                    f"Submitted {path_of(form.action)} where {case.description}",
                    case.rationale or f"{case.kind} input",
                    before,
                )
            except (llm_mod.LLMError, OSError, KeyError, ValueError) as err:
                errors.append(f"LLM judge: {err}")
                verdict = None
            if verdict is not None:
                self._record([judge_finding(verdict, state, ctx)])

    # ------------------------------------------------------------------ cross-page review
    def _review(self, pages: list[PageState], errors: list[str]) -> None:
        try:
            issues = llm_mod.review_site(self.cfg.llm, pages)
        except (llm_mod.LLMError, OSError, KeyError, ValueError) as err:
            errors.append(f"LLM review: {err}")
            return
        for issue in issues:
            path = path_of(issue.page_a)
            self._raw.append(
                Finding(
                    detector="llm_review",
                    severity=issue.severity,
                    title=issue.title or f"{path_of(issue.page_a)} and {path_of(issue.page_b)} contradict each other",
                    expected=issue.expected or "Both pages state the same fact.",
                    actual=f'{path_of(issue.page_a)} says "{issue.quote_a}", '
                    f'{path_of(issue.page_b)} says "{issue.quote_b}".',
                    url=issue.page_a,
                    signature=f"llm_review|{path}|{path_of(issue.page_b)}|{issue.title[:40]}",
                    path=path,
                    steps=[Step("goto", issue.page_a), Step("goto", issue.page_b)],
                    evidence={"quote_a": issue.quote_a, "quote_b": issue.quote_b},
                    fix=DETECTORS["llm_review"]["fix"],
                    occurrences=[issue.page_b],
                )
            )


def judge_finding(verdict: llm_mod.Verdict, state: PageState, ctx: Context) -> Finding:
    action = path_of(ctx.form.action) if ctx.form else template(state.url)
    field_name = ctx.case.field if ctx.case else ""
    return Finding(
        detector="llm_judge",
        severity=verdict.severity,
        title=verdict.title,
        expected=verdict.expected,
        actual=f'{verdict.actual} The page says: "{verdict.quote}"',
        url=state.url,
        signature=f"llm_judge|{template(state.url)}|{verdict.title[:50].lower()}",
        path=template(state.url) if not ctx.form else action,
        field=field_name,
        steps=list(ctx.steps),
        evidence={"quote": verdict.quote},
        fix=DETECTORS["llm_judge"]["fix"],
    )


# --------------------------------------------------------------------------- triage

_LIST_KEYS = ("values", "messages", "mismatches", "amounts", "images")


def triage(raw: list[Finding]) -> list[Finding]:
    """Merge findings that share a signature, rank by severity and number them BUG-001, BUG-002..."""
    groups: dict[str, list[Finding]] = {}
    for f in raw:
        groups.setdefault(f.signature, []).append(f)
    merged = []
    for items in groups.values():
        best = min(items, key=lambda f: (len(f.steps), -SEVERITY_WEIGHT.get(f.severity, 0)))
        best.severity = max((f.severity for f in items), key=lambda s: SEVERITY_WEIGHT.get(s, 0))
        urls = list(dict.fromkeys([best.url, *[f.url for f in items], *best.occurrences]))
        best.occurrences = [u for u in urls if u != best.url]
        for key in _LIST_KEYS:
            values = [v for f in items for v in f.evidence.get(key, [])]
            if values:
                best.evidence[key] = list(dict.fromkeys(values))
        if best.detector == "invalid_input_accepted" and len(best.evidence.get("values", [])) > 1:
            vals = ", ".join(f'"{v}"' for v in best.evidence["values"])
            best.actual = f"The server accepted each of these values without an error: {vals}."
        merged.append(best)
    merged.sort(key=lambda f: (-SEVERITY_WEIGHT.get(f.severity, 0), f.detector, f.signature))
    for i, f in enumerate(merged, 1):
        f.id = f"BUG-{i:03d}"
        segment = f.path.strip("/").split("/")[0] if f.path else ""
        f.component = segment.split("{")[0] or "home"
    return merged
