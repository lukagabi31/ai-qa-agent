"""Test inputs for forms: the classic manual-QA techniques (equivalence classes, boundary values, required
fields, long and special-character input, an HTML-injection probe), generated from each field's type and
constraints. One field changes per case while the others keep valid values, so a failure points at one field.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as _field

from .types import Field, Form

PROBE_ID = "qa7f3a"
PROBE = f'<i data-qa-probe="{PROBE_ID}">qa-probe</i>'
PROBE_MARK = f'<i data-qa-probe="{PROBE_ID}">'  # present in the page HTML only if the probe was not escaped
LONG_TEXT = ("A long input to check length handling. " * 16)[:600]
SPECIAL_TEXT = "O'Brien & Co. — ქართული ტექსტი 😀 <>\"%;"
INVALID_EMAIL = "not-an-email"

KINDS = ("valid", "invalid", "robustness", "probe")


@dataclass
class InputCase:
    kind: str  # valid: should be accepted; invalid: should be rejected; robustness/probe: must not break anything
    field: str  # the field under test, "" for the all-valid baseline
    value: str
    description: str  # what makes the value interesting, used in bug titles
    values: dict[str, str] = _field(default_factory=dict)  # everything that gets submitted
    source: str = "heuristic"  # heuristic | llm
    rationale: str = ""


_TEXTISH = {"text", "search", "textarea", "url", "tel", "password", ""}


def valid_value(f: Field) -> str:
    """A realistic valid value for a field, from its type, name and constraints."""
    name = f"{f.name} {f.label or ''}".lower()
    if f.kind == "hidden":
        return f.value
    if f.kind == "select":
        return f.value or next((o for o in f.options if o), "")
    if f.kind == "checkbox":
        return f.value or "on"
    if f.kind == "email" or "email" in name or "e-mail" in name:
        return "qa.agent@example.com"
    if f.kind == "number":
        lo = _num(f.min, 1)
        hi = _num(f.max, lo + 10)
        # a typical non-trivial value: more than one item exercises multiplication and rounding
        return str(int(min(max(3, lo), hi)))
    if f.kind == "tel" or "phone" in name:
        return "+995555123456"
    if f.kind == "url" or "website" in name:
        return "https://example.com"
    if f.kind == "date":
        return "2027-01-15"
    if f.kind == "password":
        return "Str0ng-Passw0rd!"
    if f.kind == "search" or name.strip() in ("q", "query", "s") or "search" in name:
        return "data"
    if "name" in name:
        return "Nino Beridze"
    if "address" in name:
        return "Rustaveli Ave 12, Tbilisi"
    if f.kind == "textarea" or "message" in name or "comment" in name:
        return "Hello, this is a test message from the QA agent."
    if f.maxlength and f.maxlength < 10:
        return "x" * f.maxlength
    return "Test value"


def _num(raw: str | None, default: float) -> float:
    try:
        return float(raw) if raw not in (None, "") else default
    except ValueError:
        return default


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else str(x)


def field_cases(f: Field) -> list[tuple[str, str, str]]:
    """(kind, value, description) cases for one field."""
    cases: list[tuple[str, str, str]] = []
    label = f.label or f.name
    if f.kind in ("hidden", "select", "checkbox", "radio", "file", "submit", "button"):
        return cases
    if f.required:
        cases.append(("invalid", "", f'"{label}" is left empty'))
    if f.kind == "email" or "email" in f.name.lower():
        cases.append(("invalid", INVALID_EMAIL, f'"{label}" is "{INVALID_EMAIL}"'))
        return cases
    if f.kind == "number":
        lo, hi = _num(f.min, float("nan")), _num(f.max, float("nan"))
        if lo == lo:  # not NaN
            cases.append(("invalid", _fmt(lo - 1), f'"{label}" is {_fmt(lo - 1)}, below the minimum {_fmt(lo)}'))
            if lo - 1 >= 0:
                cases.append(("invalid", "-1", f'"{label}" is negative (-1)'))
        else:
            cases.append(("robustness", "-1", f'"{label}" is negative (-1)'))
        if hi == hi:
            cases.append(("invalid", _fmt(hi + 1), f'"{label}" is {_fmt(hi + 1)}, above the maximum {_fmt(hi)}'))
        cases.append(("robustness", "999999999", f'"{label}" is very large (999999999)'))
        return cases
    if f.kind in _TEXTISH:
        cases.append(("robustness", LONG_TEXT, f'"{label}" is {len(LONG_TEXT)} characters long'))
        cases.append(("robustness", SPECIAL_TEXT, f'"{label}" contains an apostrophe, Georgian text and emoji'))
        if f.kind not in ("tel", "password", "url"):
            cases.append(("probe", PROBE, f'"{label}" contains HTML markup'))
    return cases


def generate_cases(form: Form) -> list[InputCase]:
    """Baseline first, then one case per (field, technique)."""
    base = {f.name: valid_value(f) for f in form.fields if f.name}
    cases = [InputCase("valid", "", "", "all fields have valid values", dict(base))]
    for f in form.fields:
        for kind, value, description in field_cases(f):
            cases.append(InputCase(kind, f.name, value, description, {**base, f.name: value}))
    return cases


def form_signature(form: Form) -> str:
    """Forms with the same method, action and fields are the same form (e.g. 'add to cart' on every book)."""
    from urllib.parse import urlparse

    path = re.sub(r"/\d+(?=/|$)", "/{id}", urlparse(form.action).path or "/")
    names = ",".join(sorted(f.name for f in form.fields if f.name))
    return f"{form.method} {path} [{names}]"
