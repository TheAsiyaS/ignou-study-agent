"""One real browser window with a saved session. The student logs in; the agent never does."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from types import TracebackType
from urllib.parse import urlparse

from playwright.sync_api import BrowserContext, Page, Playwright, Route, sync_playwright
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import TimeoutError as BrowserTimeout

from ..config import Settings
from .guard import BlockedRequest, allowed

log = logging.getLogger(__name__)
MAX_FILE = 60 * 1024 * 1024
LOGIN_PAGE = re.compile(r"/login/|/site/login")


class LoginNeeded(RuntimeError):
    """The session ended. Run `python -m ignou_agent login`."""


class Portal:
    def __init__(self, s: Settings, sleep: Callable[[float], None] = time.sleep):
        self.s, self.sleep = s, sleep
        self.hosts = {urlparse(u).netloc for u in (s.lms_url, s.samarth_url, *s.notice_urls)}
        self.logging_in = False
        self.blocked: list[str] = []
        self._last = 0.0
        self._pw: Playwright | None = None
        self.ctx: BrowserContext | None = None

    def __enter__(self) -> Portal:
        self._pw = sync_playwright().start()
        try:
            self.ctx = self._pw.chromium.launch_persistent_context(
                str(self.s.data_dir / "browser"),
                headless=self.s.headless,
                channel=self.s.browser_channel or None,
                executable_path=self.s.browser_path or None,
                viewport={"width": 1280, "height": 800},
            )
        except BaseException:
            self._pw.stop()
            raise
        self.ctx.set_default_timeout(30_000)
        self.ctx.route("**/*", self._route)
        return self

    def __exit__(self, t: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None) -> None:
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    def _route(self, route: Route) -> None:
        r = route.request
        if "/pluginfile.php/" in r.url:  # the page previews the PDF; `download` fetches it once instead
            route.abort()
            return
        body = (r.post_data or "") if r.method == "POST" and "/ajax/" in r.url else ""
        if allowed(r.method, r.url, self.hosts, self.logging_in, body):
            route.continue_()
        else:
            self.blocked.append(f"{r.method} {urlparse(r.url).path}")
            log.warning("blocked a request that could change data: %s %s", r.method, urlparse(r.url).path)
            route.abort()

    def _polite(self) -> None:
        wait = self.s.request_gap_s - (time.monotonic() - self._last)
        if wait > 0:
            self.sleep(wait)
        self._last = time.monotonic()

    def page(self) -> Page:
        assert self.ctx, "use Portal in a with block"
        return self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()

    def open(self, url: str, wait_for: str = "", tries: int = 3) -> Page:
        page = self.page()
        for i in range(tries):
            self._polite()
            try:
                r = page.goto(url, wait_until="domcontentloaded")
                if r and r.status >= 500:
                    raise BrowserError(f"server answered {r.status}")
                if LOGIN_PAGE.search(page.url):
                    raise LoginNeeded(f"please log in again at {urlparse(url).netloc}")
                if wait_for:
                    page.wait_for_selector(wait_for, state="attached")
                return page
            except (BrowserError, BrowserTimeout) as e:
                if i == tries - 1:
                    raise
                log.warning("page did not load (%s), trying again", str(e).splitlines()[0])
                self.sleep(2.0 * 2**i)
        raise AssertionError("unreachable")

    def login(self, url: str, timeout_s: int = 600, act: Callable[[Page], None] | None = None) -> None:
        """Open the site and wait until the person has signed in by hand."""
        page = self.page()
        self.logging_in = True
        try:
            page.goto(url, wait_until="domcontentloaded")
            if LOGIN_PAGE.search(page.url):
                log.info("Please sign in inside the browser window. Waiting up to %d minutes.", timeout_s // 60)
                if act:
                    act(page)
                page.wait_for_url(lambda u: not LOGIN_PAGE.search(u), timeout=timeout_s * 1000)
        finally:
            self.logging_in = False

    def download(self, url: str, tries: int = 3) -> bytes:
        """Fetch a file with the browser's own session."""
        assert self.ctx
        if not allowed("GET", url, self.hosts):
            raise BlockedRequest(url)
        for i in range(tries):
            self._polite()
            try:
                r = self.ctx.request.get(url)
                if LOGIN_PAGE.search(r.url):
                    raise LoginNeeded("please log in again")
                if r.status >= 500:
                    raise BrowserError(f"server answered {r.status}")
                if not r.ok:
                    raise ValueError(f"file not available: {r.status}")
                body = r.body()
                if len(body) > MAX_FILE:
                    raise ValueError("file is too large")
                return body
            except BrowserError as e:
                if i == tries - 1:
                    raise
                log.warning("download failed (%s), trying again", str(e).splitlines()[0])
                self.sleep(2.0 * 2**i)
        raise AssertionError("unreachable")
