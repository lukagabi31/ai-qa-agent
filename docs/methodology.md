# Methodology

How the agent explores, how it decides that something is a bug, how it is measured, and where it can be wrong.

## Exploration

1. **Crawl.** Breadth-first over links on the same origin as the start URL, up to `--max-pages`. Every page
   goes through every oracle. Each distinct form is recorded once: forms with the same method, action
   (numbers in the path count as one) and field names are the same form, so "Add to cart" on 500 product
   pages is tested once.
2. **Form testing.** For each distinct form, every test case runs in a **fresh browser context** (new cookies,
   empty cart), so one case cannot leak state into the next and every bug has a short, self-contained
   reproduction. The agent opens the page, fills the form, submits it and runs the oracles on the result.
3. **LLM steps (optional).** With `--llm`, a model plans extra cases per form, judges every result page, and
   reviews all crawled pages together once for contradictions.
4. **Triage.** Raw signals are grouped by signature, merged (affected pages and rejected values are
   collected), ranked by severity and numbered.

### Test inputs

One field changes per case while all other fields keep valid values, so a failure points at one field.
Valid values follow each field's type, name and constraints (an email field gets an email address, a number
field with `min=1 max=10` gets 3).

| Technique | Values | Kind | Pass condition |
|---|---|---|---|
| Baseline | all fields valid | valid | no oracle fires |
| Required field | empty | invalid | rejected with a message, or 4xx |
| Format | `not-an-email` for email fields | invalid | rejected |
| Boundary values | min − 1, −1 (if min ≥ 1), max + 1 | invalid | rejected |
| Large number | 999999999 | robustness | no 5xx, no broken page |
| Long text | 600 characters | robustness | no 5xx |
| Special characters | apostrophe, `&`, Georgian text, emoji, `<>"%;` | robustness | no 5xx |
| HTML probe | `<i data-qa-probe="qa7f3a">qa-probe</i>` | probe | the markup is escaped |

The probe is harmless markup, not a script: if it comes back as a real element, the page would also render
`<script>` or a fake login form. The agent never sends attack payloads beyond that.

**Client-side validation is switched off before submitting** (`form.noValidate = true`). The point is to test
the server: `required`, `min` and `type=email` in the browser are a convenience for users and are skipped by
anyone sending the request directly. This is what a tester does with DevTools or Postman.

## Oracles

| Detector | Severity | Fires when | Reference |
|---|---|---|---|
| `server_error` | high | Any response is 5xx | OWASP A05 (unhandled errors) |
| `html_injection` | high | The probe comes back unescaped | OWASP A03 (XSS) |
| `calculation_error` | high | In a table with quantity, price and line-total columns: price × qty ≠ line total, or the total row ≠ the sum of the rows above | |
| `negative_amount` | high | A negative number with a currency sign or code is shown | |
| `invalid_input_accepted` | medium | An *invalid* case gets a 2xx/3xx page with no error wording on it | |
| `broken_link` | medium | A link on the site leads to a 4xx page | |
| `console_error` | medium | A JavaScript exception or `console.error` (browser driver only) | |
| `slow_page` | medium | Load time above `--slow-ms` (2000 ms), confirmed by a second load | |
| `broken_image` / `failed_request` | low / medium | A sub-resource of the page returns 4xx/5xx or fails | |
| `missing_alt` | low | `<img>` without an `alt` attribute (empty `alt=""` is correct for decoration) | WCAG 1.1.1 |
| `unlabeled_input` | low | A field with no `<label>`, `aria-label` or `aria-labelledby` (a placeholder is not a label) | WCAG 1.3.1, 4.1.2 |
| `missing_title` | low | Empty or missing `<title>` | WCAG 2.4.2 |
| `duplicate_id` | low | The same `id` twice on a page | |
| `llm_judge` | model's call | The model flags a result page and quotes the proof | |
| `llm_review` | model's call | The model finds two pages that contradict each other and quotes both | |

Design choices that keep false positives down:

- **"Accepted" needs evidence.** An invalid input counts as accepted only if the response is not an error
  status *and* the page has no error wording (`error`, `invalid`, `must`, `required`, `please enter`…, plus
  Georgian equivalents). A site that rejects bad input silently would be missed rather than misreported.
