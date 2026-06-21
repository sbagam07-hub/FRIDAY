from __future__ import annotations

import html
import os
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus, unquote

from friday_environment import env_int, env_path, load_environment


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


@dataclass(frozen=True)
class WebPage:
    url: str
    title: str
    text: str
    screenshot_path: str = ""


class BingSearchClient:
    """Small Bing HTML search client using only Python's standard library."""

    def __init__(self, timeout_seconds: int = 20) -> None:
        load_environment()
        self.timeout_seconds = timeout_seconds
        self.verify_ssl = os.getenv("FRIDAY_VERIFY_SSL", "true").lower() not in {"0", "false", "no"}
        self.web_root = env_path("FRIDAY_WEB_DIR", "C:/FRIDAY OPT/Web")
        self.use_browser = os.getenv("FRIDAY_WEB_SCREENSHOT", "false").lower() not in {"0", "false", "no"}
        self.full_page_screenshots = os.getenv("FRIDAY_WEB_FULL_PAGE_SCREENSHOT", "false").lower() in {"1", "true", "yes"}
        self.browser_timeout_ms = env_int("FRIDAY_WEB_BROWSER_TIMEOUT_MS", 8000)
        self.browser_channel = os.getenv("FRIDAY_WEB_BROWSER_CHANNEL", "").strip() or None
        self._playwright = None
        self._browser = None
        self._page = None

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        return self._search_bing(query, limit=limit)

    def _search_bing(self, query: str, limit: int = 5) -> list[SearchResult]:
        url = f"https://www.bing.com/search?q={quote_plus(query)}&setmkt=en-US&setlang=en-US"
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0"
            },
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout_seconds,
                context=self._ssl_context(),
            ) as response:
                page = response.read().decode("utf-8", errors="replace")
        except urllib.error.URLError:
            if not self.verify_ssl:
                return []
            try:
                with urllib.request.urlopen(
                    request,
                    timeout=self.timeout_seconds,
                    context=ssl._create_unverified_context(),
                ) as response:
                    page = response.read().decode("utf-8", errors="replace")
            except (urllib.error.URLError, TimeoutError):
                return []
        except TimeoutError:
            return []

        return self._parse_results(page, limit=limit)

    def _search_yahoo(self, query: str, limit: int = 5) -> list[SearchResult]:
        url = f"https://search.yahoo.com/search?p={quote_plus(query)}"
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout_seconds,
                context=self._ssl_context(),
            ) as response:
                page = response.read().decode("utf-8", errors="replace")
        except urllib.error.URLError:
            if not self.verify_ssl:
                return []
            try:
                with urllib.request.urlopen(
                    request,
                    timeout=self.timeout_seconds,
                    context=ssl._create_unverified_context(),
                ) as response:
                    page = response.read().decode("utf-8", errors="replace")
            except (urllib.error.URLError, TimeoutError):
                return []
        except TimeoutError:
            return []

        return self._parse_yahoo_results(page, limit=limit)

    def fetch_page(self, url: str, max_chars: int = 6000) -> Optional[WebPage]:
        if self.use_browser:
            browser_page = self.fetch_page_with_browser(url, max_chars=max_chars)
            if browser_page is not None:
                return browser_page

        if not url.startswith(("http://", "https://")):
            return None

        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout_seconds,
                context=self._ssl_context(),
            ) as response:
                content_type = response.headers.get("Content-Type", "")
                if "text/html" not in content_type and "application/xhtml" not in content_type:
                    return None
                page = response.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None

        title = self._extract_title(page)
        text = self._html_to_text(page)
        if not text:
            return None

        return WebPage(url=url, title=title, text=text[:max_chars])

    def browser_search_page(self, query: str, max_chars: int = 10000) -> Optional[WebPage]:
        url = f"https://www.bing.com/search?q={quote_plus(query)}&setmkt=en-US&setlang=en-US"
        return self._observe_with_browser(url, "search", max_chars=max_chars)

    def fetch_page_with_browser(self, url: str, max_chars: int = 10000) -> Optional[WebPage]:
        return self._observe_with_browser(url, "page", max_chars=max_chars)

    def observe_urls(self, targets: list[tuple[str, str]], max_chars: int = 10000) -> list[WebPage]:
        if not targets:
            return []

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return []

        observations: list[WebPage] = []
        try:
            page = self._browser_page(sync_playwright)
            for url, prefix in targets:
                observation = self._observe_with_page(page, url, prefix, max_chars=max_chars)
                if observation is not None:
                    observations.append(observation)
        except Exception:
            return observations

        return observations

    def _browser_page(self, sync_playwright):
        if self._page is not None:
            return self._page

        self._playwright = sync_playwright().start()
        launch_options = {"headless": True}
        if self.browser_channel:
            launch_options["channel"] = self.browser_channel
        self._browser = self._playwright.chromium.launch(**launch_options)
        self._page = self._browser.new_page(viewport={"width": 1365, "height": 900})
        self._page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in {"image", "media", "font"}
            else route.continue_(),
        )
        return self._page

    def _observe_with_browser(self, url: str, prefix: str, max_chars: int) -> Optional[WebPage]:
        if not url.startswith(("http://", "https://")):
            return None

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return None

        web_root = self._writable_web_root()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_prefix = re.sub(r"[^a-zA-Z0-9_-]+", "-", prefix).strip("-") or "web"
        screenshot_path = web_root / f"{safe_prefix}-{stamp}.png"

        playwright = None
        browser = None
        try:
            playwright = sync_playwright().start()
            launch_options = {"headless": True}
            if self.browser_channel:
                launch_options["channel"] = self.browser_channel
            browser = playwright.chromium.launch(**launch_options)
            page = browser.new_page(viewport={"width": 1365, "height": 900})
            page.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type in {"image", "media", "font"}
                else route.continue_(),
            )
            return self._observe_with_page(page, url, prefix, max_chars=max_chars)
        except Exception:
            return None
        finally:
            if browser is not None:
                browser.close()
            if playwright is not None:
                playwright.stop()

    def _observe_with_page(self, page, url: str, prefix: str, max_chars: int) -> Optional[WebPage]:
        if not url.startswith(("http://", "https://")):
            return None

        web_root = self._writable_web_root()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_prefix = re.sub(r"[^a-zA-Z0-9_-]+", "-", prefix).strip("-") or "web"
        screenshot_path = web_root / f"{safe_prefix}-{stamp}.png"

        try:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=self.browser_timeout_ms)
            except Exception:
                pass
            try:
                page.wait_for_load_state("networkidle", timeout=500)
            except Exception:
                pass
            title = page.title()
            try:
                text = page.locator("body").inner_text(timeout=2000)
            except Exception:
                text = ""
            page.screenshot(path=str(screenshot_path), full_page=self.full_page_screenshots)
        except Exception:
            return None

        text = " ".join(text.split())
        if not text:
            text = f"Browser screenshot captured for {url}."

        return WebPage(
            url=url,
            title=title,
            text=text[:max_chars],
            screenshot_path=str(screenshot_path),
        )

    def _writable_web_root(self) -> Path:
        candidates = (
            self.web_root,
            Path(tempfile.gettempdir()) / "FRIDAY-Web",
        )
        for candidate in candidates:
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                probe = candidate / ".write-test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
                return candidate
            except OSError:
                continue
        return Path(tempfile.gettempdir())

    def _parse_results(self, page: str, limit: int) -> list[SearchResult]:
        results: list[SearchResult] = []

        blocks = re.findall(
            r'<li[^>]+class="[^"]*\bb_algo\b[^"]*"[^>]*>(.*?)</li>',
            page,
            flags=re.DOTALL,
        )

        if not blocks:
            blocks = [
                match.group(0)
                for match in re.finditer(
                    r"<h2[^>]*>\s*<a[^>]+href=\"[^\"]+\"[^>]*>.*?</a>\s*</h2[^>]*>",
                    page,
                    flags=re.DOTALL,
                )
            ]

        for block in blocks:
            title_match = re.search(
                r"<h2[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>\s*</h2[^>]*>",
                block,
                flags=re.DOTALL,
            )
            if not title_match:
                continue

            url = self._normalize_url(html.unescape(title_match.group(1)))
            title = self._clean_html(title_match.group(2))
            snippet = self._extract_snippet(block)

            if title and url:
                results.append(SearchResult(title=title, url=url, snippet=snippet))

            if len(results) >= limit:
                break

        return results

    def _parse_yahoo_results(self, page: str, limit: int) -> list[SearchResult]:
        results: list[SearchResult] = []
        matches = re.findall(
            r"<h3[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>",
            page,
            flags=re.DOTALL | re.IGNORECASE,
        )

        for href, title_html in matches:
            url = self._normalize_yahoo_url(html.unescape(href))
            title = self._clean_html(title_html)
            if not url.startswith(("http://", "https://")):
                continue
            if "search.yahoo.com" in url or "video.search.yahoo.com" in url:
                continue
            if title and url:
                results.append(SearchResult(title=title, url=url, snippet=""))
            if len(results) >= limit:
                break

        return results

    def _normalize_yahoo_url(self, url: str) -> str:
        marker = "/RU="
        if marker not in url:
            return url

        encoded = url.split(marker, 1)[1].split("/RK=", 1)[0]
        decoded = unquote(encoded)
        if decoded.startswith(("http://", "https://")):
            return decoded
        return url

    def _extract_snippet(self, block: str) -> str:
        snippet_match = re.search(r'<p[^>]*>(.*?)</p>', block, flags=re.DOTALL)
        if not snippet_match:
            return ""

        return self._clean_html(snippet_match.group(1))

    def _normalize_url(self, url: str) -> str:
        if "bing.com/ck/a" not in url:
            return url

        match = re.search(r"[?&]u=([^&]+)", url)
        if not match:
            return url

        encoded = match.group(1)
        if encoded.startswith("a1"):
            encoded = encoded[2:]

        try:
            import base64

            padding = "=" * (-len(encoded) % 4)
            decoded = base64.urlsafe_b64decode(encoded + padding).decode("utf-8", errors="replace")
            if decoded.startswith(("http://", "https://")):
                return decoded
        except Exception:
            return url

        return url

    @staticmethod
    def _clean_html(value: str) -> str:
        text = re.sub(r"<.*?>", " ", value, flags=re.DOTALL)
        text = html.unescape(text)
        return " ".join(text.split())

    def _ssl_context(self) -> ssl.SSLContext | None:
        if self.verify_ssl:
            return None
        return ssl._create_unverified_context()

    @classmethod
    def _extract_title(cls, page: str) -> str:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", page, flags=re.DOTALL | re.IGNORECASE)
        if not title_match:
            return ""
        return cls._clean_html(title_match.group(1))

    @classmethod
    def _html_to_text(cls, page: str) -> str:
        embedded_data = cls._extract_embedded_data(page)
        page = re.sub(r"<script.*?</script>", " ", page, flags=re.DOTALL | re.IGNORECASE)
        page = re.sub(r"<style.*?</style>", " ", page, flags=re.DOTALL | re.IGNORECASE)
        visible_text = cls._clean_html(page)
        return " ".join(part for part in (embedded_data, visible_text) if part).strip()

    @classmethod
    def _extract_embedded_data(cls, page: str) -> str:
        scripts = re.findall(
            r"<script([^>]*)>(.*?)</script>",
            page,
            flags=re.DOTALL | re.IGNORECASE,
        )
        useful_chunks: list[str] = []
        for attributes, body in scripts:
            lowered_attributes = attributes.lower()
            lowered_body = body.lower()
            if (
                "application/ld+json" in lowered_attributes
                or "__next_data__" in lowered_attributes
                or "application/json" in lowered_attributes
                or '"props"' in lowered_body
                or '"@context"' in lowered_body
            ):
                useful_chunks.append(body[:20000])

        if not useful_chunks:
            return ""

        text = cls._clean_html("\n".join(useful_chunks))
        try:
            text = bytes(text, "utf-8").decode("unicode_escape")
        except UnicodeDecodeError:
            pass
        return text


def format_results_for_model(results: list[SearchResult]) -> str:
    lines: list[str] = []
    for index, result in enumerate(results, start=1):
        lines.append(f"[{index}] {result.title}")
        lines.append(f"URL: {result.url}")
        if result.snippet:
            lines.append(f"Snippet: {result.snippet}")
        lines.append("")

    return "\n".join(lines).strip()


def format_pages_for_model(pages: list[WebPage]) -> str:
    lines: list[str] = []
    for index, page in enumerate(pages, start=1):
        lines.append(f"[source page {index}] {page.title or page.url}")
        lines.append(f"URL: {page.url}")
        if page.screenshot_path:
            lines.append(f"Screenshot: {page.screenshot_path}")
        lines.append(f"Text: {page.text}")
        lines.append("")

    return "\n".join(lines).strip()
