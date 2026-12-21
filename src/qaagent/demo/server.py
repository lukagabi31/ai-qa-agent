"""A small bookshop website with seeded bugs, used to measure the agent.

``serve(fixed=False)`` starts the buggy build, ``serve(fixed=True)`` the same site with every seeded bug fixed.
The agent runs against both: bugs found on the buggy build count towards recall, anything reported on the
fixed build is a false positive. The list of seeded bugs is in ``bugs.yaml`` next to this file.

Everything is server-rendered with the standard library, plus one small script on the book pages, so the
site runs anywhere Python runs.
"""

from __future__ import annotations

import html
import threading
import time
from decimal import ROUND_HALF_UP, Decimal
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

BOOKS = {
    1: {"title": "The Knight in the Panther's Skin", "author": "Shota Rustaveli", "price": 12.45},
    2: {"title": "Data Analytics with SQL", "author": "N. Kapanadze", "price": 30.00},
    3: {"title": "Mestia Trail Guide", "author": "G. Margiani", "price": 25.00},
    4: {"title": "Georgian Cooking at Home", "author": "T. Lomidze", "price": 18.90},
    5: {"title": "Testing Web Apps", "author": "L. Beridze", "price": 22.50},
}
FREE_SHIPPING_FROM = 50.0
SHIPPING = 5.0
SLOW_SECONDS = 2.5