- **Money needs a currency.** `-12.45 GEL` is a negative amount; `+995-555-12.45` or `-12.45 degrees` are not.
- **Table arithmetic only runs on tables that name a quantity, a price and a line-total column**, and uses
  `Decimal`, so it is not fooled by the same float errors it looks for.
- **Slowness is confirmed.** A page over the budget is loaded again and the faster time is used.
- **Browser noise is filtered.** "Failed to load resource" console messages are dropped because the network
  listener already reports the same request with its URL and status; the favicon is ignored.
- **LLM claims must quote the page.** The judge must copy a sentence from the page that proves the bug and the
  review must quote both pages. If the quote is not on the page (after whitespace and case folding), the
  finding is dropped as a hallucination. The model can add findings but cannot invent them.

## Deduplication

Each finding has a signature: detector + where it happened + the field, e.g. `server_error|/checkout|name`
or `console_error|/book/{id}|Uncaught ReferenceError: renderReviews is not defined`. Findings with the same
signature are one bug: the report keeps the shortest reproduction, lists the other pages under "Also seen on"
and merges the evidence (for example every out-of-range quantity the server accepted).

## Bug reports

Every bug gets: summary, severity, Jira priority (critical → Highest … low → Low), component (first path
segment), numbered steps to reproduce, expected and actual result, environment, OWASP or WCAG reference where
one applies, evidence (a full-page screenshot with the browser driver, the HTML with the HTTP driver) and a
suggested fix. Output formats:

- `report.md`, `report.html`: for people.
- `jira_issues.json`: one Jira REST v2 create-issue payload per bug (`fields.project`, `issuetype: Bug`,
  `priority`, `labels`, `components`, description in Jira wiki markup). Post each `fields` object to
  `/rest/api/2/issue` with your project key (`--project-key`).
- `jira_import.csv`: for Jira's CSV importer (Summary, Issue Type, Priority, Labels, Component, Description).
- `results.json`: everything, machine-readable.

## Regression tests

With `--repro`, each rule-based bug becomes a Playwright test that replays the steps and asserts that the
same oracle no longer fires. `qa-agent verify-repros` runs them twice: against the buggy build every test must
fail (the bug reproduces), against the fixed build every test must pass (the test is not flaky and the fix is
recognized). CI enforces both. LLM findings get no generated test, because their oracle is a model's opinion.

## Measuring the agent

The bundled bookshop has 17 seeded bugs (`src/qaagent/demo/bugs.yaml`) and a fixed build where each one is
corrected. The agent runs on both:

- **Recall (in scope)**: seeded bugs found / seeded bugs this configuration can detect. JavaScript errors need
  the browser driver; two content contradictions need an LLM.
- **Precision**: reports on the buggy build that match a seeded bug / all reports there.
- **False positives on the fixed build**: everything reported on a site where every seeded bug is fixed.

A finding matches a seeded bug when its detector is one of the bug's accepted detectors and its path (page
template, form action or resource) and field match. Two seeded bugs can be found by two detectors each (an
out-of-range quantity is both "invalid input accepted" and "negative amount on the cart"); both reports count
as correct.

## Limitations

- **The demo site is small and the seeded bugs are known.** 100% on it shows the oracles work end to end; it
  does not predict recall on a real application, where many bugs are in business logic no generic rule knows.
  That is what the LLM judge is for, and it was not measured here (no API key was used; the LLM path is tested
  with a scripted model only).
- **Form discovery is markup-based.** Forms built entirely in JavaScript without a `<form>` element, and
  multi-step flows (wizard, payment redirect), are not explored. Single-page apps are crawled only through real
  links.
- **Error detection is English and Georgian wording.** A site that rejects invalid input with an error message
  in another language would be reported as accepting it.
- **One field at a time.** Bugs that need two fields to interact (start date after end date) are only reached
  through LLM-planned cases.
- **Read-only and politeness.** `explore` submits forms by default. Use `--read-only` (no POST forms) and
  `--delay` on any site where a submission could have a real effect, and only test sites you own or are allowed
  to test.
