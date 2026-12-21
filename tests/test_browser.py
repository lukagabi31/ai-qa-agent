"""End to end in a real Chromium. Skipped when Playwright or its browser is not installed (CI installs both)."""

import pytest

from qaagent.agent import AgentConfig, QAAgent
from qaagent.drivers import DriverError, PlaywrightDriver
from qaagent.scoring import load_bugs, score

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def driver():
    try:
        d = PlaywrightDriver()
    except (DriverError, ImportError) as err:
        pytest.skip(f"no browser available: {err}")
    yield d
    d.close()


@pytest.fixture(scope="module")
def browser_runs(driver, buggy_url, fixed_url):
    buggy = QAAgent(driver, AgentConfig()).run(buggy_url + "/")
    fixed = QAAgent(driver, AgentConfig()).run(fixed_url + "/")
    return buggy, fixed


def test_browser_finds_every_rule_detectable_bug_including_js_errors(browser_runs):
    buggy, fixed = browser_runs
    sc = score(buggy.findings, load_bugs(), browser=True, llm=False, fixed_findings=fixed.findings)
    assert [b for b in sc.in_scope if not sc.found[b]] == []
    assert sc.found["SEED-12"], "the JavaScript error is only visible in a real browser"
    assert sc.false_positives == []


def test_browser_fixed_build_is_clean(browser_runs):
    _, fixed = browser_runs
    assert [f.title for f in fixed.findings] == []
    assert fixed.errors == []


def test_console_error_is_reported_once_for_all_book_pages(browser_runs):
    buggy, _ = browser_runs
    js = [f for f in buggy.findings if f.detector == "console_error"]
    assert len(js) == 1
    assert "renderReviews" in js[0].actual
    assert len(js[0].occurrences) >= 4  # the other book pages