COVER_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="120" height="170" viewBox="0 0 120 170">
<rect width="120" height="170" rx="6" fill="{bg}"/><text x="60" y="95" font-size="34" text-anchor="middle"
fill="#fff" font-family="sans-serif">{n}</text></svg>"""
COLORS = ["#7b2d26", "#1f5f8b", "#2e7d4f", "#b8742a", "#5b3f8c"]
FAVICON = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><rect width="16" height="16" fill="#7b2d26"/></svg>'
)

CSS = """
body{font-family:system-ui,sans-serif;margin:0;color:#222;background:#faf7f2}
header,footer{background:#7b2d26;color:#fff;padding:12px 24px}
header a,footer a{color:#fff;margin-right:16px}
main{padding:24px;max-width:900px}
.grid{display:flex;gap:16px;flex-wrap:wrap}.card{background:#fff;padding:12px;border-radius:8px;width:160px}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:6px 10px;text-align:left}
.error{color:#b00020;font-weight:600}.ok{color:#1b5e20;font-weight:600}
label{display:block;margin-top:8px}input,textarea{padding:6px;min-width:260px}
"""


def money(value: float) -> str:
    return f"{value:.2f} GEL"


def line_total(price: float, qty: int, fixed: bool) -> float:
    if fixed:
        return float((Decimal(str(price)) * qty).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    # SEED-05: truncates instead of rounding; 12.45 x 3 = 37.349999... is shown as 37.34
    return int(price * qty * 100) / 100


class ServerBug(Exception):
    """Raised by buggy code paths; the handler turns it into an HTTP 500 page."""


def make_handler(fixed: bool) -> type[BaseHTTPRequestHandler]:
    esc = html.escape

    class Handler(BaseHTTPRequestHandler):
        server_version = "TbilisiBooks/1.0"

        def log_message(self, *args) -> None:  # keep test output clean
            pass

        # ------------------------------------------------------------ plumbing
        def _cart(self) -> dict[int, int]:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            raw = unquote(cookie["cart"].value) if "cart" in cookie else ""
            cart: dict[int, int] = {}
            for part in filter(None, raw.split(",")):
                book, _, qty = part.partition(":")
                if book.isdigit() and qty.lstrip("-").isdigit():
                    cart[int(book)] = cart.get(int(book), 0) + int(qty)
            return cart

        def _send(self, status: int, body: str, ctype: str = "text/html; charset=utf-8", headers=None) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _redirect(self, location: str, headers=None) -> None:
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _page(self, title: str | None, body: str, status: int = 200, head: str = "") -> None:
            title_tag = f"<title>{esc(title)} · Tbilisi Books</title>" if title is not None else ""
            doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">{title_tag}
<link rel="icon" href="/favicon.svg"><style>{CSS}</style>{head}</head><body>
<header><strong>Tbilisi Books</strong> &nbsp; <a href="/">Home</a><a href="/catalog">Catalog</a>
<a href="/cart">Cart</a><a href="/checkout">Checkout</a><a href="/contact">Contact</a>
<a href="/about">About</a></header>
<main>{body}</main>
<footer><a href="/shipping">Shipping policy</a><a href="/privacy">Privacy</a>
<a href="https://www.example.org/tbilisi-books">Our blog</a></footer></body></html>"""
            self._send(status, doc)

        def _form_body(self) -> dict[str, str]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            return {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}

        # ------------------------------------------------------------ routing
        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
            try:
                self._route_get(url.path, query)
            except ServerBug:
                self._server_error()

        def do_POST(self) -> None:
            url = urlparse(self.path)
            data = self._form_body()
            try:
                self._route_post(url.path, data)
            except ServerBug:
                self._server_error()

        def _server_error(self) -> None:
            self._send(500, "<!doctype html><title>500 Internal Server Error</title><h1>Internal Server Error</h1>")

        def _not_found(self) -> None:
            self._page("Page not found", "<h1>404 · Page not found</h1><p>Sorry, that page does not exist.</p>", 404)

        def _route_get(self, path: str, query: dict[str, str]) -> None:
            if path == "/":
                return self.home()
            if path == "/catalog":
                return self.catalog()
            if path.startswith("/book/") and path[6:].isdigit() and int(path[6:]) in BOOKS:
                return self.book(int(path[6:]))
            if path == "/search":
                return self.search(query.get("q", ""))
            if path == "/cart":
                return self.cart_page()
            if path == "/checkout":
                return self.checkout_page()
            if path == "/contact":
                return self.contact_page()
            if path == "/about":
                return self.about()
            if path == "/privacy":
                return self.privacy()
            if path == "/shipping" and fixed:  # SEED-01: the footer links to a page that was never deployed
                return self._page("Shipping policy", "<h1>Shipping policy</h1><p>Delivery in Tbilisi in 1-2 days.</p>")
            if path == "/favicon.svg" or path == "/favicon.ico":
                return self._send(200, FAVICON.decode(), "image/svg+xml")
            if path.startswith("/static/covers/") and path.endswith(".svg"):
                n = path.rsplit("/", 1)[1][:-4]
                if n.isdigit() and int(n) in BOOKS and (fixed or int(n) != 4):  # SEED-11: cover 4 is missing
                    svg = COVER_SVG.format(bg=COLORS[int(n) - 1], n=n)
                    return self._send(200, svg, "image/svg+xml")
            return self._not_found()

        def _route_post(self, path: str, data: dict[str, str]) -> None:
            if path == "/cart/add":
                return self.cart_add(data)
            if path == "/checkout":
                return self.checkout_submit(data)
            if path == "/contact":
                return self.contact_submit(data)
            if path == "/subscribe":
                return self.subscribe(data)
            return self._not_found()

        # ------------------------------------------------------------ pages
        def home(self) -> None:
            label = '<label for="nl-email">Email for our newsletter</label>' if fixed else ""
            promo2 = "promo-2" if fixed else "promo"  # SEED-15: duplicate id
            body = f"""<h1>Welcome to Tbilisi Books</h1>
<p id="promo">Free shipping on orders from {FREE_SHIPPING_FROM:.0f} GEL.</p>
<p id="{promo2}">New edition: <a href="/book/1">The Knight in the Panther's Skin</a>.</p>
<p><a href="/catalog">Browse the catalog</a></p>
<h2>Newsletter</h2>
<form action="/subscribe" method="post">{label}
<input id="nl-email" type="email" name="email" placeholder="you@example.com" required>
<button type="submit">Subscribe</button></form>"""
            self._page("Home", body)

        def catalog(self) -> None:
            cards = []
            for n, b in BOOKS.items():
                alt = f' alt="Cover of {esc(b["title"])}"' if fixed else ""  # SEED-09: covers have no alt text
                cards.append(
                    f'<div class="card"><img src="/static/covers/{n}.svg"{alt} width="120" height="170">'
                    f'<p><a href="/book/{n}">{esc(b["title"])}</a></p><p>{money(b["price"])}</p></div>'
                )
            body = f"""<h1>Catalog</h1>
<form action="/search" method="get" role="search"><label for="q">Search books</label>
<input id="q" name="q" type="search"><button type="submit">Search</button></form>
<div class="grid">{"".join(cards)}</div>"""
            self._page("Catalog", body)

        def book(self, n: int) -> None:
            b = BOOKS[n]
            # SEED-16 (semantic): the detail page shows a different price for book 3 than the catalog
            price = 32.00 if (n == 3 and not fixed) else b["price"]
            script = "<script>function renderReviews(el){el.textContent='No reviews yet.';}</script>" if fixed else ""
            # SEED-12: renderReviews() is called but never defined in the buggy build
            script += (
                "<script>document.addEventListener('DOMContentLoaded',function(){"
                "renderReviews(document.getElementById('reviews'));});</script>"
            )
            body = f"""<h1>{esc(b["title"])}</h1>
<img src="/static/covers/{n}.svg" alt="Cover of {esc(b["title"])}" width="120" height="170">
<p>by {esc(b["author"])}</p><p class="price">Price: {money(price)}</p>
<form action="/cart/add" method="post"><input type="hidden" name="book_id" value="{n}">
<label for="qty">Quantity</label><input id="qty" type="number" name="qty" value="1" min="1" max="10" required>
<button type="submit">Add to cart</button></form>
<h2>Reviews</h2><div id="reviews"></div>"""
            self._page(b["title"], body, head=script)

        def search(self, q: str) -> None:
            if "'" in q and not fixed:
                raise ServerBug("unterminated quoted string in SQL")  # SEED-02: apostrophe breaks the query
            hits = [(n, b) for n, b in BOOKS.items() if q.lower() in b["title"].lower()]
            shown = esc(q) if fixed else q  # SEED-03: the query is echoed without escaping
            items = "".join(f'<li><a href="/book/{n}">{esc(b["title"])}</a></li>' for n, b in hits)
            body = f"""<h1>Search</h1><p>Results for "{shown}": {len(hits)}</p><ul>{items}</ul>
<p><a href="/catalog">Back to catalog</a></p>"""
            self._page("Search", body)

        def _cart_cookie(self, cart: dict[int, int]) -> dict[str, str]:
            value = quote(",".join(f"{k}:{v}" for k, v in cart.items()))
            return {"Set-Cookie": f"cart={value}; Path=/; SameSite=Lax"}

        def cart_add(self, data: dict[str, str]) -> None:
            book, qty = data.get("book_id", ""), data.get("qty", "")
            if not book.isdigit() or int(book) not in BOOKS:
                return self._page("Cart", '<p class="error">Unknown book.</p>', 400)
            try:
                n = int(qty)
            except ValueError:
                return self._page("Cart", '<p class="error">Quantity must be a whole number.</p>', 400)
            if fixed and not 1 <= n <= 10:  # SEED-04: the server trusts the browser's min/max
                return self._page("Cart", '<p class="error">Quantity must be between 1 and 10.</p>', 400)
            cart = self._cart()
            cart[int(book)] = cart.get(int(book), 0) + n
            self._redirect("/cart", self._cart_cookie(cart))

        def cart_page(self) -> None:
            cart = self._cart()
            if not cart:
                return self._page("Cart", '<h1>Your cart</h1><p>Your cart is empty.</p><a href="/catalog">Shop</a>')
            rows, exact = [], 0.0
            for n, qty in cart.items():
                b = BOOKS[n]
                exact += b["price"] * qty
                rows.append(
                    f"<tr><td>{esc(b['title'])}</td><td>{money(b['price'])}</td><td>{qty}</td>"
                    f"<td>{money(line_total(b['price'], qty, fixed))}</td></tr>"
                )
            subtotal = sum(line_total(BOOKS[n]["price"], q, fixed) for n, q in cart.items()) if fixed else exact
            shipping = 0.0 if subtotal >= FREE_SHIPPING_FROM else SHIPPING
            total = subtotal + shipping
            body = f"""<h1>Your cart</h1><table><tr><th>Book</th><th>Price</th><th>Qty</th><th>Subtotal</th></tr>
{"".join(rows)}<tr><td colspan="3">Shipping</td><td>{money(shipping)}</td></tr>
<tr><th colspan="3">Total</th><th>{money(total)}</th></tr></table>
<p><a href="/checkout">Proceed to checkout</a></p>"""
            self._page("Cart", body)

        def _checkout_form(self, error: str = "") -> str:
            err = f'<p class="error">{esc(error)}</p>' if error else ""
            return f"""<h1>Checkout</h1>{err}<form action="/checkout" method="post">
<label for="name">Full name</label><input id="name" name="name" required autocomplete="name">
<label for="email">Email</label><input id="email" type="email" name="email" required>
<label for="phone">Phone (optional)</label><input id="phone" type="tel" name="phone">
<label for="address">Delivery address</label><textarea id="address" name="address" required></textarea>
<button type="submit">Place order</button></form>"""

        def checkout_page(self) -> None:
            self._page("Checkout", self._checkout_form())

        def checkout_submit(self, data: dict[str, str]) -> None:
            name, email = data.get("name", "").strip(), data.get("email", "").strip()
            address = data.get("address", "").strip()
            if fixed:
                if not name or not address:
                    return self._page("Checkout", self._checkout_form("Please enter your name and address."), 400)
                if not _valid_email(email):
                    return self._page("Checkout", self._checkout_form("Please enter a valid email address."), 400)
            else:
                if not email:  # SEED-06: only checks that *something* was typed, "abc" is accepted
                    return self._page("Checkout", self._checkout_form("Please enter your email."), 400)
                if not address:
                    return self._page("Checkout", self._checkout_form("Please enter your address."), 400)
            try:
                first = name.split()[0]  # SEED-07: the buggy build never checks the name, "" -> IndexError -> 500
            except IndexError as exc:
                raise ServerBug("empty name") from exc
            body = f'<h1>Thank you, {esc(first)}!</h1><p class="ok">Your order is placed.</p>'
            self._page("Order placed", body)

        def contact_page(self, error: str = "", status: int = 200) -> None:
            hours = (
                "Visit us every day, 10:00-20:00."
                if fixed
                else "Visit us Monday to Saturday, 10:00-20:00. Closed on Sundays."  # SEED-17 (semantic)
            )
            err = f'<p class="error">{esc(error)}</p>' if error else ""
            body = f"""<h1>Contact us</h1><p>{hours} Rustaveli Ave 12, Tbilisi.</p>{err}
<form action="/contact" method="post"><label for="c-name">Your name</label><input id="c-name" name="name" required>
<label for="c-email">Email</label><input id="c-email" type="email" name="email" required>
<label for="c-msg">Message</label><textarea id="c-msg" name="message" required></textarea>
<button type="submit">Send message</button></form>"""
            self._page("Contact", body, status)

        def contact_submit(self, data: dict[str, str]) -> None:
            name, email, message = (data.get(k, "").strip() for k in ("name", "email", "message"))
            if not name or not message:
                return self.contact_page("Please fill in your name and message.", 400)
            if not _valid_email(email):
                return self.contact_page("Please enter a valid email address.", 400)
            if len(message) > 500:
                if not fixed:  # SEED-08: the database column is VARCHAR(500) and the insert crashes
                    raise ServerBug("value too long for type character varying(500)")
                return self.contact_page("Your message must be at most 500 characters.", 400)
            self._page("Message sent", f'<h1>Thanks, {esc(name)}!</h1><p class="ok">We received your message.</p>')

        def subscribe(self, data: dict[str, str]) -> None:
            if not _valid_email(data.get("email", "")):
                return self._page("Newsletter", '<p class="error">Please enter a valid email address.</p>', 400)
            self._page("Newsletter", '<p class="ok">You are subscribed. Thank you!</p>')

        def about(self) -> None:
            if not fixed:
                time.sleep(SLOW_SECONDS)  # SEED-13: an unindexed query makes the page take 2.5 s
            body = """<h1>About us</h1><p>Tbilisi Books is an independent bookshop on Rustaveli Avenue.
We are open every day, 10:00-20:00.</p>"""
            self._page("About", body)

        def privacy(self) -> None:
            body = "<h1>Privacy</h1><p>We only use your data to deliver your order.</p>"
            self._page("Privacy" if fixed else None, body)  # SEED-14: the privacy page has no <title>

    return Handler


def _valid_email(value: str) -> bool:
    local, at, domain = value.strip().partition("@")
    return bool(local and at and "." in domain and " " not in value.strip() and not domain.startswith("."))


def serve(fixed: bool = False, host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """Start the demo site in a background thread. Returns the server and its base URL."""
    server = ThreadingHTTPServer((host, port), make_handler(fixed))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{host}:{server.server_address[1]}"
