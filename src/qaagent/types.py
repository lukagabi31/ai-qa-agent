"""Plain data types shared by the drivers, the planner, the oracles and the reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from dataclasses import field as _field
from typing import Any

SEVERITIES = ("critical", "high", "medium", "low")
SEVERITY_WEIGHT = {"critical": 10, "high": 7, "medium": 4, "low": 1}
# Jira priority that a finding of this severity gets by default.
PRIORITY = {"critical": "Highest", "high": "High", "medium": "Medium", "low": "Low"}


@dataclass
class Link:
    href: str  # absolute URL
    text: str


@dataclass
class Image:
    src: str  # absolute URL
    alt: str | None  # None when the attribute is missing; "" is a valid decorative image


@dataclass
class Field:
    name: str
    kind: str  # text, email, number, tel, password, textarea, select, hidden, checkbox, ...
    required: bool = False
    label: str | None = None  # accessible name: <label>, aria-label or aria-labelledby
    value: str = ""
    options: list[str] = _field(default_factory=list)
    min: str | None = None
    max: str | None = None
    maxlength: int | None = None
    pattern: str | None = None


@dataclass
class Form:
    action: str  # absolute URL
    method: str  # GET or POST
    fields: list[Field]
    submit_text: str = ""
    index: int = 0  # position on the page, used to build selectors

    @property
    def visible_fields(self) -> list[Field]:
        return [f for f in self.fields if f.kind not in ("hidden", "submit", "button", "reset", "image")]


@dataclass
class PageState:
    """What the agent observes after an action."""

    url: str
    status: int
    title: str
    text: str  # visible text, whitespace-collapsed
    html: str
    links: list[Link] = _field(default_factory=list)
    images: list[Image] = _field(default_factory=list)
    forms: list[Form] = _field(default_factory=list)
    unlabeled_inputs: list[str] = _field(default_factory=list)
    duplicate_ids: list[str] = _field(default_factory=list)
    tables: list[list[list[str]]] = _field(default_factory=list)  # tables -> rows -> cells (text)
    console_errors: list[str] = _field(default_factory=list)  # browser only
    failed_requests: list[tuple[str, int]] = _field(default_factory=list)  # (url, status) of sub-resources
    load_ms: float = 0.0
    driver: str = ""


@dataclass
class Step:
    """One user-visible action. A list of steps is both the bug's reproduction and the generated repro test."""

    action: str  # goto | fill | select | submit | click
    url: str = ""  # goto: the URL; submit: the form action
    form: int = 0  # form index on the page
    field: str = ""
    value: str = ""
    text: str = ""  # human description
    label: str = ""  # the field's visible label, used in descriptions

    def describe(self) -> str:
        if self.text:
            return self.text
        if self.action == "goto":
            return f"Open {self.url}"
        if self.action == "fill":
            shown = self.value if len(self.value) <= 60 else f"{self.value[:40]}… ({len(self.value)} characters)"
            name = self.label or self.field
            return f'Enter "{shown}" in "{name}"' if self.value else f'Leave "{name}" empty'
        if self.action == "select":
            return f'Choose "{self.value}" in "{self.label or self.field}"'
        if self.action == "submit":
            return "Submit the form"
        return f"Click {self.value or self.url}"


@dataclass
class Finding:
    """A deduplicated bug candidate."""

    detector: str
    severity: str
    title: str
    expected: str
    actual: str
    url: str
    signature: str
    path: str = ""  # page template, form action or resource path; what the ground truth matches on
    field: str = ""  # form field the bug is tied to, if any
    steps: list[Step] = _field(default_factory=list)
    evidence: dict[str, Any] = _field(default_factory=dict)
    occurrences: list[str] = _field(default_factory=list)  # other URLs where the same bug showed up
    owasp: str = ""
    wcag: str = ""
    fix: str = ""
    id: str = ""
    component: str = ""
    matched_bug: str = ""  # filled by scoring against a ground-truth manifest

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
