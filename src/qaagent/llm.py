"""Optional LLM layer: a test planner, a page judge and a cross-page consistency review.

The rule-based agent works without any of this. With a model configured, the LLM

* **plans** extra test inputs for each form from the page's own context (``plan_cases``),
* **judges** each page the agent reaches after submitting a form (``judge_page``), and
* **reviews** the crawled pages together for contradictions no single-page rule can see (``review_site``).

Every claim the model makes must quote text that is really on the page. Quotes that cannot be found are
treated as hallucinations and the finding is dropped, so the model can add findings but cannot invent them.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as _field
from typing import Protocol

from .inputs import KINDS, InputCase
from .types import Form, PageState


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


# --------------------------------------------------------------------------- providers


def _post_json(url: str, headers: dict[str, str], body: dict, timeout: float = 120) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - configured endpoints only
        return json.loads(resp.read().decode())


def _key(var: str) -> str:
    value = os.environ.get(var)
    if not value:
        raise LLMError(f"set {var} to use this model")
    return value


@dataclass
class OpenAICompatible:
    """OpenAI Chat Completions or any compatible server (Ollama, vLLM, LM Studio)."""

    model: str
    vendor: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    key_env: str | None = "OPENAI_API_KEY"

    @property
    def name(self) -> str:
        return f"{self.vendor}:{self.model}"

    def complete(self, system: str, user: str) -> str:
        headers = {"Authorization": f"Bearer {_key(self.key_env)}"} if self.key_env else {}
        data = _post_json(
            f"{self.base_url.rstrip('/')}/chat/completions",
            headers,
            {
                "model": self.model,
                "temperature": 0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
        )
        return data["choices"][0]["message"]["content"] or ""


@dataclass
class Anthropic:
    model: str

    @property
    def name(self) -> str:
        return f"anthropic:{self.model}"

    def complete(self, system: str, user: str) -> str:
        data = _post_json(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": _key("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"},
            {
                "model": self.model,
                "max_tokens": 2048,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
        )
        return "".join(block.get("text", "") for block in data["content"])


@dataclass
class Gemini:
    model: str

    @property
    def name(self) -> str:
        return f"gemini:{self.model}"

    def complete(self, system: str, user: str) -> str:
        data = _post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            {"x-goog-api-key": _key("GEMINI_API_KEY")},
            {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
            },
        )
        parts = data["candidates"][0]["content"].get("parts", [])
        return "".join(p.get("text", "") for p in parts)


@dataclass
class Scripted:
    """Canned answers for tests: a list replayed in order, or a function of (system, user)."""

    answers: list[str] = _field(default_factory=list)
    responder: Callable[[str, str], str] | None = None
    name: str = "scripted:test"
    prompts: list[tuple[str, str]] = _field(default_factory=list)

    def complete(self, system: str, user: str) -> str:
        self.prompts.append((system, user))
        if self.responder is not None:
            return self.responder(system, user)
        return self.answers.pop(0) if self.answers else "{}"


def get_llm(spec: str) -> LLM:
    vendor, _, model = spec.partition(":")
    if not model:
        raise LLMError(f"model spec must look like 'vendor:model', got {spec!r}")
    if vendor == "openai":
        return OpenAICompatible(model, base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    if vendor == "ollama":
        url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1")
        return OpenAICompatible(model, vendor="ollama", base_url=url, key_env=None)
    if vendor == "anthropic":
        return Anthropic(model)
    if vendor == "gemini":
        return Gemini(model)
    raise LLMError(f"unknown vendor {vendor!r} (use openai, anthropic, gemini or ollama)")


# --------------------------------------------------------------------------- helpers


def extract_json(text: str) -> dict:
    """The first JSON object in a reply, tolerating ```json fences and chatter around it."""
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return {}


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_found(quote: str, *texts: str) -> bool:
    q = _squash(quote)
    return len(q) >= 4 and any(q in _squash(t) for t in texts)


def describe_form(form: Form) -> str:
    lines = [f"form #{form.index}: {form.method} {form.action} (button: {form.submit_text or 'Submit'})"]
    for f in form.visible_fields:
        bits = [f.kind]
        if f.required:
            bits.append("required")
        for attr in ("min", "max", "maxlength", "pattern"):
            if getattr(f, attr) not in (None, ""):
                bits.append(f"{attr}={getattr(f, attr)}")
        if f.options:
            bits.append("options=" + "|".join(f.options[:8]))
        lines.append(f"  - {f.name} ({', '.join(bits)}) label: {f.label or '-'}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- planner

PLANNER_SYSTEM = """You are a senior manual QA engineer planning exploratory tests for one web form.
The rule-based agent already tries: valid values, empty required fields, invalid emails, numbers just outside
min/max, 600-character text, special characters and an HTML probe. Suggest up to {n} ADDITIONAL test inputs that
target this form's business logic (e.g. dates in the past, mismatched fields, unrealistic but well-formed values,
values the page text says are not allowed). Change one field per test. Never use real personal data, never
target anything outside this form.
Reply with JSON only:
{{"tests": [{{"field": "<name>", "value": "<string>", "kind": "invalid|robustness|valid",
 "why": "<what the test checks>", "description": "<the value in a few words, e.g. 'a delivery date in the past'>"}}]}}
kind=invalid means the server should reject it; robustness means it may be accepted or rejected but must not
break anything."""


def plan_cases(llm: LLM, state: PageState, form: Form, base: dict[str, str], n: int = 3) -> list[InputCase]:
    user = (
        f"Page: {state.url}\nTitle: {state.title}\nVisible text (truncated):\n{state.text[:2500]}\n\n"
        f"{describe_form(form)}"
    )
    data = extract_json(llm.complete(PLANNER_SYSTEM.format(n=n), user))
    names = {f.name for f in form.visible_fields}
    cases = []
    for t in data.get("tests", [])[:n]:
        if not isinstance(t, dict) or t.get("field") not in names or t.get("kind") not in KINDS:
            continue
        value = str(t.get("value", ""))[:2000]
        cases.append(
            InputCase(
                kind=t["kind"],
                field=t["field"],
                value=value,
                description=str(t.get("description") or f'"{t["field"]}" is "{value[:40]}"')[:120],
                values={**base, t["field"]: value},
                source="llm",
                rationale=str(t.get("why", ""))[:300],
            )
        )
    return cases


# --------------------------------------------------------------------------- judge

JUDGE_SYSTEM = """You are a QA engineer reviewing the page a website showed after a test action.
Decide whether the page shows a FUNCTIONAL or CONTENT bug that a tester would file, for example: wrong
calculation, wrong item or price, a success message after invalid input, an error that leaks internals,
broken or contradictory text. Ignore style, wording preferences and things you cannot verify from the text.
Reply with JSON only:
{"bug": true|false, "title": "<one-line bug title>", "severity": "critical|high|medium|low",
 "expected": "<what should happen>", "actual": "<what happened>",
 "quote": "<an exact sentence copied from the page text that proves it>"}"""


@dataclass
class Verdict:
    title: str
    severity: str
    expected: str
    actual: str
    quote: str


def judge_page(llm: LLM, state: PageState, action: str, intent: str, before: PageState | None = None) -> Verdict | None:
    user = (
        f"Test action: {action}\nWhy: {intent}\n\n"
        + (f"Page before the action ({before.url}), text:\n{before.text[:1500]}\n\n" if before else "")
        + f"Page after the action ({state.url}, HTTP {state.status}), text:\n{state.text[:3000]}"
    )
    data = extract_json(llm.complete(JUDGE_SYSTEM, user))
    if not data.get("bug"):
        return None
    quote = str(data.get("quote", ""))
    if not quote_found(quote, state.text, before.text if before else ""):
        return None  # unsupported claim: dropped
    severity = data.get("severity") if data.get("severity") in ("critical", "high", "medium", "low") else "medium"
    return Verdict(
        title=str(data.get("title", "Bug found by the LLM judge"))[:160],
        severity=severity,
        expected=str(data.get("expected", ""))[:500],
        actual=str(data.get("actual", ""))[:500],
        quote=quote[:300],
    )


# --------------------------------------------------------------------------- cross-page review

REVIEW_SYSTEM = """You are a QA engineer reading every page of a small website at once.
Find statements that CONTRADICT each other across pages (different prices for the same product, different
opening hours, different shipping terms, a link text that promises something the target page does not
have...). Only report real contradictions between two quotes; do not report style issues.
Reply with JSON only:
{"issues": [{"title": "<one line>", "severity": "high|medium|low",
  "page_a": "<url>", "quote_a": "<exact text from page_a>",
  "page_b": "<url>", "quote_b": "<exact text from page_b>",
  "expected": "<what should be true>"}]}"""


@dataclass
class Contradiction:
    title: str
    severity: str
    page_a: str
    quote_a: str
    page_b: str
    quote_b: str
    expected: str


def review_site(llm: LLM, pages: list[PageState], per_page: int = 1200) -> list[Contradiction]:
    body = "\n\n".join(f"=== {p.url} ({p.title})\n{p.text[:per_page]}" for p in pages if p.status < 400)
    data = extract_json(llm.complete(REVIEW_SYSTEM, body[:60000]))
    by_url = {p.url: p.text for p in pages}
    out = []
    for issue in data.get("issues", []):
        if not isinstance(issue, dict):
            continue
        a, b = str(issue.get("page_a", "")), str(issue.get("page_b", ""))
        qa, qb = str(issue.get("quote_a", "")), str(issue.get("quote_b", ""))
        if not (quote_found(qa, by_url.get(a, "")) and quote_found(qb, by_url.get(b, ""))):
            continue  # unsupported claim: dropped
        sev = issue.get("severity") if issue.get("severity") in ("high", "medium", "low") else "medium"
        out.append(
            Contradiction(
                str(issue.get("title", ""))[:160], sev, a, qa[:300], b, qb[:300], str(issue.get("expected", ""))[:300]
            )
        )
    return out
