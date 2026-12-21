# ai-qa-agent

[![CI](https://github.com/lukagabi31/ai-qa-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/lukagabi31/ai-qa-agent/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**An exploratory QA agent for websites.** Give it a URL: it browses the site in Chromium through Playwright,
clicks through every link, fills every form with the inputs a manual tester would try (empty required fields,
boundary values, invalid emails, long and special-character text, an HTML-injection probe), and checks each
result with a set of oracles: server errors, JavaScript errors, broken links and images, wrong arithmetic,
negative prices, invalid input that the server accepts, slow pages and accessibility problems. Every bug comes
out as a **Jira-ready ticket** (steps to reproduce, expected vs actual, severity, priority, evidence screenshot,
suggested fix) and as a **Playwright regression test** that fails until the bug is fixed.

With an API key, an LLM joins in: it plans extra business-logic tests per form, judges each result page, and
reads all pages together to find contradictions no rule can see. Every LLM claim must quote the page, so it
cannot report a bug that is not there.

```text
$ qa-agent demo --driver browser --repro
browser  pages  13  form tests  37  bugs  16  (critical 0, high 6, medium 5, low 5)  26.2 s
  BUG-001  high     Wrong arithmetic in the table on /cart
  BUG-002  high     "Search books" input is rendered as HTML on /search (reflected HTML injection)
  BUG-003  high     Negative money amount shown on /cart: -12.45 GEL
  BUG-004  high     POST /checkout returns HTTP 500 when "Full name" is left empty
  BUG-005  high     POST /contact returns HTTP 500 when "Message" is 600 characters long
  BUG-006  high     GET /search returns HTTP 500 when "Search books" contains an apostrophe, Georgian text and emoji
  BUG-007  medium   Link "Shipping policy" on / leads to a 404 page
  BUG-008  medium   JavaScript error on /book/{id}: Uncaught ReferenceError: renderReviews is not defined
  ...
recall 100% of the 15 bugs this setup can detect (88% of all 17) · precision 100% · 0 reports on the fixed build

$ qa-agent verify-repros
buggy build: 16/16 tests fail (expected: all)
fixed build: 16/16 tests pass (expected: all)
```

## Why

Exploratory testing finds the bugs scripted tests miss, but it is slow, and its results live in a tester's
notes. This agent automates the repeatable part of it, the way a QA engineer would do it by hand:

| Manual QA habit | What the agent does |
|---|---|
| Click every link, look at every page | Breadth-first crawl of the site in a real browser; every page goes through every oracle |
| Equivalence classes and boundary values | For each form field: valid value, empty required, below min, negative, above max, very large number |
| "What if I paste something weird?" | 600-character text, apostrophe + Georgian + emoji, an HTML probe |
| "Does the server validate, or only the browser?" | Browser validation is switched off before submitting, like sending the request from DevTools |
| Check the totals with a calculator | Price × quantity and the total row are recomputed with `Decimal` |
| Keep DevTools open | JavaScript exceptions and failed requests are captured |
| Accessibility smoke test | Missing alt text, unlabeled fields, missing titles, duplicate ids (WCAG references in the report) |
| Write a good bug report | Steps to reproduce, expected vs actual, severity, priority, component, evidence, suggested fix |
| Turn the bug into a regression test | A Playwright test per bug, verified to fail on the bug and pass on the fix |

## How it works

```mermaid
flowchart LR
    U[Start URL] --> C[Crawl<br/>same-origin links]
    C --> O[Oracles<br/>5xx · JS errors · broken links/images ·<br/>math · negative money · a11y · speed]
    C --> F[Distinct forms]
    F --> I[Test inputs<br/>valid · empty · boundaries ·<br/>long · special chars · HTML probe]
    L[LLM planner<br/>optional] -.-> I
    I -->|fresh session per case| S[Fill + submit<br/>in Chromium]
    S --> O
    S -.-> J[LLM judge<br/>optional, must quote the page]
    C -.-> R[LLM cross-page review<br/>optional]
    O --> T[Triage<br/>dedupe · merge · rank]
    J -.-> T
    R -.-> T
    T --> B[Bug reports<br/>Markdown · HTML · Jira JSON · Jira CSV]
    T --> P[Playwright<br/>regression tests]
```

1. **Crawl** (`agent.py`): breadth-first over same-origin links. Each distinct form is recorded once (the
   "Add to cart" form on every product page is one form).
2. **Test inputs** (`inputs.py`): one field changes per case, the others keep valid values, so a failure points
   at one field. Every case runs in a fresh browser context, so reproductions are short and independent.
3. **Oracles** (`oracles.py`): 14 rule-based detectors plus two LLM ones. Each is conservative: "accepted"
   needs a success page with no error wording, money needs a currency, slowness is confirmed by a second load.
4. **Triage**: signals with the same signature become one bug with every affected page listed.
5. **Output** (`report.py`, `repro.py`): reports, Jira payloads and regression tests.

Two drivers (`drivers.py`): **browser** (Playwright Chromium, the default) and **http** (standard library, no
JavaScript), which runs anywhere and is what the fast unit tests use.

## The demo site and the score

`qa-agent demo` starts a small bookshop (`src/qaagent/demo/server.py`) twice: a build with **17 seeded bugs**
and a build where each one is fixed. The agent explores both. Bugs found on the first build count towards
recall, anything reported on the second is a false positive.

| | browser driver | http driver | + LLM review |
|---|---:|---:|---:|
| Seeded bugs this setup can detect | 15 | 14 | 17 |
| Found | **15 (100%)** | **14 (100%)** | tested with a scripted model only |
| Reports that are real bugs (precision) | 100% | 100% | |
| Reports on the fixed build | **0** | **0** | |
| Generated regression tests: fail on bug / pass on fix | 16/16 · 16/16 | | |

The seeded bugs (`qa-agent bugs`):

| ID | Bug | Found by | Needs |
|---|---|---|---|
| SEED-01 | Footer link "Shipping policy" leads to a 404 | `broken_link` | |
| SEED-02 | Searching for a word with an apostrophe returns HTTP 500 | `server_error` | |
| SEED-03 | Search echoes the query unescaped (reflected HTML injection) | `html_injection` | |
| SEED-04 | Cart accepts quantity 0, −1 and 11 because the server trusts the browser's min/max | `invalid_input_accepted`, `negative_amount` | |
| SEED-05 | Line totals truncated instead of rounded (12.45 × 3 shows 37.34) | `calculation_error` | |
| SEED-06 | Checkout accepts `not-an-email` | `invalid_input_accepted` | |
| SEED-07 | Checkout with an empty name returns HTTP 500 | `server_error` | |
| SEED-08 | Contact form returns HTTP 500 above 500 characters | `server_error` | |
| SEED-09 | Catalog covers have no alt text | `missing_alt` | |
| SEED-10 | Newsletter field has no label | `unlabeled_input` | |
| SEED-11 | Cover image of book 4 is a 404 | `broken_image` | |
| SEED-12 | JavaScript error on every book page | `console_error` | browser |
| SEED-13 | About page takes 2.5 s | `slow_page` | |
| SEED-14 | Privacy page has no `<title>` | `missing_title` | |
| SEED-15 | Duplicate `id="promo"` on the home page | `duplicate_id` | |
| SEED-16 | A book costs 25.00 GEL in the catalog and 32.00 GEL on its own page | `llm_review` | LLM |
| SEED-17 | About says "open every day", Contact says "closed on Sundays" | `llm_review` | LLM |

SEED-16 and SEED-17 are there on purpose: no generic rule can know which of two prices is right. They show
where rules stop and why the LLM layer exists. A sample report from the
http driver is in [`reports/sample/report.md`](reports/sample/report.md) (the browser run's report, with
screenshots, is uploaded by CI as the `qa-agent-report` artifact), and the [methodology](docs/methodology.md) explains
every oracle, the scoring and the limitations.

## Quickstart

```bash
git clone https://github.com/lukagabi31/ai-qa-agent.git
cd ai-qa-agent
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,browser]"
python -m playwright install chromium

qa-agent demo --repro --out reports/latest   # explore both builds, score, write reports and tests
qa-agent verify-repros reports/latest/repro  # every test must fail on the bug and pass on the fix
qa-agent demo --driver http                  # no browser needed
pytest
```

Open `reports/latest/report.html`, or import `reports/latest/jira_import.csv` into Jira.

### Your own site

```bash
qa-agent explore https://staging.example.com --out reports/staging --project-key SHOP --repro
qa-agent explore https://www.example.com --read-only --delay 1 --max-pages 30   # no POST forms, slower
qa-agent explore https://staging.example.com --fail-on high                     # CI gate: exit 1 on high bugs
```

Only test sites you own or are allowed to test. `explore` submits forms; use `--read-only` wherever a
submission could have a real effect (orders, emails, payments).

### With an LLM

```bash
export OPENAI_API_KEY=...       # or ANTHROPIC_API_KEY / GEMINI_API_KEY
qa-agent demo --llm openai:gpt-4o-mini
qa-agent explore https://staging.example.com --llm anthropic:claude-haiku-4-5
ollama pull llama3.1 && qa-agent demo --llm ollama:llama3.1    # local, nothing leaves your machine
```

The LLM adds three things (`llm.py`):

- **Planner**: up to 3 extra test inputs per form, aimed at its business logic (a delivery date in the past,
  a quantity the page text says is not allowed).
- **Judge**: reads each page after a form submission and decides whether it shows a functional or content bug.
- **Cross-page review**: one call that reads all pages and looks for contradictions (prices, hours, terms).

Every judge and review finding must quote text that is really on the page; findings whose quote cannot be
found are dropped. LLM findings are labelled `needs-triage` in Jira and get no generated test.

## Output

| File | What it is |
|---|---|
| `report.md`, `report.html` | Summary, score (demo), and one Jira-style ticket per bug |
| `jira_issues.json` | One Jira REST v2 create-issue payload per bug (description in Jira wiki markup) |
| `jira_import.csv` | For Jira's CSV importer |
| `results.json` | Everything, machine-readable |
| `evidence/` | Full-page screenshot per bug (browser driver) or the page HTML (http driver) |
| `repro/test_regressions.py` | A Playwright regression test per bug |

A generated test looks like this:

```python
def test_bug_004_server_error(page):
    """BUG-004: POST /checkout returns HTTP 500 when "Full name" is left empty"""
    s = Session(page, BASE_URL, slow_ms=2000)
    s.goto('/checkout')
    s.submit(form=0, values={'name': '', 'email': 'qa.agent@example.com', 'phone': '+995555123456',
                             'address': 'Rustaveli Ave 12, Tbilisi'}, kind='valid', field='name')
    assert not s.bugs('server_error|/checkout|name'), "BUG-004 is still present"
```

## CI

The [workflow](.github/workflows/ci.yml) runs lint and the unit tests on Python 3.10–3.13 with the http driver,
then a browser job that installs Chromium and:

1. runs the browser end-to-end tests;
2. runs `qa-agent demo --driver browser --repro --min-recall 1.0 --max-false-positives 0`, so the build fails
   if the agent misses a bug it should find or reports one on the fixed build;
3. runs `qa-agent verify-repros`, so every generated test must fail on the buggy build and pass on the fixed one;
4. uploads the report, screenshots and tests as a build artifact.

## Project layout

```text
src/qaagent/
  agent.py      crawl, form testing, LLM steps, triage
  drivers.py    Playwright and HTTP drivers
  htmlparse.py  page model: links, images, forms, labels, tables
  inputs.py     test-input generation (boundaries, required, long, special, probe)
  oracles.py    the bug detectors
  llm.py        planner, judge, cross-page review; OpenAI, Anthropic, Gemini, Ollama
  report.py     Markdown, HTML, Jira JSON and CSV
  repro.py      Playwright regression tests and their verification
  scoring.py    recall and precision against seeded bugs
  demo/         the bookshop (buggy and fixed builds) and its bugs.yaml
docs/methodology.md
```

## Limitations

The demo proves the pipeline end to end on known bugs; it does not predict recall on a real application. Forms
built without a `<form>` element and multi-step flows are not explored; invalid-input detection relies on
English and Georgian error wording; and the LLM layer is tested with a scripted model, not measured with a real
one. Details in the [methodology](docs/methodology.md#limitations).

## License

MIT
