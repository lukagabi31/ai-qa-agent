from qaagent.inputs import INVALID_EMAIL, LONG_TEXT, PROBE, form_signature, generate_cases, valid_value
from qaagent.types import Field, Form


def make_form(*fields):
    return Form(action="http://site.test/book/12/add", method="POST", fields=list(fields))


def test_valid_values_follow_type_and_constraints():
    assert valid_value(Field("email", "email")) == "qa.agent@example.com"
    assert valid_value(Field("qty", "number", min="1", max="10")) == "3"
    assert valid_value(Field("qty", "number", min="5", max="6")) == "5"
    assert valid_value(Field("phone", "tel")) == "+995555123456"
    assert valid_value(Field("token", "hidden", value="abc")) == "abc"


def test_number_boundaries_and_required():
    cases = generate_cases(make_form(Field("qty", "number", required=True, min="1", max="10")))
    got = {(c.kind, c.value) for c in cases if c.field == "qty"}
    assert got == {("invalid", ""), ("invalid", "0"), ("invalid", "-1"), ("invalid", "11"), ("robustness", "999999999")}


def test_text_and_email_techniques_change_one_field_at_a_time():
    form = make_form(Field("name", "text", required=True), Field("email", "email", required=True))
    cases = generate_cases(form)
    assert cases[0].kind == "valid" and cases[0].field == ""
    name_values = {c.value for c in cases if c.field == "name"}
    assert {"", LONG_TEXT, PROBE} <= name_values
    assert {c.value for c in cases if c.field == "email"} == {"", INVALID_EMAIL}
    for c in cases[1:]:
        others = {k: v for k, v in c.values.items() if k != c.field}
        assert others == {k: v for k, v in cases[0].values.items() if k != c.field}


def test_same_form_on_different_pages_has_one_signature():
    a = Form("http://site.test/book/1/add", "POST", [Field("qty", "number")])
    b = Form("http://site.test/book/2/add", "POST", [Field("qty", "number")])
    assert form_signature(a) == form_signature(b) == "POST /book/{id}/add [qty]"
