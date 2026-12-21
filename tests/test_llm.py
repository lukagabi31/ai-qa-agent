"""The LLM layer, tested with a scripted model: parsing, validation and the hallucination guard."""

import json

from qaagent.agent import AgentConfig, QAAgent
from qaagent.drivers import HttpDriver
from qaagent.llm import JUDGE_SYSTEM, PLANNER_SYSTEM, REVIEW_SYSTEM, Scripted, extract_json, judge_page, plan_cases
from qaagent.scoring import load_bugs, score
from qaagent.types import Field, Form, PageState

FORM = Form("http://site.test/book", "POST", [Field("date", "date", label="Arrival"), Field("guests", "number")])


def page(text, url="http://site.test/p"):
    return PageState(url=url, status=200, title="T", text=text, html="")


def test_extract_json_tolerates_fences_and_chatter():
    assert extract_json('Sure!\n```json\n{"a": {"b": 1}}\n```\nDone') == {"a": {"b": 1}}
    assert extract_json("no json here") == {}
    assert extract_json('{broken} then {"ok": true}') == {"ok": True}


def test_planner_keeps_only_valid_fields_and_kinds():
    answer = json.dumps(
        {
            "tests": [
                {
                    "field": "date",
                    "value": "2020-01-01",
                    "kind": "invalid",
                    "why": "past date",
                    "description": "a past date",
                },
                {"field": "password", "value": "x", "kind": "invalid"},  # no such field
                {"field": "guests", "value": "2", "kind": "maybe"},  # unknown kind
            ]
        }
    )
    llm = Scripted([answer])
    cases = plan_cases(llm, page("Book a room"), FORM, {"date": "2027-01-15", "guests": "2"})
    assert [(c.field, c.value, c.source) for c in cases] == [("date", "2020-01-01", "llm")]
    assert cases[0].values == {"date": "2020-01-01", "guests": "2"}
    assert "form #0" in llm.prompts[0][1]


def test_judge_drops_claims_whose_quote_is_not_on_the_page():
    real = json.dumps(
        {
            "bug": True,
            "title": "Total ignores discount",
            "severity": "high",
            "expected": "e",
            "actual": "a",
            "quote": "Total: 120.00 GEL",
        }
    )
    invented = json.dumps({"bug": True, "title": "Wrong VAT", "quote": "VAT 25%"})
    after = page("Discount 20% applied. Total: 120.00 GEL")
    assert judge_page(Scripted([real]), after, "submit", "why").title == "Total ignores discount"
    assert judge_page(Scripted([invented]), after, "submit", "why") is None
    assert judge_page(Scripted(['{"bug": false}']), after, "submit", "why") is None


def test_agent_with_llm_finds_the_semantic_bugs_and_ignores_hallucinations(buggy_url):
    def responder(system, user):
        if system == REVIEW_SYSTEM:
            return json.dumps(
                {
                    "issues": [
                        {
                            "title": "Price of Mestia Trail Guide differs between catalog and book page",
                            "severity": "medium",
                            "page_a": f"{buggy_url}/book/3",
                            "quote_a": "Price: 32.00 GEL",
                            "page_b": f"{buggy_url}/catalog",
                            "quote_b": "Mestia Trail Guide 25.00 GEL",
                            "expected": "One price",
                        },
                        {
                            "title": "Opening hours contradict each other",
                            "severity": "low",
                            "page_a": f"{buggy_url}/about",
                            "quote_a": "We are open every day, 10:00-20:00.",
                            "page_b": f"{buggy_url}/contact",
                            "quote_b": "Closed on Sundays.",
                            "expected": "Same hours",
                        },
                        {
                            "title": "Made-up contradiction",
                            "page_a": f"{buggy_url}/about",
                            "quote_a": "Founded in 1890",
                            "page_b": f"{buggy_url}/contact",
                            "quote_b": "Founded in 1990",
                        },
                    ]
                }
            )
        if system == JUDGE_SYSTEM:
            return '{"bug": false}'
        assert system.startswith(PLANNER_SYSTEM[:40])
        return '{"tests": []}'

    run = QAAgent(HttpDriver(), AgentConfig(llm=Scripted(responder=responder), max_cases=60)).run(buggy_url + "/")
    reviews = [f for f in run.findings if f.detector == "llm_review"]
    assert len(reviews) == 2 and not any("Made-up" in f.title for f in reviews)
    sc = score(run.findings, load_bugs(), browser=False, llm=True)
    assert sc.found["SEED-16"] and sc.found["SEED-17"]
    assert sc.false_positives == []
