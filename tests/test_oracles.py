from qaagent.inputs import PROBE, InputCase
from qaagent.oracles import (
    MONEY_NEG,
    Context,
    console_errors,
    html_injection,
    invalid_input_accepted,
    run_oracles,
    slow_page,
    table_math_errors,
    template,
)
from qaagent.types import Field, Form, PageState, Step

FORM = Form("http://site.test/checkout", "POST", [Field("email", "email", label="Email")], submit_text="Pay")


def state(**kw):
    base = dict(url="http://site.test/thanks", status=200, title="Done", text="", html="")
    base.update(kw)
    return PageState(**base)


def ctx(kind="invalid", value="abc", field="email"):
    return Context(
        steps=[Step("goto", "http://site.test/checkout")], case=InputCase(kind, field, value, "x"), form=FORM
    )


HEADER = ["Book", "Price", "Qty", "Subtotal"]


def test_table_math_accepts_correct_tables():
    table = [HEADER, ["A", "12.45 GEL", "3", "37.35 GEL"], ["Shipping", "5.00 GEL"], ["Total", "42.35 GEL"]]
    assert table_math_errors([table]) == []


def test_table_math_finds_rounding_and_total_errors():
    table = [HEADER, ["A", "12.45", "3", "37.34"], ["Shipping", "5.00"], ["Total", "42.35"]]
    problems = table_math_errors([table])
    assert len(problems) == 2
    assert "12.45 x 3 = 37.35, but the row shows 37.34" in problems[0]
    assert "add up to 42.34" in problems[1]


def test_table_math_handles_decimal_comma_and_ignores_other_tables():
    table = [["Artikel", "Price", "Qty", "Total"], ["A", "2,50", "2", "5,00"], ["Total", "5,00"]]
    assert table_math_errors([table]) == []
    assert table_math_errors([[["Name", "Age"], ["Nino", "30"]]]) == []


def test_negative_money_needs_a_currency():
    assert MONEY_NEG.search("Subtotal -12.45 GEL")
    assert MONEY_NEG.search("Total $-3.00")
    assert not MONEY_NEG.search("Call +995-555-12.45 today")
    assert not MONEY_NEG.search("Temperature -12.45 degrees")
    assert not MONEY_NEG.search("Discount: 5.00 GEL")


def test_invalid_input_accepted_only_without_error_message():
    assert invalid_input_accepted(state(text="Thank you, your order is placed."), ctx())
    assert not invalid_input_accepted(state(text="Please enter a valid email address."), ctx())
    assert not invalid_input_accepted(state(status=400, text="Thank you"), ctx())
    assert not invalid_input_accepted(state(text="Thank you"), ctx(kind="robustness"))


def test_html_injection_only_when_probe_is_not_escaped():
    escaped = state(html='<p>Results for "&lt;i data-qa-probe="qa7f3a"&gt;qa-probe&lt;/i&gt;"</p>')
    raw = state(html=f"<p>Results for {PROBE}</p>")
    assert not html_injection(escaped, ctx(kind="probe", value=PROBE))
    assert html_injection(raw, ctx(kind="probe", value=PROBE))[0].severity == "high"


def test_console_error_signature_ignores_urls_and_line_numbers():
    a = state(
        url="http://site.test/book/1",
        console_errors=["Uncaught ReferenceError: f is not defined at http://site.test/book/1:12:5"],
    )
    b = state(
        url="http://site.test/book/2",
        console_errors=["Uncaught ReferenceError: f is not defined at http://site.test/book/2:12:5"],
    )
    assert console_errors(a, Context())[0].signature == console_errors(b, Context())[0].signature


def test_slow_page_and_server_error_and_broken_link():
    assert slow_page(state(load_ms=2500), Context(slow_ms=2000))
    assert not slow_page(state(load_ms=900), Context(slow_ms=2000))
    found = run_oracles(state(status=500, title="Internal Server Error"), ctx(kind="robustness"))
    assert [f.detector for f in found] == ["server_error"]
    assert found[0].signature == "server_error|/checkout|email"
    link = run_oracles(
        state(url="http://site.test/gone", status=404, title="Not found"),
        Context(referrer="http://site.test/", link_text="Gone"),
    )
    assert [f.detector for f in link] == ["broken_link"]
    assert [s.action for s in link[0].steps] == ["goto", "click"]


def test_template_groups_ids():
    assert template("http://site.test/book/12/reviews?page=2") == "/book/{id}/reviews"
