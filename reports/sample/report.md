# ai-qa-agent report

Target: `http://127.0.0.1:37393/` · started 2026-12-21T07:47:29+00:00

| Driver | LLM | Pages | Forms | Test cases | Raw signals | Bugs | critical | high | medium | low | Time |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| http | none | 13 | 5 | 37 | 19 | 15 | 0 | 6 | 4 | 5 | 5.3 s |

Fixed build of the same site:

| Driver | LLM | Pages | Forms | Test cases | Raw signals | Bugs | critical | high | medium | low | Time |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| http | none | 13 | 5 | 37 | 0 | 0 | 0 | 0 | 0 | 0 | 0.3 s |

## Score against the seeded bugs

| Metric | Value |
|---|---|
| Recall (bugs this configuration can detect) | **100%** (14/14) |
| Recall (all 17 seeded bugs) | 82% |
| Precision on the buggy build | 100% (15/15 reports are real bugs) |
| Reports on the fixed build (false positives) | 0 |

| Seeded bug | Needs | Found as |
|---|---|---|
| SEED-01 Footer link "Shipping policy" leads to a 404 page | - | BUG-007 |
| SEED-02 Searching for a word with an apostrophe returns HTTP 500 | - | BUG-006 |
| SEED-03 Search echoes the query without escaping (reflected HTML injection) | - | BUG-002 |
| SEED-04 Cart accepts quantities outside 1-10 (negative, zero, huge) because the server trusts the browser | - | BUG-003, BUG-008 |
| SEED-05 Cart line totals are truncated instead of rounded (12.45 x 3 shows 37.34) | - | BUG-001 |
| SEED-06 Checkout accepts an invalid email address | - | BUG-009 |
| SEED-07 Checkout with an empty name returns HTTP 500 | - | BUG-004 |
| SEED-08 Contact form returns HTTP 500 for messages longer than 500 characters | - | BUG-005 |
| SEED-09 Book covers in the catalog have no alt text | - | BUG-013 |
| SEED-10 Newsletter email field has no label | - | BUG-015 |
| SEED-11 Cover image of book 4 is missing (404) | - | BUG-011 |
| SEED-12 JavaScript error on every book page (renderReviews is not defined) | browser | not in scope (browser) |
| SEED-13 About page takes 2.5 seconds to load | - | BUG-010 |
| SEED-14 Privacy page has no <title> | - | BUG-014 |
| SEED-15 Two elements on the home page share id="promo" | - | BUG-012 |
| SEED-16 Mestia Trail Guide costs 25.00 GEL in the catalog but 32.00 GEL on its own page | llm | not in scope (llm) |
| SEED-17 Opening hours contradict each other (About says every day, Contact says closed on Sundays) | llm | not in scope (llm) |

## Bug reports

### BUG-001 · Wrong arithmetic in the table on /cart

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| high | High | cart | `calculation_error` | SEED-05 |

**Steps to reproduce**

1. Open /book/1
2. Enter "3" in "Quantity"
3. Click "Add to cart"

**Expected:** Each line total equals price x quantity and the total equals the sum of the lines.

**Actual:** "The Knight in the Panther's Skin": 12.45 x 3 = 37.35, but the row shows 37.34; Total shows 42.35, but the rows above add up to 42.34

**Evidence:** `013_calculation_error__cart.html`

**Suggested fix:** Do money arithmetic with Decimal (or integer cents) and round half-up once, at the line level; compute the total from the rounded lines that are displayed.

### BUG-002 · "Search books" input is rendered as HTML on /search (reflected HTML injection)

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| high | High | search | `html_injection` | SEED-03 |

**Steps to reproduce**

1. Open /catalog
2. Enter "<i data-qa-probe="qa7f3a">qa-probe</i>" in "Search books"
3. Click "Search"

**Expected:** The text is shown literally, with < and > escaped.

**Actual:** The markup became a real element on the page, so a script or a fake login form could be injected the same way through a crafted link.

**Reference:** A03:2021 Injection (reflected XSS)

**Evidence:** `009_html_injection__search_q.html`

