"""Turns an HTML document into the structured page model the agent reasons about.

Both drivers use this parser: the HTTP driver on the server's response, the browser driver on the live DOM
after JavaScript ran (``page.content()``), so the planner and the oracles see the same shape either way.
"""

from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin

from .types import Field, Form, Image, Link

_SKIP_TEXT = {"script", "style", "noscript", "template"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_INPUT_SKIP = {"submit", "button", "reset", "image", "hidden"}
_WS = re.compile(r"\s+")


class _Parser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title = ""
        self.links: list[Link] = []
        self.images: list[Image] = []
        self.forms: list[Form] = []
        self.ids: list[str] = []
        self.text_parts: list[str] = []
        self.tables: list[list[list[str]]] = []

        self._stack: list[str] = []
        self._skip_depth = 0
        self._in_title = False
        self._link: dict | None = None
        self._form: Form | None = None
        self._label_for: dict[str, str] = {}  # input id -> label text
        self._label: dict | None = None  # currently open <label>
        self._inputs: list[tuple[Field, str | None, str | None, str | None]] = []  # field, id, aria-labelledby, label
        self._id_text: dict[str, list[str]] = {}
        self._open_ids: list[tuple[str, int]] = []
        self._select: Field | None = None
        self._textarea: Field | None = None
        self._button: dict | None = None
        self._table_stack: list[list[list[str]]] = []
        self._cell: list[str] | None = None

    # ------------------------------------------------------------------ helpers
    def _abs(self, href: str) -> str:
        return urldefrag(urljoin(self.base_url, href.strip()))[0]

    def _add_text(self, data: str) -> None:
        if self._skip_depth:
            return
        self.text_parts.append(data)
        if self._link is not None:
            self._link["text"].append(data)
        if self._label is not None:
            self._label["text"].append(data)
        if self._button is not None:
            self._button["text"].append(data)
        if self._cell is not None:
            self._cell.append(data)
        for ident, _ in self._open_ids:
            self._id_text.setdefault(ident, []).append(data)

    # ------------------------------------------------------------------ parser callbacks
    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        attrs = {k: (v if v is not None else "") for k, v in attrs_list}
        if tag in _SKIP_TEXT:
            self._skip_depth += 1
        if tag not in _VOID:
            self._stack.append(tag)
        if "id" in attrs and attrs["id"]:
            self.ids.append(attrs["id"])
            if tag not in _VOID:
                self._open_ids.append((attrs["id"], len(self._stack)))
        if tag == "title":
            self._in_title = True
        elif tag == "a" and attrs.get("href") and not attrs["href"].startswith(("javascript:", "mailto:", "tel:")):
            self._link = {"href": self._abs(attrs["href"]), "text": [attrs.get("aria-label", "")]}
        elif tag == "img":
            self.images.append(Image(src=self._abs(attrs.get("src", "")), alt=attrs.get("alt")))
            if self._link is not None and attrs.get("alt"):
                self._link["text"].append(attrs["alt"])
        elif tag == "form":
            self._form = Form(
                action=self._abs(attrs.get("action") or self.base_url),
                method=(attrs.get("method") or "GET").upper(),
                fields=[],
                index=len(self.forms),
            )
        elif tag == "label":
            self._label = {"for": attrs.get("for"), "text": [], "fields": []}
        elif tag in ("input", "select", "textarea"):
            self._start_field(tag, attrs)
        elif tag == "option" and self._select is not None:
            self._select.options.append(attrs.get("value", ""))
            if "selected" in attrs:
                self._select.value = attrs.get("value", "")
        elif tag == "button":
            self._button = {"type": attrs.get("type", "submit"), "text": []}
        elif tag == "table":
            self._table_stack.append([])
        elif tag == "tr" and self._table_stack:
            self._table_stack[-1].append([])
        elif tag in ("td", "th") and self._table_stack:
            self._cell = []
        elif tag == "br":
            self._add_text(" ")

    def _start_field(self, tag: str, attrs: dict[str, str]) -> None:
        kind = attrs.get("type", "text").lower() if tag == "input" else tag
        if kind == "submit" and self._form is not None and not self._form.submit_text:
            self._form.submit_text = attrs.get("value", "Submit")
        maxlength = attrs.get("maxlength")
        f = Field(
            name=attrs.get("name", ""),
            kind=kind,
            required="required" in attrs,
            value=attrs.get("value", ""),
            min=attrs.get("min"),
            max=attrs.get("max"),
            maxlength=int(maxlength) if maxlength and maxlength.isdigit() else None,
            pattern=attrs.get("pattern"),
        )
        if kind not in _INPUT_SKIP:
            label = attrs.get("aria-label") or None
            if label is None and self._label is not None:
                self._label["fields"].append(f)
            self._inputs.append((f, attrs.get("id"), attrs.get("aria-labelledby"), label))
        if self._form is not None and f.name and kind not in ("submit", "button", "reset", "image"):
            self._form.fields.append(f)
        if tag == "select":
            self._select = f
        elif tag == "textarea":
            self._textarea = f

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TEXT and self._skip_depth:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._link is not None:
            self.links.append(Link(href=self._link["href"], text=_WS.sub(" ", "".join(self._link["text"])).strip()))
            self._link = None
        elif tag == "form" and self._form is not None:
            self.forms.append(self._form)
            self._form = None
        elif tag == "label" and self._label is not None:
            text = _WS.sub(" ", "".join(self._label["text"])).strip()
            if self._label["for"]:
                self._label_for[self._label["for"]] = text
            for f in self._label["fields"]:
                f.label = f.label or text
            self._label = None
        elif tag == "select":
            self._select = None
        elif tag == "textarea":
            self._textarea = None
        elif tag == "button" and self._button is not None:
            if self._button["type"] == "submit" and self._form is not None and not self._form.submit_text:
                self._form.submit_text = _WS.sub(" ", "".join(self._button["text"])).strip()
            self._button = None
        elif tag in ("td", "th") and self._cell is not None and self._table_stack:
            if self._table_stack[-1]:
                self._table_stack[-1][-1].append(_WS.sub(" ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "table" and self._table_stack:
            self.tables.append([row for row in self._table_stack.pop() if row])
        # pop the element stack up to the matching tag (tolerates unclosed children)
        if tag in self._stack:
            while self._stack:
                if self._stack.pop() == tag:
                    break
            depth = len(self._stack)
            self._open_ids = [(i, d) for i, d in self._open_ids if d <= depth]
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "td", "th"):
            self._add_text(" ")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._textarea is not None:
            self._textarea.value += data
            return
        self._add_text(data)

    # ------------------------------------------------------------------ results
    def finish(self) -> None:
        for f, ident, labelledby, aria in self._inputs:
            if aria:
                f.label = aria
            elif ident and ident in self._label_for and self._label_for[ident]:
                f.label = f.label or self._label_for[ident]
            elif labelledby:
                parts = [_WS.sub(" ", "".join(self._id_text.get(i, []))).strip() for i in labelledby.split()]
                f.label = f.label or " ".join(p for p in parts if p) or None

    @property
    def unlabeled(self) -> list[str]:
        return [f.name or f.kind for f, *_ in self._inputs if not (f.label or "").strip()]


def parse(html: str, base_url: str) -> dict:
    """Parse a document into the parts of :class:`qaagent.types.PageState` that come from markup."""
    p = _Parser(base_url)
    p.feed(html)
    p.close()
    p.finish()
    dup = sorted(i for i, n in Counter(p.ids).items() if n > 1)
    return {
        "title": _WS.sub(" ", p.title).strip(),
        "text": _WS.sub(" ", "".join(p.text_parts)).strip(),
        "links": p.links,
        "images": [i for i in p.images if i.src],
        "forms": p.forms,
        "unlabeled_inputs": p.unlabeled,
        "duplicate_ids": dup,
        "tables": p.tables,
    }
