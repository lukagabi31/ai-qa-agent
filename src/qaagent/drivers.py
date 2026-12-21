"""How the agent touches a website.

* :class:`PlaywrightDriver` drives a real Chromium through Playwright: JavaScript runs, console errors and
  failed sub-requests are captured, forms are filled and submitted by clicking like a user would.
* :class:`HttpDriver` is a no-JavaScript fallback built on the standard library. It sees what a crawler sees
  (server-rendered HTML, status codes, images), so it runs anywhere, including CI without a browser, but it
  cannot see JavaScript errors.

Both return :class:`qaagent.types.PageState` built by the same HTML parser.
"""

from __future__ import annotations

import http.cookiejar
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Protocol

from .htmlparse import parse
from .types import Form, PageState

USER_AGENT = "ai-qa-agent/0.1 (+https://github.com/lukagabi31/ai-qa-agent)"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".ico")


class DriverError(RuntimeError):
    pass


class Driver(Protocol):
    name: str
    runs_javascript: bool

    def new_session(self) -> None: ...

    def goto(self, url: str) -> PageState: ...

    def submit(self, form: Form, values: dict[str, str]) -> PageState: ...

    def save_evidence(self, path: Path) -> str | None: ...

    def close(self) -> None: ...


def same_origin(a: str, b: str) -> bool:
    pa, pb = urllib.parse.urlparse(a), urllib.parse.urlparse(b)
    return (pa.scheme, pa.netloc) == (pb.scheme, pb.netloc)


def _state(url: str, status: int, html: str, load_ms: float, driver: str) -> PageState:
    parsed = parse(html, url)
    return PageState(url=url, status=status, html=html, load_ms=load_ms, driver=driver, **parsed)


# --------------------------------------------------------------------------- no-JavaScript driver


class HttpDriver:
    name = "http"
    runs_javascript = False

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout
        self._image_status: dict[str, int] = {}  # images are checked once per run
        self._last: PageState | None = None
        self.new_session()

    def new_session(self) -> None:
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))
        self._opener.addheaders = [("User-Agent", USER_AGENT)]

    def _fetch(self, url: str, data: bytes | None = None) -> PageState:
        req = urllib.request.Request(url, data=data)
        if data is not None:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        t0 = time.perf_counter()
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:  # noqa: S310 - the URL under test
                status, final, body = resp.status, resp.url, resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
        except urllib.error.HTTPError as err:
            status, final, body = err.code, err.url or url, err.read()
            charset = err.headers.get_content_charset() or "utf-8" if err.headers else "utf-8"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            raise DriverError(f"cannot load {url}: {err}") from err
        load_ms = (time.perf_counter() - t0) * 1000
        state = _state(final, status, body.decode(charset, errors="replace"), load_ms, self.name)
        state.failed_requests = self._check_images(state)
        self._last = state
        return state

    def _check_images(self, state: PageState) -> list[tuple[str, int]]:
        failed = []
        for img in state.images:
            if not same_origin(img.src, state.url):
                continue
            if img.src not in self._image_status:
                try:
                    req = urllib.request.Request(img.src, headers={"User-Agent": USER_AGENT})
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                        self._image_status[img.src] = resp.status
                except urllib.error.HTTPError as err:
                    self._image_status[img.src] = err.code
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    self._image_status[img.src] = 0
            code = self._image_status[img.src]
            if code == 0 or code >= 400:
                failed.append((img.src, code))
        return failed

    def goto(self, url: str) -> PageState:
        return self._fetch(url)

    def submit(self, form: Form, values: dict[str, str]) -> PageState:
        pairs = [(f.name, values.get(f.name, f.value)) for f in form.fields if f.name]
        encoded = urllib.parse.urlencode(pairs)
        if form.method == "GET":
            base = form.action.split("?", 1)[0]
            return self._fetch(f"{base}?{encoded}")
        return self._fetch(form.action, encoded.encode())

    def save_evidence(self, path: Path) -> str | None:
        if self._last is None:
            return None
        target = path.with_suffix(".html")
        target.write_text(self._last.html, encoding="utf-8")
        return target.name

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- real browser driver