**Suggested fix:** HTML-escape user input on output (use the template engine's auto-escaping) and add a Content-Security-Policy.

### BUG-003 · Negative money amount shown on /cart: -12.45 GEL

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| high | High | cart | `negative_amount` | SEED-04 |

**Steps to reproduce**

1. Open /book/1
2. Enter "-1" in "Quantity"
3. Click "Add to cart"

**Expected:** Prices, subtotals and totals are never negative.

**Actual:** The page shows -12.45 GEL, -7.45 GEL

**Evidence:** `015_negative_amount__cart.html`

**Suggested fix:** Reject quantities and amounts outside the allowed range on the server; never trust the browser's min/max attributes.

### BUG-004 · POST /checkout returns HTTP 500 when "Full name" is left empty

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| high | High | checkout | `server_error` | SEED-07 |

**Steps to reproduce**

1. Open /checkout
2. Leave "Full name" empty
3. Enter "qa.agent@example.com" in "Email"
4. Enter "+995555123456" in "Phone (optional)"
5. Enter "Rustaveli Ave 12, Tbilisi" in "Delivery address"
6. Click "Place order"

**Expected:** The server answers with the next page or with the form and a validation message (4xx).

**Actual:** HTTP 500: 500 Internal Server Error. The user loses what they typed.

**Reference:** A05:2021 Security Misconfiguration (unhandled error)

**Evidence:** `010_server_error__checkout_name.html`

**Suggested fix:** Validate the input before using it and return a 4xx response with a clear message. Add a test for this input to the form's server-side tests.

### BUG-005 · POST /contact returns HTTP 500 when "Message" is 600 characters long

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| high | High | contact | `server_error` | SEED-08 |

**Steps to reproduce**

1. Open /contact
2. Enter "Nino Beridze" in "Your name"
3. Enter "qa.agent@example.com" in "Email"
4. Enter "A long input to check length handling. A… (600 characters)" in "Message"
5. Click "Send message"

**Expected:** The server answers with the next page or with the form and a validation message (4xx).

**Actual:** HTTP 500: 500 Internal Server Error. The user loses what they typed.

**Reference:** A05:2021 Security Misconfiguration (unhandled error)

**Evidence:** `012_server_error__contact_message.html`

**Suggested fix:** Validate the input before using it and return a 4xx response with a clear message. Add a test for this input to the form's server-side tests.

### BUG-006 · GET /search returns HTTP 500 when "Search books" contains an apostrophe, Georgian text and emoji

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| high | High | search | `server_error` | SEED-02 |

**Steps to reproduce**

1. Open /catalog
2. Enter "O'Brien & Co. — ქართული ტექსტი 😀 <>"%;" in "Search books"
3. Click "Search"

**Expected:** The server answers with the next page or with the form and a validation message (4xx).

**Actual:** HTTP 500: 500 Internal Server Error. The user loses what they typed.

**Reference:** A05:2021 Security Misconfiguration (unhandled error)

**Evidence:** `008_server_error__search_q.html`

**Suggested fix:** Validate the input before using it and return a 4xx response with a clear message. Add a test for this input to the form's server-side tests.

### BUG-007 · Link "Shipping policy" on / leads to a 404 page

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| medium | Medium | shipping | `broken_link` | SEED-01 |

**Steps to reproduce**

1. Open /
2. Click the "Shipping policy" link

**Expected:** /shipping opens.

**Actual:** HTTP 404: Page not found · Tbilisi Books

**Evidence:** `006_broken_link__shipping.html`

**Suggested fix:** Fix or remove the link, or publish the missing page. Add a link checker to CI.

### BUG-008 · Server accepts invalid values in "Quantity" (POST /cart/add)

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| medium | Medium | cart | `invalid_input_accepted` | SEED-04 |

**Steps to reproduce**

1. Open /book/1
2. Enter "0" in "Quantity"
3. Click "Add to cart"

**Expected:** The submission is rejected with a validation message because "Quantity" is 0, below the minimum 1.

**Actual:** The server accepted each of these values without an error: "0", "-1", "11".

**Evidence:** `014_invalid_input_accepted__cart_add_qty.html`

**Suggested fix:** Validate this field on the server (format, range, required) and return the form with an error message. Client-side checks can be bypassed.

### BUG-009 · Server accepts invalid values in "Email" (POST /checkout)

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| medium | Medium | checkout | `invalid_input_accepted` | SEED-06 |

**Steps to reproduce**

1. Open /checkout
2. Enter "Nino Beridze" in "Full name"
3. Enter "not-an-email" in "Email"
4. Enter "+995555123456" in "Phone (optional)"
5. Enter "Rustaveli Ave 12, Tbilisi" in "Delivery address"
6. Click "Place order"

**Expected:** The submission is rejected with a validation message because "Email" is "not-an-email".

**Actual:** The form was accepted with "not-an-email" and the user was taken to /checkout (Order placed · Tbilisi Books) with no error.

**Evidence:** `011_invalid_input_accepted__checkout_email.html`

**Suggested fix:** Validate this field on the server (format, range, required) and return the form with an error message. Client-side checks can be bypassed.

### BUG-010 · /about takes 2.5 s to load

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| medium | Medium | about | `slow_page` | SEED-13 |

**Steps to reproduce**

1. Open /about

**Expected:** The page loads in under 2.0 s.

**Actual:** Load time 2501 ms (measured twice, the faster run is reported).

**Evidence:** `005_slow_page__about.html`

**Suggested fix:** Profile the request (slow query, missing index, blocking call) and add a response-time budget.

### BUG-011 · Image /static/covers/4.svg fails to load (404)

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| low | Low | static | `broken_image` | SEED-11 |

**Steps to reproduce**

1. Open /catalog

**Expected:** /static/covers/4.svg loads.

**Actual:** HTTP 404 for /static/covers/4.svg

**Also seen on:** `/book/4`

**Evidence:** `003_broken_image__static_covers_4_svg.html`

**Suggested fix:** Restore the missing file or fix the path; add a fallback image.

### BUG-012 · Duplicate id attribute(s) on /: promo

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| low | Low | home | `duplicate_id` | SEED-15 |

**Steps to reproduce**

1. Open /

**Expected:** id values are unique within the page.

**Actual:** Used more than once: promo

**Evidence:** `002_duplicate_id__.html`

**Suggested fix:** Make id attributes unique; duplicates break label, ARIA and script references to the element.

### BUG-013 · 5 image(s) on /catalog have no alt text

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| low | Low | catalog | `missing_alt` | SEED-09 |

**Steps to reproduce**

1. Open /catalog

**Expected:** Every image has an alt attribute (empty for decorative images).

**Actual:** Images without alt: /static/covers/1.svg, /static/covers/2.svg, /static/covers/3.svg, /static/covers/4.svg, /static/covers/5.svg

**Reference:** WCAG 2.2 SC 1.1.1 Non-text Content (Level A)

**Evidence:** `004_missing_alt__catalog.html`

**Suggested fix:** Give every meaningful image an alt text that says what it shows; use alt="" for decorative ones.

### BUG-014 · /privacy has no page title

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| low | Low | privacy | `missing_title` | SEED-14 |

**Steps to reproduce**

1. Open /privacy

**Expected:** The page has a descriptive <title> (shown in the tab, read first by screen readers).

**Actual:** <title> is missing or empty.

**Reference:** WCAG 2.2 SC 2.4.2 Page Titled (Level A)

**Evidence:** `007_missing_title__privacy.html`

**Suggested fix:** Give the page a unique, descriptive <title>.

### BUG-015 · Form field(s) email on / have no label

| Severity | Priority | Component | Detector | Ground truth |
|---|---|---|---|---|
| low | Low | home | `unlabeled_input` | SEED-10 |

**Steps to reproduce**

1. Open /

**Expected:** Every form field has an accessible name a screen reader can announce.

**Actual:** No <label>, aria-label or aria-labelledby for: email

**Reference:** WCAG 2.2 SC 1.3.1 Info and Relationships, 4.1.2 Name, Role, Value (Level A)

**Evidence:** `001_unlabeled_input___email.html`

**Suggested fix:** Add a <label for=...> (a placeholder is not a label) or an aria-label.
