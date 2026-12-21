from qaagent.htmlparse import parse

BASE = "http://site.test/shop/"


def test_labels_from_for_wrapping_aria_and_labelledby():
    html = """<form action="/s" method="post">
    <label for="a">Alpha</label><input id="a" name="a">
    <label>Beta <input name="b"></label>
    <input name="c" aria-label="Gamma">
    <span id="dl">Delta</span><input name="d" aria-labelledby="dl">
    <input name="e" placeholder="a placeholder is not a label">
    <input type="hidden" name="h" value="1"><button>Go</button></form>"""
    page = parse(html, BASE)
    labels = {f.name: f.label for f in page["forms"][0].fields}
    assert labels == {"a": "Alpha", "b": "Beta", "c": "Gamma", "d": "Delta", "e": None, "h": None}
    assert page["unlabeled_inputs"] == ["e"]
    assert page["forms"][0].submit_text == "Go"
    assert page["forms"][0].method == "POST"
    assert page["forms"][0].action == "http://site.test/s"


def test_links_images_title_text_and_duplicate_ids():
    html = """<html><head><title> Shop </title><script>var hidden = "not text";</script></head><body>
    <p id="x">Hello <a href="item/1#top">first item</a></p><div id="x"><img src="/a.png"><img src="b.png" alt=""></div>
    <a href="mailto:me@example.com">mail</a></body></html>"""
    page = parse(html, BASE)
    assert page["title"] == "Shop"
    assert [(li.href, li.text) for li in page["links"]] == [("http://site.test/shop/item/1", "first item")]
    assert [(i.src, i.alt) for i in page["images"]] == [
        ("http://site.test/a.png", None),
        ("http://site.test/shop/b.png", ""),
    ]
    assert page["duplicate_ids"] == ["x"]
    assert "not text" not in page["text"] and "Hello first item" in page["text"]


def test_tables_and_field_constraints():
    html = """<table><tr><th>Item</th><th>Qty</th></tr><tr><td>Tea</td><td>2</td></tr>
    <tr><td colspan="1">Total</td><td>9.00</td></tr></table>
    <form><input type="number" name="n" min="1" max="10" required><select name="s"><option value="">-</option>
    <option value="x" selected>X</option></select><textarea name="t">hi</textarea></form>"""
    page = parse(html, BASE)
    assert page["tables"] == [[["Item", "Qty"], ["Tea", "2"], ["Total", "9.00"]]]
    n, s, t = page["forms"][0].fields
    assert (n.kind, n.min, n.max, n.required) == ("number", "1", "10", True)
    assert (s.kind, s.options, s.value) == ("select", ["", "x"], "x")
    assert (t.kind, t.value) == ("textarea", "hi")
