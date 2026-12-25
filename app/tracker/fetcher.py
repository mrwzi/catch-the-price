"""Downloads product pages, using the method that works best for each website.

Methods used by the local app:
  fast     - a direct download, or plain requests when the optional transport is absent
  hidden   - a browser rendering the page in the background

The browser keeps its own cookie profile in data/browser-profile, so shops see a
returning visitor instead of a brand-new bot each time. The method that worked is
remembered per website, so the next check starts with it.
"""
from __future__ import annotations

import importlib
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as TimedOut
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config
from .parser import is_block_page, read_page

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
METHODS = ("fast", "hidden")
LABELS = {"fast": "", "hidden": " (browser)"}

chrome_like = None  # curl_cffi.requests, set by load_extras()


class FetchError(Exception):
    """A page could not be read. The message is shown to the user as is."""


class ReaderSetupRequired(FetchError):
    """Basic reading failed and the optional browser reader is not installed."""


# ---------------------------------------------------------------- optional extras

def load_extras() -> dict:
    """(Re)load the optional strong readers. Safe to call again after installing them."""
    global chrome_like
    importlib.invalidate_caches()
    try:
        chrome_like = importlib.import_module("curl_cffi.requests")
    except Exception:
        chrome_like = None
    return capabilities()


def capabilities() -> dict:
    return {"chrome_like": chrome_like is not None,
            "browser": importlib.util.find_spec("playwright") is not None}


def site_of(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


# ---------------------------------------------------------------- the fetcher

class Fetcher:
    """One check run. Use as `with Fetcher(memory) as f: f.check(url)`.
    The background browser is started only if a site needs it, and reused for the whole run."""

    def __init__(self, memory: dict | None = None, profile: str = "browser-profile"):
        self.memory = memory if memory is not None else {}  # site -> method that worked last
        self.profile = config.DATA_DIR / profile
        self.session = requests.Session()
        self.session.mount("https://", HTTPAdapter(max_retries=Retry(total=1, backoff_factor=1,
                                                                     status_forcelist=[500, 502, 504])))
        self.session.headers.update(HEADERS)
        self._playwright = None
        self._context = None
        self._context_mode = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        for closer in (lambda: self._context and self._context.close(),
                       lambda: self._playwright and self._playwright.stop()):
            try:
                closer()
            except Exception:
                pass
        self._context = self._playwright = self._context_mode = None

    # ------------------------------------------------------------ public

    def check(self, url: str, anchor: dict | None = None) -> dict:
        """Read one product page, trying the remembered method first. Raises FetchError if all fail."""
        site = site_of(url)
        remembered = self.memory.get(site, "fast")
        if remembered not in METHODS:  # old installations may remember the removed window method
            remembered = "fast"
        order = [remembered] + [m for m in METHODS if m != remembered]
        if not capabilities()["browser"]:
            order = ["fast"]

        page_without_price, errors = None, []
        for method in order:
            try:
                html = self._get(method, url)
            except FetchError as exc:
                if "not found" in str(exc).lower():
                    raise
                errors.append(str(exc))
                continue
            if html is None:
                continue
            info = read_page(html, url, anchor)
            if info["price"] and not info["blocked"]:
                self.memory[site] = method
                info["method"] += LABELS[method]
                return info
            if not info["blocked"] and page_without_price is None:
                page_without_price = info

        if page_without_price:
            return page_without_price  # the page loaded, just no price: the user can pick one
        if not capabilities()["browser"]:
            raise ReaderSetupRequired(
                "Basic reading could not get a price. The optional page reader is not installed. "
                "Open Settings to install it; some retailers may still restrict checks."
            )
        real = [e for e in errors if e != "blocked"]
        raise FetchError(real[0] if real and len(real) == len(errors) else "This shop blocked the check this time")

    # ------------------------------------------------------------ methods

    def _get(self, method: str, url: str) -> str | None:
        if method == "fast":
            return self._download(url)
        if method == "hidden":
            return self._browser_get(url)
        raise FetchError("Unknown page reader method")

    def _download(self, url: str) -> str:
        try:
            if chrome_like:
                response = chrome_like.get(url, impersonate="chrome", timeout=config.REQUEST_TIMEOUT,
                                           headers={"Accept-Language": HEADERS["Accept-Language"]})
            else:
                response = self.session.get(url, timeout=(8, config.REQUEST_TIMEOUT))
        except Exception as exc:
            text = str(exc).lower()
            if any(k in text for k in ("name resolution", "getaddrinfo", "nodename", "no address")):
                raise FetchError("Could not reach the site. Check your internet or the link") from exc
            if "timed out" in text or "timeout" in text:
                raise FetchError("The shop took too long to answer") from exc
            raise FetchError("blocked") from exc  # reset/refused connections are almost always bot protection

        if response.status_code in (404, 410):
            raise FetchError("Page not found. The link may be wrong or removed")
        if response.status_code in (401, 403, 429, 503):
            raise FetchError("blocked")
        if response.status_code >= 400:
            raise FetchError(f"The shop answered with error {response.status_code}")
        return response.text

    def _browser(self):
        """Start (or reuse) a browser with a saved cookie profile. None if no browser is available."""
        if self._context:
            return self._context
        if not self._playwright:
            from playwright.sync_api import sync_playwright
            self._playwright = sync_playwright().start()

        self.profile.mkdir(parents=True, exist_ok=True)
        for channel in ("msedge", "chrome", None):  # your own Edge or Chrome first
            try:
                self._context = self._playwright.chromium.launch_persistent_context(
                    str(self.profile), channel=channel, headless=True, locale="en-US",
                    viewport={"width": 1280, "height": 900})
                self._context_mode = "hidden"
                return self._context
            except Exception:
                continue
        return None

    def _browser_get(self, url: str) -> str | None:
        try:
            context = self._browser()
        except Exception:
            return None
        if not context:
            return None
        page = context.new_page()
        html = None
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=config.BROWSER_TIMEOUT_MS)
            for _ in range(12):  # up to ~10s for JavaScript product prices to load
                page.wait_for_timeout(800)
                # read the page with a time limit: a page stuck in its own JavaScript can't hang us
                html = page.locator("html").evaluate("el => el.outerHTML", timeout=5000)
                if not is_block_page(html) and read_page(html, url)["price"]:
                    break
        except Exception:
            pass  # keep whatever we managed to read
        finally:
            try:
                page.close(run_before_unload=False)
            except Exception:
                pass
        return html


