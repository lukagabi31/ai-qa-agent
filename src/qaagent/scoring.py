"""Scores a run against a ground-truth list of seeded bugs (see ``demo/bugs.yaml``)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as _field
from importlib import resources
from pathlib import Path

import yaml

from .types import Finding


@dataclass
class SeededBug:
    id: str
    title: str
    detectors: list[str]
    path: str
    field: str = ""
    keywords: list[str] = _field(default_factory=list)
    needs: str = ""  # "", "browser" or "llm"

    def matches(self, f: Finding) -> bool:
        if f.detector not in self.detectors or not re.search(self.path, f.path or ""):
            return False
        if self.field and f.field and f.field != self.field:
            return False
        if self.keywords:
            text = f"{f.title} {f.actual} {f.expected}".lower()
            return any(k.lower() in text for k in self.keywords)
        return True


def load_bugs(path: str | Path | None = None) -> list[SeededBug]:
    if path is None:
        raw = resources.files("qaagent.demo").joinpath("bugs.yaml").read_text(encoding="utf-8")
    else:
        raw = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or []
    bugs = []
    for item in data:
        bugs.append(
            SeededBug(
                id=item["id"],
                title=item["title"],
                detectors=list(item["detectors"]),
                path=item["path"],
                field=item.get("field", ""),
                keywords=[str(k) for k in item.get("keywords", [])],
                needs=item.get("needs", ""),
            )
        )
    return bugs


@dataclass
class Score:
    found: dict[str, list[str]]  # seeded bug id -> finding ids
    in_scope: list[str]  # seeded bugs this configuration can detect
    false_positives: list[str]  # finding ids on the buggy site that match no seeded bug
    fixed_site_findings: list[str]  # anything reported on the fixed site
    total_findings: int

    @property
    def recall_in_scope(self) -> float:
        hit = sum(1 for b in self.in_scope if self.found.get(b))
        return hit / len(self.in_scope) if self.in_scope else 0.0

    @property
    def recall_all(self) -> float:
        return sum(1 for ids in self.found.values() if ids) / len(self.found) if self.found else 0.0

    @property
    def precision(self) -> float:
        if not self.total_findings:
            return 1.0
        return (self.total_findings - len(self.false_positives)) / self.total_findings

    def to_dict(self) -> dict:
        return {
            "recall_in_scope": round(self.recall_in_scope, 3),
            "recall_all": round(self.recall_all, 3),
            "precision": round(self.precision, 3),
            "found": self.found,
            "in_scope": self.in_scope,
            "false_positives": self.false_positives,
            "fixed_site_findings": self.fixed_site_findings,
        }


def score(
    findings: list[Finding],
    bugs: list[SeededBug],
    *,
    browser: bool,
    llm: bool,
    fixed_findings: list[Finding] | None = None,
) -> Score:
    found: dict[str, list[str]] = {b.id: [] for b in bugs}
    fps = []
    for f in findings:
        bug = next((b for b in bugs if b.matches(f)), None)
        if bug is None:
            fps.append(f.id)
            continue
        f.matched_bug = bug.id
        found[bug.id].append(f.id)
    in_scope = [b.id for b in bugs if (b.needs != "browser" or browser) and (b.needs != "llm" or llm)]
    return Score(
        found=found,
        in_scope=in_scope,
        false_positives=fps,
        fixed_site_findings=[f"{f.id} {f.title}" for f in (fixed_findings or [])],
        total_findings=len(findings),
    )