class PlaywrightDriver:
    """Drives Chromium (or Firefox/WebKit) through Playwright's sync API."""

    name = "browser"
    runs_javascript = True

    def __init__(self, headless: bool = True, browser: str = "chromium", timeout_ms: int = 20000, page=None):
        self.timeout_ms = timeout_ms
        self._own = page is None
        self._pw = self._browser = self._context = None
        self.page = page
        self.console_errors: list[str] = []
        self.failed_requests: list[tuple[str, int]] = []
        if page is not None:  # wrap a page someone else manages (used by generated regression tests)
            self._listen(page)
            return
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as err:  # pragma: no cover - depends on the environment
            raise DriverError(
                "install the browser extra: pip install -e '.[browser]' && playwright install chromium"
            ) from err
        self._pw = sync_playwright().start()
        try:
            self._browser = getattr(self._pw, browser).launch(headless=headless)
        except Exception as err:  # pragma: no cover - depends on the environment
            self._pw.stop()
            raise DriverError(f"cannot start {browser}: {err}. Run: playwright install {browser}") from err
        self.new_session()

    @classmethod
    def from_page(cls, page) -> PlaywrightDriver:
        return cls(page=page)

    def _listen(self, page) -> None:
        page.set_default_timeout(self.timeout_ms)

        def on_console(msg) -> None:
            # "Failed to load resource" duplicates what the network listener reports with the URL and status.
            if msg.type == "error" and not msg.text.startswith("Failed to load resource"):
                self.console_errors.append(msg.text)

        def on_response(resp) -> None:
            if resp.status >= 400 and resp.request.resource_type != "document":
                self.failed_requests.append((resp.url, resp.status))

        def on_failed(req) -> None:
            if req.resource_type != "document":
                self.failed_requests.append((req.url, 0))

        page.on("console", on_console)
        page.on(
            "pageerror",
            lambda err: self.console_errors.append(
                f"Uncaught {getattr(err, 'name', 'Error')}: {getattr(err, 'message', err)}"
            ),
        )
        page.on("response", on_response)
        page.on("requestfailed", on_failed)

    def new_session(self) -> None:
        if not self._own:
            return
        if self._context is not None:
            self._context.close()
        self._context = self._browser.new_context(user_agent=USER_AGENT)
        self.page = self._context.new_page()
        self._listen(self.page)

    def _reset(self) -> None:
        self.console_errors = []
        self.failed_requests = []

    def _snapshot(self, status: int, t0: float) -> PageState:
        try:
            self.page.wait_for_load_state("load")
        except Exception:  # noqa: BLE001 - a page that never finishes loading is still a page to inspect
            pass
        load_ms = (time.perf_counter() - t0) * 1000
        self.page.wait_for_timeout(150)  # let DOMContentLoaded handlers and late console errors run
        state = _state(self.page.url, status, self.page.content(), load_ms, self.name)
        state.console_errors = list(dict.fromkeys(self.console_errors))
        state.failed_requests = list(dict.fromkeys(self.failed_requests))
        return state

    def goto(self, url: str) -> PageState:
        self._reset()
        t0 = time.perf_counter()
        try:
            resp = self.page.goto(url, wait_until="load")
        except Exception as err:  # noqa: BLE001
            raise DriverError(f"cannot load {url}: {err}") from err
        return self._snapshot(resp.status if resp else 0, t0)

    def submit(self, form: Form, values: dict[str, str]) -> PageState:
        self._reset()
        loc = self.page.locator("form").nth(form.index)
        for f in form.fields:
            if not f.name or f.kind in ("hidden", "submit", "button", "reset", "image") or f.name not in values:
                continue
            target = loc.locator(f'[name="{f.name}"]').first
            value = values[f.name]
            if f.kind == "select":
                target.select_option(value)
            elif f.kind in ("checkbox", "radio"):
                target.set_checked(bool(value))
            else:
                target.fill(value)
        # Server-side validation is what is being tested, so the browser's own checks (required, min, type=email)
        # are switched off, like a tester sending the request from DevTools or an API client would.
        loc.evaluate("f => { f.noValidate = true; }")
        button = loc.locator("button[type=submit], input[type=submit], button:not([type])").first
        t0 = time.perf_counter()
        try:
            with self.page.expect_navigation(wait_until="load") as nav:
                if button.count():
                    button.click()
                else:
                    loc.evaluate("f => f.requestSubmit()")
            resp = nav.value
        except Exception as err:  # noqa: BLE001
            raise DriverError(f"submitting the form at {self.page.url} did not navigate: {err}") from err
        return self._snapshot(resp.status if resp else 0, t0)

    def save_evidence(self, path: Path) -> str | None:
        target = path.with_suffix(".png")
        try:
            self.page.screenshot(path=str(target), full_page=True)
        except Exception:  # noqa: BLE001
            return None
        return target.name

    def close(self) -> None:
        if not self._own:
            return
        for thing in (self._context, self._browser):
            try:
                if thing is not None:
                    thing.close()
            except Exception:  # noqa: BLE001
                pass
        if self._pw is not None:
            self._pw.stop()


def get_driver(name: str, headless: bool = True) -> Driver:
    if name == "http":
        return HttpDriver()
    if name in ("browser", "chromium", "firefox", "webkit"):
        return PlaywrightDriver(headless=headless, browser="chromium" if name == "browser" else name)
    raise DriverError(f"unknown driver {name!r} (use browser, chromium, firefox, webkit or http)")