class SafeFetcher:
    """A Fetcher with a hard time limit per product.

    The browser runs on its own thread. If a page freezes it, we stop waiting, start a
    fresh browser for the next product, and let the frozen one close in the background.
    One bad page can never block the rest of the queue.
    """

    def __init__(self, memory: dict | None = None, timeout: float | None = None):
        self.memory = memory if memory is not None else {}
        self.timeout = timeout or config.CHECK_TIMEOUT
        self._restarts = 0
        self._new_worker()

    def _new_worker(self):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fetch")
        self._fetcher: Fetcher | None = None

    def _run(self, url, anchor):
        if self._fetcher is None:  # created on the worker thread: browser objects must stay on one thread
            # a frozen browser keeps its profile locked, so a replacement gets its own profile folder
            profile = "browser-profile" if not self._restarts else f"browser-profile-{self._restarts}"
            self._fetcher = Fetcher(self.memory, profile)
        return self._fetcher.check(url, anchor)

    def check(self, url: str, anchor: dict | None = None) -> dict:
        future = self._pool.submit(self._run, url, anchor)
        try:
            return future.result(timeout=self.timeout)
        except TimedOut:
            frozen_pool, frozen = self._pool, self._fetcher
            self._restarts += 1
            self._new_worker()
            frozen_pool.submit(lambda: frozen and frozen.close())  # runs once the frozen page lets go
            frozen_pool.shutdown(wait=False)
            raise FetchError(f"The page didn't finish loading within {int(self.timeout)} seconds") from None

    def close(self):
        future = self._pool.submit(lambda: self._fetcher and self._fetcher.close())
        try:
            future.result(timeout=15)
        except Exception:
            pass
        self._pool.shutdown(wait=False)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


load_extras()
