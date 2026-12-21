"""Oracles: the rules that decide whether what the agent observed is a bug.

Each oracle looks at one :class:`PageState` plus how the agent got there (:class:`Context`) and returns raw
findings. The agent deduplicates them by ``signature`` afterwards. Oracles are deliberately conservative: a
finding has to be something a QA engineer would file without arguing about it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as _field
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from .inputs import PROBE_MARK, InputCase
from .types import Finding, Form, PageState, Step

DETECTORS: dict[str, dict[str, str]] = {
    "server_error": {
        "severity": "high",
        "owasp": "A05:2021 Security Misconfiguration (unhandled error)",
        "fix": "Validate the input before using it and return a 4xx response with a clear message. "
        "Add a test for this input to the form's server-side tests.",
    },
    "html_injection": {
        "severity": "high",
        "owasp": "A03:2021 Injection (reflected XSS)",
        "fix": "HTML-escape user input on output (use the template engine's auto-escaping) "
        "and add a Content-Security-Policy.",
    },
    "calculation_error": {
        "severity": "high",
        "fix": "Do money arithmetic with Decimal (or integer cents) and round half-up once, at the line level; "
        "compute the total from the rounded lines that are displayed.",
    },
    "negative_amount": {
        "severity": "high",
        "fix": "Reject quantities and amounts outside the allowed range on the server; never trust the "
        "browser's min/max attributes.",
    },
    "invalid_input_accepted": {
        "severity": "medium",
        "fix": "Validate this field on the server (format, range, required) and return the form with an error "
        "message. Client-side checks can be bypassed.",
    },
    "broken_link": {
        "severity": "medium",
        "fix": "Fix or remove the link, or publish the missing page. Add a link checker to CI.",
    },
    "console_error": {
        "severity": "medium",
        "fix": "Fix the script error; a JavaScript exception usually stops the rest of the page's script "
        "from running. Fail the build on console errors in end-to-end tests.",
    },
    "slow_page": {
        "severity": "medium",
        "fix": "Profile the request (slow query, missing index, blocking call) and add a response-time budget.",
    },
    "broken_image": {
        "severity": "low",
        "fix": "Restore the missing file or fix the path; add a fallback image.",
    },
    "failed_request": {
        "severity": "medium",
        "fix": "Restore the missing resource or fix its URL.",
    },
    "missing_alt": {
        "severity": "low",
        "wcag": "WCAG 2.2 SC 1.1.1 Non-text Content (Level A)",
        "fix": 'Give every meaningful image an alt text that says what it shows; use alt="" for decorative ones.',
    },
    "unlabeled_input": {
        "severity": "low",
        "wcag": "WCAG 2.2 SC 1.3.1 Info and Relationships, 4.1.2 Name, Role, Value (Level A)",
        "fix": "Add a <label for=...> (a placeholder is not a label) or an aria-label.",
    },
    "missing_title": {
        "severity": "low",
        "wcag": "WCAG 2.2 SC 2.4.2 Page Titled (Level A)",
        "fix": "Give the page a unique, descriptive <title>.",
    },
    "duplicate_id": {
        "severity": "low",
        "fix": "Make id attributes unique; duplicates break label, ARIA and script references to the element.",
    },
    "llm_judge": {"severity": "medium", "fix": "See the expected result."},
    "llm_review": {"severity": "medium", "fix": "Decide which of the two statements is right and correct the other."},
}

ERROR_WORDS = re.compile(
    r"\b(?:error|invalid|must|required|please (?:enter|fill|provide|choose|select|use)|not (?:a )?valid|incorrect"
    r"|too (?:long|short|large|small|many)|cannot|can't be|not allowed|unknown)\b|შეცდომ|სავალდებულო|არასწორ",
    re.I,
)
MONEY_NEG = re.compile(
    r"(?<![\w+])[-−]\s?(?:[$€£₾]\s?)?\d[\d,]*[.,]\d{2}\s?(?:GEL|USD|EUR|₾|\$|€|£|ლარი)"
    r"|(?:[$€£₾]|GEL|USD|EUR)\s?[-−]\s?\d[\d,]*[.,]\d{2}",
)
_NUM = re.compile(r"[-−]?\d[\d,]*(?:\.\d+)?")


@dataclass
class Context:
    """How the agent reached this page."""

    steps: list[Step] = _field(default_factory=list)
    case: InputCase | None = None
    form: Form | None = None
    referrer: str = ""
    link_text: str = ""
    slow_ms: float = 2000.0


def path_of(url: str) -> str:
    return urlparse(url).path or "/"


def template(url: str) -> str:
    """/book/3 -> /book/{id}, so the same bug on 40 product pages becomes one report."""
    return re.sub(r"/\d+(?=/|$)", "/{id}", path_of(url))


def short(value: str, limit: int = 80) -> str:
    return value if len(value) <= limit else f"{value[:limit]}… ({len(value)} characters)"


def _finding(detector: str, state: PageState, ctx: Context, **kw) -> Finding:
    meta = DETECTORS[detector]
    kw.setdefault("severity", meta["severity"])
    return Finding(
        detector=detector,
        url=state.url,
        steps=list(ctx.steps),
        owasp=meta.get("owasp", ""),
        wcag=meta.get("wcag", ""),
        fix=meta.get("fix", ""),
        **kw,
    )


def _field_label(ctx: Context) -> str:
    if ctx.form and ctx.case:
        for f in ctx.form.fields:
            if f.name == ctx.case.field:
                return f.label or f.name
    return ctx.case.field if ctx.case else ""


def _form_name(ctx: Context) -> str:
    if not ctx.form:
        return "the form"
    name = ctx.form.submit_text or "Submit"
    return f'the "{name}" form on {template(ctx.steps[0].url) if ctx.steps else ""}'.strip()


# --------------------------------------------------------------------------- individual oracles


def server_error(state: PageState, ctx: Context) -> list[Finding]:
    if state.status < 500:
        return []
    if ctx.case and ctx.form:
        action = path_of(ctx.form.action)
        when = ctx.case.description if ctx.case.field else "all fields are valid"
        return [
            _finding(
                "server_error",
                state,
                ctx,
                title=f"{ctx.form.method} {action} returns HTTP {state.status} when {when}",
                expected="The server answers with the next page or with the form and a validation message (4xx).",
                actual=f"HTTP {state.status}: {state.title or 'error page'}. The user loses what they typed.",
                signature=f"server_error|{action}|{ctx.case.field}",
                path=action,
                field=ctx.case.field,
                evidence={"status": state.status, "values": [short(ctx.case.value)]},
            )
        ]
    return [
        _finding(
            "server_error",
            state,
            ctx,
            title=f"{template(state.url)} returns HTTP {state.status}",
            expected="The page loads (HTTP 200).",
            actual=f"HTTP {state.status}: {state.title or 'error page'}",
            signature=f"server_error|{template(state.url)}|",
            path=template(state.url),
            evidence={"status": state.status},
        )
    ]


def broken_link(state: PageState, ctx: Context) -> list[Finding]:
    if ctx.case or not ctx.referrer or not 400 <= state.status < 500:
        return []
    steps = [Step("goto", ctx.referrer), Step("click", state.url, value=f'the "{ctx.link_text}" link')]
    return [
        _finding(
            "broken_link",
            state,
            Context(steps=steps),
            title=f'Link "{ctx.link_text}" on {template(ctx.referrer)} leads to a {state.status} page',
            expected=f"{path_of(state.url)} opens.",
            actual=f"HTTP {state.status}: {state.title or 'error page'}",
            signature=f"broken_link|{path_of(state.url)}",
            path=path_of(state.url),
            evidence={"status": state.status, "linked_from": path_of(ctx.referrer)},
        )
    ]


def failed_resources(state: PageState, ctx: Context) -> list[Finding]:
    out = []
    image_srcs = {i.src for i in state.images}
    for url, status in state.failed_requests:
        path = path_of(url)
        if path.endswith(("/favicon.ico",)):
            continue
        is_image = url in image_srcs or path.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"))
        detector = "broken_image" if is_image else "failed_request"
        what = "Image" if is_image else "Resource"
        out.append(
            _finding(
                detector,
                state,
                Context(steps=[Step("goto", state.url)]),
                title=f"{what} {path} fails to load ({status or 'network error'})",
                expected=f"{path} loads.",
                actual=f"HTTP {status} for {path}" if status else f"The request for {path} failed",
                signature=f"{detector}|{path}",
                path=path,
                evidence={"status": status, "page": path_of(state.url)},
            )
        )
    return out


_CONSOLE_NOISE = re.compile(r"https?://\S+|:\d+:\d+|\s+at\s.*", re.S)


def console_errors(state: PageState, ctx: Context) -> list[Finding]:
    out = []
    for msg in state.console_errors:
        norm = _CONSOLE_NOISE.sub("", msg).strip()[:120]
        page = template(state.url)
        out.append(
            _finding(
                "console_error",
                state,
                Context(steps=[Step("goto", state.url)]),
                title=f"JavaScript error on {page}: {norm[:80]}",
                expected="The page runs without script errors.",
                actual=f"The browser console shows: {msg[:300]}",
                signature=f"console_error|{page}|{norm}",
                path=page,
                evidence={"messages": [msg[:300]]},
            )
        )
    return out


def accessibility(state: PageState, ctx: Context) -> list[Finding]:
    if state.status >= 400:
        return []
    page = template(state.url)
    goto = Context(steps=[Step("goto", state.url)])
    out = []
    missing = [i.src for i in state.images if i.alt is None]
    if missing:
        out.append(
            _finding(
                "missing_alt",
                state,
                goto,
                title=f"{len(missing)} image(s) on {page} have no alt text",
                expected="Every image has an alt attribute (empty for decorative images).",
                actual="Images without alt: " + ", ".join(path_of(s) for s in missing[:6]),
                signature=f"missing_alt|{page}",
                path=page,
                evidence={"images": [path_of(s) for s in missing]},
            )
        )
    if state.unlabeled_inputs:
        names = sorted(set(state.unlabeled_inputs))
        out.append(
            _finding(
                "unlabeled_input",
                state,
                goto,
                title=f"Form field(s) {', '.join(names)} on {page} have no label",
                expected="Every form field has an accessible name a screen reader can announce.",
                actual=f"No <label>, aria-label or aria-labelledby for: {', '.join(names)}",
                signature=f"unlabeled_input|{page}|{','.join(names)}",
                path=page,
                evidence={"fields": names},
            )
        )
    if not state.title.strip():
        out.append(
            _finding(
                "missing_title",
                state,
                goto,
                title=f"{page} has no page title",
                expected="The page has a descriptive <title> (shown in the tab, read first by screen readers).",
                actual="<title> is missing or empty.",
                signature=f"missing_title|{page}",
                path=page,
            )
        )
    if state.duplicate_ids:
        out.append(
            _finding(
                "duplicate_id",
                state,
                goto,
                title=f"Duplicate id attribute(s) on {page}: {', '.join(state.duplicate_ids)}",
                expected="id values are unique within the page.",
                actual=f"Used more than once: {', '.join(state.duplicate_ids)}",
                signature=f"duplicate_id|{page}",
                path=page,
                evidence={"ids": state.duplicate_ids},
            )
        )
    return out


def slow_page(state: PageState, ctx: Context) -> list[Finding]:
    if state.load_ms <= ctx.slow_ms or state.status >= 500:
        return []
    page = template(state.url)
    return [
        _finding(
            "slow_page",
            state,
            ctx if ctx.case else Context(steps=[Step("goto", state.url)]),
            title=f"{page} takes {state.load_ms / 1000:.1f} s to load",
            expected=f"The page loads in under {ctx.slow_ms / 1000:.1f} s.",
            actual=f"Load time {state.load_ms:.0f} ms (measured twice, the faster run is reported).",
            signature=f"slow_page|{page}",
            path=page,
            evidence={"load_ms": round(state.load_ms)},
        )
    ]


def html_injection(state: PageState, ctx: Context) -> list[Finding]:
    if not (ctx.case and ctx.case.kind == "probe" and ctx.form) or PROBE_MARK not in state.html:
        return []
    action = path_of(ctx.form.action)
    label = _field_label(ctx)
    return [
        _finding(
            "html_injection",
            state,
            ctx,
            title=f'"{label}" input is rendered as HTML on {template(state.url)} (reflected HTML injection)',
            expected="The text is shown literally, with < and > escaped.",
            actual="The markup became a real element on the page, so a script or a fake login form could be "
            "injected the same way through a crafted link.",
            signature=f"html_injection|{action}|{ctx.case.field}",
            path=action,
            field=ctx.case.field,
            evidence={"payload": ctx.case.value},
        )
    ]


def invalid_input_accepted(state: PageState, ctx: Context) -> list[Finding]:
    if not (ctx.case and ctx.case.kind == "invalid" and ctx.form) or state.status >= 400:
        return []
    if ERROR_WORDS.search(state.text):
        return []
    action = path_of(ctx.form.action)
    label = _field_label(ctx)
    shown = short(ctx.case.value) if ctx.case.value else "(empty)"
    return [
        _finding(
            "invalid_input_accepted",
            state,
            ctx,
            title=f'Server accepts invalid values in "{label}" ({ctx.form.method} {action})',
            expected=f"The submission is rejected with a validation message because {ctx.case.description}.",
            actual=f'The form was accepted with "{shown}" and the user was taken to {path_of(state.url)} '
            f"({state.title or 'no title'}) with no error.",
            signature=f"invalid_input_accepted|{action}|{ctx.case.field}",
            path=action,
            field=ctx.case.field,
            evidence={"values": [shown]},
        )
    ]


def negative_amount(state: PageState, ctx: Context) -> list[Finding]:
    hits = sorted(set(m.group(0).strip() for m in MONEY_NEG.finditer(state.text)))
    if not hits:
        return []
    page = template(state.url)
    return [
        _finding(
            "negative_amount",
            state,
            ctx,
            title=f"Negative money amount shown on {page}: {hits[0]}",
            expected="Prices, subtotals and totals are never negative.",
            actual="The page shows " + ", ".join(hits[:5]),
            signature=f"negative_amount|{page}",
            path=page,
            evidence={"amounts": hits},
        )
    ]


def _number(cell: str) -> Decimal | None:
    m = _NUM.search(cell.replace("−", "-").replace("\u00a0", ""))
    if not m:
        return None
    raw = m.group(0)
    if raw.count(",") == 1 and "." not in raw and len(raw.split(",")[1]) == 2:
        raw = raw.replace(",", ".")  # 12,45 (decimal comma)
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


_QTY = re.compile(r"\b(?:qty|quantity|amount of items|count)\b|რაოდ", re.I)
_PRICE = re.compile(r"\b(?:price|unit|each)\b|ფას", re.I)
_LINE = re.compile(r"\b(?:subtotal|line total|total|sum|amount)\b|ჯამ", re.I)
_TOTAL_ROW = re.compile(r"^\s*(?:grand\s+)?total\b|^\s*(?:სულ|ჯამი)\b", re.I)


def table_math_errors(tables: list[list[list[str]]]) -> list[str]:
    """Checks price x qty = line total for each row and that the total row equals the sum of the rows above.

    Only tables whose header names a quantity, a price and a line-total column are checked.
    """
    problems = []
    for rows in tables:
        if len(rows) < 2:
            continue
        header = rows[0]
        qi = next((i for i, h in enumerate(header) if _QTY.search(h)), None)
        pi = next((i for i, h in enumerate(header) if _PRICE.search(h) and not _LINE.search(h)), None)
        li = next((i for i, h in reversed(list(enumerate(header))) if _LINE.search(h)), None)
        if qi is None or pi is None or li is None:
            continue
        running = Decimal(0)
        for row in rows[1:]:
            label = next((c for c in row if c.strip()), "")
            if _TOTAL_ROW.search(label):
                total = _number(row[-1])
                if total is not None and abs(total - running) > Decimal("0.005"):
                    problems.append(f"{label.strip()} shows {total}, but the rows above add up to {running}")
                continue
            if len(row) == len(header):
                qty, price, line = _number(row[qi]), _number(row[pi]), _number(row[li])
                if None not in (qty, price, line):
                    want = price * qty
                    if abs(want - line) > Decimal("0.005"):
                        problems.append(f'"{row[0]}": {price} x {qty} = {want}, but the row shows {line}')
                    running += line
                    continue
            value = _number(row[-1]) if row else None  # shipping, discount, tax...
            if value is not None:
                running += value
    return problems


def calculation_error(state: PageState, ctx: Context) -> list[Finding]:
    problems = table_math_errors(state.tables)
    if not problems:
        return []
    page = template(state.url)
    return [
        _finding(
            "calculation_error",
            state,
            ctx,
            title=f"Wrong arithmetic in the table on {page}",
            expected="Each line total equals price x quantity and the total equals the sum of the lines.",
            actual="; ".join(problems[:4]),
            signature=f"calculation_error|{page}",
            path=page,
            evidence={"mismatches": problems},
        )
    ]


ORACLES = [
    server_error,
    broken_link,
    failed_resources,
    console_errors,
    accessibility,
    slow_page,
    html_injection,
    invalid_input_accepted,
    negative_amount,
    calculation_error,
]


def run_oracles(state: PageState, ctx: Context) -> list[Finding]:
    findings: list[Finding] = []
    for oracle in ORACLES:
        findings.extend(oracle(state, ctx))
    return findings
