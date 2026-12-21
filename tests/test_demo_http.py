"""End to end on the demo bookshop with the no-JavaScript driver (runs everywhere, no browser needed)."""

import csv
import json

from qaagent.agent import AgentConfig, QAAgent
from qaagent.drivers import HttpDriver
from qaagent.report import write_all
from qaagent.repro import write_repros
from qaagent.scoring import load_bugs, score


def test_finds_every_bug_the_http_driver_can_see(http_buggy_run, http_fixed_run):
    bugs = load_bugs()
    sc = score(http_buggy_run.findings, bugs, browser=False, llm=False, fixed_findings=http_fixed_run.findings)
    missed = [b for b in sc.in_scope if not sc.found[b]]
    assert missed == []
    assert sc.false_positives == []
    assert "SEED-12" not in sc.in_scope  # needs JavaScript
    assert {"SEED-16", "SEED-17"} - set(sc.in_scope) == {"SEED-16", "SEED-17"}  # need the LLM


def test_fixed_build_is_clean(http_fixed_run):
    assert [f.title for f in http_fixed_run.findings] == []
    assert http_fixed_run.errors == []


def test_findings_are_deduplicated_and_ranked(http_buggy_run):
    sigs = [f.signature for f in http_buggy_run.findings]
    assert len(sigs) == len(set(sigs))
    weights = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    order = [weights[f.severity] for f in http_buggy_run.findings]
    assert order == sorted(order, reverse=True)
    qty = next(f for f in http_buggy_run.findings if f.detector == "invalid_input_accepted" and f.field == "qty")
    assert set(qty.evidence["values"]) == {"0", "-1", "11"}


def test_read_only_mode_does_not_submit_post_forms(buggy_url):
    run = QAAgent(HttpDriver(), AgentConfig(read_only=True)).run(buggy_url + "/")
    assert all(path in ("/search",) for path in {f.path for f in run.findings if f.field})


def test_reports_and_jira_exports(http_buggy_run, tmp_path):
    bugs = load_bugs()
    sc = score(http_buggy_run.findings, bugs, browser=False, llm=False)
    write_all(http_buggy_run, tmp_path, project_key="SHOP", score=sc, bugs=bugs)
    issues = json.loads((tmp_path / "jira_issues.json").read_text())
    assert len(issues) == len(http_buggy_run.findings)
    first = issues[0]["fields"]
    assert first["project"] == {"key": "SHOP"} and first["issuetype"] == {"name": "Bug"}
    assert "h3. Steps to reproduce" in first["description"] and "# Open /" in first["description"]
    rows = list(csv.DictReader((tmp_path / "jira_import.csv").open(encoding="utf-8")))
    assert len(rows) == len(issues) and rows[0]["Issue Type"] == "Bug"
    md = (tmp_path / "report.md").read_text()
    assert "Recall (bugs this configuration can detect) | **100%**" in md
    assert "1. Open /book/1" in md  # steps use paths, the random port only appears in the environment line


def test_generated_regression_tests_compile(http_buggy_run, tmp_path):
    names = write_repros(http_buggy_run.findings, http_buggy_run.start_url, tmp_path)
    assert len(names) == len(http_buggy_run.findings)
    compile((tmp_path / "test_regressions.py").read_text(), "test_regressions.py", "exec")
