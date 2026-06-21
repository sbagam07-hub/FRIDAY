from __future__ import annotations

import json
import os
import re
import subprocess
import webbrowser
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote_plus

from friday_apps import AppCatalog
from friday_environment import env_int, env_path, load_environment
from friday_model import ModelClient, build_model_client
from friday_memory import MemoryHandler, MemoryStore
from friday_web import BingSearchClient, format_pages_for_model, format_results_for_model


@dataclass
class LocalCommandHandler:
    """
    Handles safe local commands.

    This starts in dry-run mode so FRIDAY can prove the agent flow without
    launching apps or changing the computer unexpectedly.
    """

    dry_run: bool = True
    app_catalog: AppCatalog = field(default_factory=AppCatalog)

    def __call__(self, command: str) -> Optional[str]:
        lowered = command.lower().strip()

        if lowered.startswith(("open ", "launch ", "start ")):
            app_name = self._extract_target(lowered)
            if self._looks_like_url(app_name):
                return self._open_url(app_name)
            return self._open_app(app_name)

        if lowered.startswith(("close ", "stop ")):
            app_name = self._extract_target(lowered)
            return self._close_app(app_name)

        if lowered.startswith(("volume", "set volume", "mute", "unmute")):
            return "Volume control is routed locally, but it is not wired to Windows audio yet."

        if lowered.startswith(("play", "pause", "resume")):
            return "Media control is routed locally, but media keys are not wired yet."

        return None

    def _extract_target(self, command: str) -> str:
        for prefix in ("open ", "launch ", "start ", "close ", "stop "):
            if command.startswith(prefix):
                return command.removeprefix(prefix).strip()
        return command

    def _open_app(self, app_name: str) -> str:
        match = self.app_catalog.find(app_name)

        if match is None:
            return f"I could not find an installed app matching '{app_name}'."

        resolved = match.command

        if self.dry_run:
            return (
                f"Local route selected. I would open {match.name} "
                f"using '{resolved}' ({match.source})."
            )

        try:
            if self._is_direct_executable(resolved):
                subprocess.Popen([resolved], shell=False)
            else:
                os.startfile(resolved)
        except FileNotFoundError:
            return f"I tried to open {app_name}, but Windows could not find '{resolved}'."
        except OSError as error:
            return f"I tried to open {app_name}, but Windows returned an error: {error}"

        return f"Opening {match.name}."

    def _open_url(self, url: str) -> str:
        if self.dry_run:
            return f"Local route selected. I would open {url} in your browser."

        try:
            os.startfile(url)
        except OSError as error:
            return f"I tried to open {url}, but Windows returned an error: {error}"

        return f"Opening {url}."

    def _close_app(self, app_name: str) -> str:
        process_name = self._process_name_for(app_name)

        if self.dry_run:
            return f"Local route selected. I would close {app_name} using '{process_name}'."

        result = subprocess.run(
            ["taskkill", "/IM", process_name],
            capture_output=True,
            text=True,
            timeout=10,
        )

        if result.returncode == 0:
            return f"Closed {app_name}."

        details = (result.stderr or result.stdout).strip()
        return f"I tried to close {app_name}, but Windows said: {details}"

    def _process_name_for(self, app_name: str) -> str:
        match = self.app_catalog.find(app_name)
        if match is not None:
            command = match.command.strip('"')
            suffix = Path(command).suffix.lower()
            if suffix == ".exe":
                return Path(command).name

        normalized = re.sub(r"[^a-zA-Z0-9_.-]+", "", app_name).strip(".")
        if not normalized:
            normalized = app_name.strip()
        if normalized.lower().endswith(".exe"):
            return normalized
        return f"{normalized}.exe"

    @staticmethod
    def _is_path(value: str) -> bool:
        return "\\" in value or "/" in value or value.lower().endswith((".exe", ".lnk"))

    @staticmethod
    def _is_direct_executable(value: str) -> bool:
        return ("\\" in value or "/" in value) and value.lower().endswith(".exe")

    @staticmethod
    def _looks_like_url(value: str) -> bool:
        if value.startswith(("http://", "https://", "www.")):
            return True
        if value.lower().startswith("localhost"):
            return True
        if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:/[^\s]*)?", value):
            return True
        if re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}(?::\d+)?(?:/[^\s]*)?",
            value,
            flags=re.IGNORECASE,
        ):
            return True
        return False


@dataclass
class WebHandler:
    """Uses search and browser/page evidence to answer web-routed requests."""

    dry_run: bool = True
    model: Optional[ModelClient] = None
    browser: str = ""
    search_limit: int = 8
    max_steps: int = 3
    open_results: int = 2
    min_sources: int = 2
    fast_web: bool = True
    keep_screenshots: bool = False
    debug: bool = False
    debug_events: list[str] = field(default_factory=list)
    search_client: BingSearchClient = field(default_factory=BingSearchClient)
    progress_callback: Optional[Callable[[str], None]] = None

    def __call__(self, query: str) -> str:
        self.debug_events = []
        cleaned_query = self._clean_query(query)
        url = self._search_url(cleaned_query)
        self._debug(f"input: {query}")
        self._debug(f"cleaned query: {cleaned_query}")
        self._report_progress(f"Route: web")
        self._report_progress(f"Search query: {cleaned_query}")

        if self.dry_run:
            browser_name = self.browser or "the default browser"
            return f"Web route selected. I would open this search in {browser_name}: {url}"

        try:
            self._report_progress(f"Opening browser search: {url}")
            self._open_search_url(url)
        except OSError as error:
            return f"I tried to open the web search, but Windows returned an error: {error}"

        return f"Opened search for: {cleaned_query}"

    def _open_search_url(self, url: str) -> None:
        if os.name == "nt":
            os.startfile(url)
            return

        if self.browser:
            try:
                if os.path.isfile(self.browser):
                    webbrowser.register("custom-browser", None, webbrowser.BackgroundBrowser(self.browser))
                    webbrowser.get("custom-browser").open(url)
                    return
                webbrowser.get(self.browser).open(url)
                return
            except Exception:
                pass
            try:
                subprocess.Popen(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        "Start-Process -FilePath $args[0] -ArgumentList $args[1]",
                        self.browser,
                        url,
                    ],
                    shell=False,
                )
                return
            except OSError:
                pass
        webbrowser.open(url)

    def _report_progress(self, message: str) -> None:
        if self.progress_callback is not None:
            self.progress_callback(message)

    def _answer_from_search(self, query: str) -> str:
        if self.fast_web:
            return self._answer_from_fast_search(query)

        search_candidates = self._make_search_candidates(query)
        self._debug_list("search candidates", search_candidates)
        search_query = search_candidates.pop(0)
        all_results = []
        answer_results = []
        source_pages = []
        seen_urls = set()
        search_observations = []

        try:
            for step in range(self.max_steps):
                self._debug(f"step {step + 1}: query={search_query}")
                results = self.search_client.search(search_query, limit=self.search_limit)
                self._debug_results(results)
                for result in results:
                    if result.url not in seen_urls:
                        seen_urls.add(result.url)
                        all_results.append(result)

                review = self._review_search_results(query, search_query, results)
                self._debug(f"search review: {self._debug_json(review)}")
                relevant_results = self._filter_relevant_results(query, results)
                self._debug(f"relevant results: {len(relevant_results)}")
                observe_targets = [(self._search_url(search_query), "search")]
                observed_results = []
                for index in review.get("useful_result_indexes", []):
                    if not isinstance(index, int) or index < 1 or index > len(results):
                        continue
                    result = results[index - 1]
                    if result not in relevant_results:
                        continue
                    observe_targets.append((result.url, "page"))
                    observed_results.append(result)

                if not observed_results and review.get("status") == "answerable":
                    observed_results = relevant_results[: self.open_results]
                    observe_targets.extend((result.url, "page") for result in observed_results)
                self._debug_list(
                    "opening results",
                    [f"{result.title} | {result.url}" for result in observed_results],
                )

                observations = self.search_client.observe_urls(observe_targets, max_chars=80000)
                step_pages = []
                if observations:
                    search_observations.extend(observations[:1])
                    for result, page in zip(observed_results, observations[1:]):
                        compacted = self._compact_page_for_question(query, search_query, page, result)
                        evidence_page = self._extract_page_evidence(query, compacted)
                        if evidence_page is not None:
                            step_pages.append(evidence_page)
                            self._debug_source_note(evidence_page)

                if not step_pages and observed_results:
                    original_browser_mode = self.search_client.use_browser
                    self.search_client.use_browser = False
                    try:
                        for result in observed_results:
                            page = self.search_client.fetch_page(result.url, max_chars=80000)
                            if page is None:
                                continue
                            compacted = self._compact_page_for_question(query, search_query, page, result)
                            evidence_page = self._extract_page_evidence(query, compacted)
                            if evidence_page is not None:
                                step_pages.append(evidence_page)
                                self._debug_source_note(evidence_page)
                    finally:
                        self.search_client.use_browser = original_browser_mode

                evidence_review = self._review_source_pages(query, search_query, step_pages, results)
                self._debug(f"evidence review: {self._debug_json(evidence_review)}")
                if evidence_review.get("status") == "answerable":
                    source_pages.extend(step_pages)
                    answer_results.extend(relevant_results)
                    if len(source_pages) >= self.min_sources:
                        break

                if review.get("status") == "answerable" and not observe_targets[1:]:
                    break

                if not review.get("useful_result_indexes") and search_candidates:
                    next_query = search_candidates.pop(0)
                else:
                    next_query = self._sanitize_retry_query(query, str(review.get("next_query", "")).strip())
                    next_query = self._improve_query(next_query) if next_query else ""
                if not next_query or next_query.lower() == search_query.lower():
                    next_query = self._make_repair_query(query, search_query, results)
                if (not next_query or next_query.lower() == search_query.lower()) and search_candidates:
                    next_query = search_candidates.pop(0)
                if not next_query or next_query.lower() == search_query.lower():
                    break
                if not self._is_retry_query_anchored(query, next_query):
                    self._debug(f"stopping: retry query not anchored: {next_query}")
                    break
                self._debug(f"next query: {next_query}")
                search_query = next_query

            if not all_results and not source_pages and not search_observations:
                return ""

            context = format_results_for_model(answer_results or self._filter_relevant_results(query, all_results))
            observation_context = format_pages_for_model(search_observations)
            page_context = format_pages_for_model(source_pages)
            prompt = (
                "Answer the user's question using only these browser observations, search results, and fetched source evidence notes. "
                "Answer in English unless the user explicitly requested another language. "
                "If the evidence is weak or conflicting, say what is missing instead of guessing. "
                "Keep the answer to four sentences or fewer unless the user asks for detail. "
                "Start with a direct answer to the exact user question. "
                "Treat search results as leads, not proof, unless a fetched source evidence note directly supports the same claim. "
                "If source evidence notes disagree, state the disagreement and cite which sources say what. "
                "If source evidence notes directly answer the question with the same claim, state that claim directly. "
                "Do not weaken a direct claim into vague wording unless the evidence itself is vague. "
                "Preserve the user's exact scope, entity, and time intent; do not substitute a related question that is easier to answer. "
                "Do not summarize unrelated page sections unless they are needed for the answer. "
                "Use screenshoted browser observations as evidence of what FRIDAY actually saw. "
                "Use this format:\n"
                "Answer: <direct answer>\n"
                "Sources: <source URLs>\n"
                "Screenshots: <screenshot paths>\n\n"
                f"User question: {query}\n"
                f"Final search query used: {search_query}\n"
                f"Browser search observations:\n{observation_context or 'none'}\n\n"
                f"Search results:\n{context or 'none'}\n\n"
                f"Fetched source evidence notes:\n{page_context or 'none'}"
            )
            answer = self.model.ask(prompt)
            evidence = self._evidence_footer(search_observations, answer_results, source_pages)
            focused_answer = self._focus_web_answer(query, answer) if self._should_focus_answer(answer) else answer
            final = f"{focused_answer}\n\n{evidence}" if evidence else focused_answer
            return self._append_debug_trace(final)
        finally:
            self._cleanup_screenshots(search_observations, source_pages)

    def _answer_from_fast_search(self, query: str) -> str:
        search_query = self._make_search_query(query)
        self._debug(f"fast search query: {search_query}")
        self._report_progress(f"Searching for: {search_query}")

        results = self.search_client.search(search_query, limit=self.search_limit)
        self._debug_results(results)
        if not results:
            return ""

        self._report_progress(f"Found {len(results)} results")
        for idx, result in enumerate(results[: min(5, len(results))], 1):
            self._report_progress(f"Result {idx}: {result.title} - {result.url}")

        relevant_results = self._filter_relevant_results(query, results)
        if not relevant_results:
            relevant_results = results[: min(len(results), 3)]

        pages = []
        for idx, result in enumerate(relevant_results[: self.open_results], 1):
            self._report_progress(f"Reading page {idx}: {result.title}")
            page = self.search_client.fetch_page(result.url, max_chars=8000)
            if page is not None:
                pages.append(page)

        self._report_progress("Generating summary from search evidence")
        prompt = (
            "Answer the user's question using only the following web search evidence. "
            "Be useful, direct, and concise. Maximum two short sentences. "
            "No analogies, no jokes, no background essay, and no unrelated examples. "
            "Prefer the fetched page text when available; otherwise use result titles and snippets as weaker evidence. "
            "If the evidence does not directly answer the question, say so clearly.\n\n"
            f"User question: {query}\n\n"
            f"Search query: {search_query}\n\n"
            f"Search results:\n{format_results_for_model(relevant_results) or 'none'}\n\n"
            f"Fetched pages:\n{format_pages_for_model(pages) or 'none'}\n\n"
            "Use this format:\n"
            "Answer: <short helpful answer>\n"
            "Sources:\n"
            "- <source URL>\n"
        )

        answer = self.model.ask(prompt)
        evidence = self._evidence_footer([], relevant_results, pages)
        visible = self._strip_answer_prefix(answer)
        if "Sources:" in visible:
            return self._append_debug_trace(visible)
        return self._append_debug_trace(f"{visible}\n\n{evidence}" if evidence else visible)

    def _answer_from_evidence(
        self,
        query: str,
        search_query: str,
        results: list,
        search_observations: list,
        source_pages: list,
        context: str = "",
        observation_context: str = "",
        page_context: str = "",
    ) -> str:
        context = context or format_results_for_model(results)
        observation_context = observation_context or format_pages_for_model(search_observations)
        page_context = page_context or format_pages_for_model(source_pages)
        prompt = (
            "Answer the user's question using only these browser observations, search results, and fetched source evidence notes. "
            "Answer in English unless the user explicitly requested another language. "
            "Start with the direct answer. Keep it short. "
            "If the evidence is weak or conflicting, say what is missing instead of guessing. "
            "If the search results are off-topic, explicitly say the web search returned off-topic evidence and do not answer from it. "
            "If source evidence notes disagree, state the disagreement and cite which sources say what. "
            "If source evidence notes directly answer the question with the same claim, state that claim directly. "
            "Do not weaken a direct claim into vague wording unless the evidence itself is vague. "
            "Do not choose an answer from a lower-ranked row, related entity, sidebar, advertisement, or unrelated section. "
            "Preserve the user's exact scope, entity, and time intent; do not substitute a related question that is easier to answer. "
            "Do not include unrelated page sections, background, or lists.\n\n"
            f"User question: {query}\n"
            f"Search query used: {search_query}\n"
            f"Browser observations:\n{observation_context or 'none'}\n\n"
            f"Search results:\n{context or 'none'}\n\n"
            f"Fetched source evidence notes:\n{page_context or 'none'}"
        )
        try:
            answer = self.model.ask(prompt)
            evidence = self._evidence_footer(search_observations, results, source_pages)
            focused_answer = self._focus_web_answer(query, answer) if self._should_focus_answer(answer) else answer
            return f"{focused_answer}\n\n{evidence}" if evidence else focused_answer
        finally:
            self._cleanup_screenshots(search_observations, source_pages)

    @staticmethod
    def _should_focus_answer(answer: str) -> bool:
        lines = [line for line in answer.splitlines() if line.strip()]
        return len(answer) > 1200 or len(lines) > 12

    def _focus_web_answer(self, query: str, draft_answer: str) -> str:
        if self.model is None:
            return draft_answer

        prompt = (
            "Rewrite this draft into a concise final answer to the exact user question. "
            "Use only facts present in the draft. Do not add new facts. "
            "If the draft contains a direct answer, preserve that direct answer instead of weakening it. "
            "Do not include unrelated specs, model history, feature lists, or background. "
            "Maximum 3 short sentences. If the draft does not contain enough evidence, say that directly.\n\n"
            f"User question: {query}\n\n"
            f"Draft answer:\n{draft_answer}\n\n"
            "Final answer:"
        )
        focused = self.model.ask(prompt).strip()
        if not focused:
            return draft_answer
        return focused

    def _evidence_footer(self, search_observations: list, results: list, pages: list) -> str:
        urls = []
        screenshots = []

        for item in [*search_observations, *pages]:
            url = getattr(item, "url", "")
            screenshot = getattr(item, "screenshot_path", "")
            if url and url not in urls:
                urls.append(url)
            if screenshot and screenshot not in screenshots:
                screenshots.append(screenshot)

        for result in results[:5]:
            url = getattr(result, "url", "")
            if url and url not in urls:
                urls.append(url)

        lines = []
        if urls:
            lines.append("Sources:")
            lines.extend(f"- {url}" for url in urls[:8])
        if screenshots and self.keep_screenshots:
            lines.append("Screenshots:")
            lines.extend(f"- {path}" for path in screenshots[:5])
        return "\n".join(lines)

    def _debug(self, message: str) -> None:
        if not self.debug:
            return
        cleaned = " ".join(str(message).split())
        if cleaned:
            self.debug_events.append(cleaned)

    def _debug_list(self, title: str, items: list[str], limit: int = 12) -> None:
        if not self.debug:
            return
        self._debug(f"{title}:")
        if not items:
            self._debug("- none")
            return
        for index, item in enumerate(items[:limit], start=1):
            self._debug(f"- {index}. {item}")
        if len(items) > limit:
            self._debug(f"- ... {len(items) - limit} more")

    def _debug_results(self, results: list, limit: int = 8) -> None:
        if not self.debug:
            return
        rows = [
            f"{getattr(result, 'title', '')} | {getattr(result, 'url', '')}"
            for result in results[:limit]
        ]
        self._debug_list("results", rows, limit=limit)

    def _debug_source_note(self, page) -> None:
        if not self.debug:
            return
        url = getattr(page, "url", "")
        text = getattr(page, "text", "")
        preview = " ".join(text.split())[:500]
        self._debug(f"source note: {url} | {preview}")

    def _append_debug_trace(self, answer: str) -> str:
        if not self.debug or not self.debug_events:
            return answer
        max_events = env_int("FRIDAY_WEB_DEBUG_EVENTS", 80)
        trace = "\n".join(f"- {event}" for event in self.debug_events[:max_events])
        if len(self.debug_events) > max_events:
            trace = f"{trace}\n- ... {len(self.debug_events) - max_events} more events"
        return f"{answer}\n\nDebug trace:\n{trace}"

    @staticmethod
    def _debug_json(value: object) -> str:
        try:
            return json.dumps(value, ensure_ascii=True)
        except TypeError:
            return str(value)

    def _filter_relevant_results(self, user_question: str, results: list) -> list:
        anchors = self._anchor_terms(user_question)
        if not anchors:
            return results

        relevant = []
        for result in results:
            haystack = " ".join(
                str(getattr(result, field_name, ""))
                for field_name in ("title", "snippet", "url")
            )
            if self._anchor_overlap(anchors, haystack) > 0:
                relevant.append(result)
        return relevant

    def _compact_page_for_question(self, user_question: str, search_query: str, page, result=None):
        text = getattr(page, "text", "")
        if len(text) <= 12000:
            return page

        result_text = ""
        if result is not None:
            result_text = " ".join(
                str(getattr(result, field_name, ""))
                for field_name in ("title", "snippet", "url")
            )
        anchors = self._anchor_terms(" ".join([user_question, search_query, getattr(page, "title", ""), result_text]))

        chunks = self._rank_text_chunks(text, anchors)
        compacted = "\n...\n".join(chunks)[:18000]

        return replace(page, text=compacted)

    def _extract_page_evidence(self, user_question: str, page):
        if self.model is None:
            return page

        prompt = (
            "Extract the evidence from this single source that directly helps answer the user's exact question. "
            "Use only the provided source text. Do not use outside knowledge. "
            "If the source text only discusses the topic generally but does not contain the specific value, entity, date, status, comparison, or claim requested by the user, return NOT_RELEVANT. "
            "If the source text does not directly support an answer, return NOT_RELEVANT. "
            "If the source contains ordered, table-like, or ranked data, preserve the relevant header/row relationship and identify the row that directly answers the question. "
            "If there is a direct answer, start with it plainly and preserve exact names, positions, dates, and values. "
            "Do not add introductions, background summaries, or unrelated rows. "
            "Use this format: Direct evidence: <exact source-supported answer>. "
            "Then add up to 3 support lines only if needed.\n\n"
            f"User question: {user_question}\n"
            f"Source title: {getattr(page, 'title', '')}\n"
            f"Source URL: {getattr(page, 'url', '')}\n"
            f"Source text:\n{getattr(page, 'text', '')}\n\n"
            "Evidence:"
        )
        evidence = self.model.ask(prompt).strip()
        if not evidence or evidence.upper().startswith("NOT_RELEVANT"):
            return None
        return replace(page, text=evidence[:5000])

    @staticmethod
    def _rank_text_chunks(text: str, anchors: set[str]) -> list[str]:
        chunk_size = 4500
        overlap = 700
        chunks = []
        start = 0
        while start < len(text):
            end = min(len(text), start + chunk_size)
            chunk = text[start:end].strip()
            if chunk:
                terms = WebHandler._anchor_terms(chunk)
                score = len(anchors.intersection(terms))
                chunks.append((score, start, chunk))
            if end >= len(text):
                break
            start = end - overlap

        if not chunks:
            return [text[:12000]]

        selected = [(0, chunks[0][1], chunks[0][2])]
        selected.extend(sorted(chunks, key=lambda item: (-item[0], item[1]))[:4])
        unique = []
        seen_starts = set()
        for _score, chunk_start, chunk in sorted(selected, key=lambda item: item[1]):
            if chunk_start in seen_starts:
                continue
            seen_starts.add(chunk_start)
            unique.append(chunk)
        return unique

    def _is_retry_query_anchored(self, user_question: str, retry_query: str) -> bool:
        anchors = self._anchor_terms(user_question)
        if not anchors:
            return True
        return self._anchor_overlap(anchors, retry_query) > 0

    @classmethod
    def _anchor_overlap(cls, anchors: set[str], text: str) -> int:
        text_terms = cls._anchor_terms(text)
        return len(anchors.intersection(text_terms))

    @staticmethod
    def _anchor_terms(text: str) -> set[str]:
        stopwords = {
            "a",
            "an",
            "and",
            "are",
            "as",
            "at",
            "be",
            "by",
            "can",
            "could",
            "do",
            "does",
            "for",
            "from",
            "give",
            "how",
            "i",
            "in",
            "is",
            "it",
            "latest",
            "look",
            "me",
            "now",
            "of",
            "on",
            "or",
            "please",
            "right",
            "search",
            "show",
            "the",
            "this",
            "to",
            "today",
            "up",
            "was",
            "what",
            "when",
            "where",
            "which",
            "who",
            "why",
            "with",
            "world",
        }
        terms = {
            term
            for term in re.findall(r"[a-z0-9][a-z0-9-]{2,}", text.lower())
            if term not in stopwords
        }
        return terms

    def _cleanup_screenshots(self, search_observations: list, pages: list) -> None:
        if self.keep_screenshots:
            return

        for item in [*search_observations, *pages]:
            screenshot = getattr(item, "screenshot_path", "")
            if not screenshot:
                continue
            try:
                Path(screenshot).unlink()
            except OSError:
                pass

    def _review_search_results(self, user_question: str, search_query: str, results: list) -> dict[str, object]:
        context = format_results_for_model(results)
        prompt = (
            "You are FRIDAY's web-search evaluator. Decide whether these search results are useful "
            "for answering the user. Return ONLY valid JSON.\n\n"
            "JSON schema:\n"
            "{\"status\":\"answerable|retry\",\"useful_result_indexes\":[1,2],\"next_query\":\"...\",\"reason\":\"...\"}\n\n"
            "Rules:\n"
            "- status is answerable only when the results likely contain direct evidence for the question.\n"
            "- useful_result_indexes should point to results worth opening for source text.\n"
            "- If results are off-topic, retry with a better short search query.\n"
            "- If the user asks for current/latest/live information, keep that time intent; do not add an old year unless asked.\n"
            "- If a broad query fails, next_query should target likely authoritative sources, indexes, official docs, or primary references.\n"
            "- For rankings, prefer reputable indexes, reports, official data, or publications over forums.\n"
            "- If the results are forums, unrelated communities, ads, login pages, or generic pages that do not answer the question, status must be retry.\n"
            "- next_query must be materially different from the failed query when status is retry.\n"
            "- Do not answer the user here.\n\n"
            f"User question: {user_question}\n"
            f"Search query: {search_query}\n"
            f"Results:\n{context or 'none'}\n"
            "JSON:"
        )
        raw = self.model.ask(prompt)
        parsed = self._parse_json_object(raw)
        if not parsed:
            return {"status": "answerable", "useful_result_indexes": [1, 2], "next_query": "", "reason": ""}
        return parsed

    def _review_source_pages(
        self,
        user_question: str,
        search_query: str,
        pages: list,
        results: list,
    ) -> dict[str, object]:
        if not pages:
            return {
                "status": "retry",
                "next_query": "",
                "reason": "No useful pages were fetched.",
            }

        page_context = format_pages_for_model(pages)
        result_context = format_results_for_model(results)
        prompt = (
            "You are FRIDAY's evidence evaluator. Decide whether the fetched page text contains enough relevant "
            "evidence to answer the user's exact question. Return ONLY valid JSON.\n\n"
            "JSON schema:\n"
            "{\"status\":\"answerable|retry\",\"next_query\":\"...\",\"reason\":\"...\"}\n\n"
            "Rules:\n"
            "- status is answerable only when the fetched page text directly supports an answer.\n"
            "- If the fetched pages are off-topic, login-only, vague, stale for a current question, only mention related entities, or are related but incomplete, retry.\n"
            "- Related background is not enough; the evidence must contain the specific value, entity, date, status, comparison, or claim requested by the user.\n"
            "- If retrying, provide a better short search query that preserves the user's intent.\n"
            "- Do not answer the user here.\n\n"
            f"User question: {user_question}\n"
            f"Search query: {search_query}\n"
            f"Search results:\n{result_context or 'none'}\n\n"
            f"Fetched pages:\n{page_context or 'none'}\n"
            "JSON:"
        )
        raw = self.model.ask(prompt)
        parsed = self._parse_json_object(raw)
        if not parsed:
            return {"status": "answerable", "next_query": "", "reason": ""}
        return parsed

    @staticmethod
    def _parse_json_object(text: str) -> dict[str, object]:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return {}
            try:
                parsed = json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                return {}
        return parsed if isinstance(parsed, dict) else {}

    def _make_search_query(self, query: str) -> str:
        return self._improve_query(query)

    @staticmethod
    def _strip_answer_prefix(answer: str) -> str:
        cleaned = answer.strip()
        if cleaned.lower().startswith("answer:"):
            return cleaned.split(":", 1)[1].strip()
        return cleaned

    def _make_search_candidates(self, query: str) -> list[str]:
        candidates = [self._make_search_query(query)]
        if self.model is not None:
            prompt = (
                "Generate diverse concise web search query candidates for finding source evidence for the user request. "
                "Include literal wording, synonyms, plural entity type terms inferred from the request, source/database/list/index/tracker terms, and measurement terms implied by the request. "
                "Return ONLY a JSON array of strings. Do not answer the request. Do not name publishers unless the user named them. "
                "Do not add years unless the user asked for a year.\n\n"
                f"User request: {query}\n"
                "JSON:"
            )
            parsed = self._parse_json_array(self.model.ask(prompt))
            for item in parsed:
                candidate = self._improve_query(self._sanitize_retry_query(query, str(item)))
                if candidate:
                    candidates.append(candidate)

        unique = []
        seen = set()
        expanded_candidates = []
        for candidate in candidates:
            expanded_candidates.append(candidate)
            expanded_candidates.extend(self._plural_query_variants(candidate))

        for candidate in expanded_candidates:
            normalized = candidate.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            unique.append(candidate)
        return self._prioritize_search_candidates(unique) or [self._improve_query(query)]

    @staticmethod
    def _prioritize_search_candidates(candidates: list[str]) -> list[str]:
        source_terms = {
            "database",
            "documentation",
            "index",
            "list",
            "official",
            "ranking",
            "registry",
            "report",
            "tracker",
        }

        def score(candidate: str) -> tuple[int, int]:
            terms = WebHandler._anchor_terms(candidate)
            source_score = len(source_terms.intersection(terms))
            first_word = candidate.split()[:1]
            live_penalty = 1 if first_word and WebHandler._has_live_time_intent(first_word[0]) else 0
            return (-source_score, live_penalty)

        return sorted(candidates, key=score)

    @staticmethod
    def _parse_json_array(text: str) -> list[object]:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            start = text.find("[")
            end = text.rfind("]")
            if start == -1 or end == -1 or end <= start:
                return []
            try:
                parsed = json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                return []
        return parsed if isinstance(parsed, list) else []

    @staticmethod
    def _plural_query_variants(query: str) -> list[str]:
        words = query.split()
        variants = []
        source_terms = {"database", "index", "indexes", "indices", "list", "lists", "ranking", "rankings", "registry", "tracker", "trackers"}
        for index, word in enumerate(words[:-1]):
            clean = word.lower().strip(",:;-")
            next_word = words[index + 1].lower().strip(",:;-")
            if next_word not in source_terms:
                continue
            if len(clean) < 4 or clean.endswith(("s", "ss")):
                continue
            plural = f"{words[index]}s"
            variant_words = [*words]
            variant_words[index] = plural
            variants.append(" ".join(variant_words))
        return variants

    def _make_repair_query(self, user_query: str, failed_query: str, results: list) -> str:
        if self.model is None:
            return ""

        context = format_results_for_model(results)
        prompt = (
            "The previous web search did not produce useful evidence. "
            "Write one materially different short Bing query that preserves the user's intent but avoids the off-topic meaning shown in the failed results. "
            "Use semantic synonyms, category terms, and source-oriented terms when helpful. "
            "Prefer the public list, index, tracker, registry, database, documentation, or official category that would contain the answer over repeating the failed wording. "
            "Do not name a specific source unless the user named it. "
            "Do not add a year unless the user asked for that year. "
            "Return only the query, no quotes and no explanation.\n\n"
            f"User request: {user_query}\n"
            f"Failed query: {failed_query}\n"
            f"Failed results:\n{context or 'none'}\n\n"
            "Better query:"
        )
        repaired = self.model.ask(prompt).strip().strip('"')
        if not repaired or len(repaired) > 160 or "\n" in repaired:
            return ""
        return self._improve_query(self._sanitize_retry_query(user_query, repaired))

    @staticmethod
    def _sanitize_retry_query(user_query: str, candidate_query: str) -> str:
        if not candidate_query:
            return ""

        user_years = set(re.findall(r"\b(?:19|20)\d{2}\b", user_query))
        candidate_years = set(re.findall(r"\b(?:19|20)\d{2}\b", candidate_query))
        added_years = candidate_years - user_years
        cleaned = candidate_query
        for year in added_years:
            cleaned = re.sub(rf"\b{re.escape(year)}\b", "", cleaned)

        cleaned = " ".join(cleaned.split()).strip(" -,:;")
        if WebHandler._has_live_time_intent(user_query) and not WebHandler._has_live_time_intent(cleaned):
            cleaned = f"current {cleaned}".strip()
        return cleaned or candidate_query

    @staticmethod
    def _has_live_time_intent(text: str) -> bool:
        lowered = text.lower()
        return any(
            phrase in lowered
            for phrase in (
                "current",
                "latest",
                "live",
                "now",
                "right now",
                "today",
                "up to date",
                "up-to-date",
            )
        )

    def _clean_query(self, query: str) -> str:
        lowered = " ".join(query.strip().split())
        lowered = self._strip_search_prefix(lowered)

        return self._improve_query(lowered)

    def _improve_query(self, query: str) -> str:
        query = query.replace("_", " ")
        cleaned = re.sub(r"([a-z])([A-Z][a-z])", r"\1 \2", query)
        cleaned = re.sub(r"\b(planet|world|person|people|source|official|report|index|list)(official|report|index|list)\b", r"\1 \2", cleaned, flags=re.IGNORECASE)
        cleaned = " ".join(cleaned.split())
        return self._move_leading_live_terms(cleaned)

    @staticmethod
    def _move_leading_live_terms(query: str) -> str:
        words = query.split()
        moved = []
        while words and words[0].lower().strip(",:;-") in {"current", "latest", "live", "today"}:
            moved.append(words.pop(0))
        if not moved:
            return query
        return " ".join([*words, *moved]).strip()

    @staticmethod
    def _strip_search_prefix(query: str) -> str:
        lowered = query.lower()
        prefixes = (
            "search up ",
            "search for ",
            "search ",
            "look up ",
            "google ",
            "find ",
        )
        for prefix in prefixes:
            if lowered.startswith(prefix):
                return query[len(prefix):].strip()
        return query

    def _search_url(self, query: str) -> str:
        return f"https://www.bing.com/search?q={quote_plus(query)}&setmkt=en-US&setlang=en-US"


@dataclass
class ModelHandler:
    """Sends model-routed prompts to the configured model client."""

    client: Optional[ModelClient] = None

    def __call__(self, prompt: str) -> str:
        if self.client is None:
            return (
                "Model route selected. A real model client is not connected yet.\n\n"
                "Start Ollama to enable real model responses.\n\n"
                f"Prompt:\n{prompt}"
            )

        return self.client.ask(prompt)


def build_default_handlers(
    dry_run: bool = True,
    local_dry_run: bool | None = None,
    web_browser: str | None = None,
) -> tuple[ModelHandler, WebHandler, LocalCommandHandler, MemoryHandler]:
    load_environment()
    model_client = build_model_client()
    memory_root = env_path("FRIDAY_MEMORY_DIR", Path("C:/FRIDAY OPT/Memory"))
    memory_store = MemoryStore(memory_root)
    browser_name = web_browser if web_browser is not None else os.getenv("FRIDAY_WEB_BROWSER", "")
    return (
        ModelHandler(client=model_client),
        WebHandler(
            dry_run=dry_run,
            model=model_client,
            browser=browser_name,
            search_limit=env_int("FRIDAY_SEARCH_LIMIT", 5),
            max_steps=env_int("FRIDAY_WEB_MAX_STEPS", 3),
            open_results=env_int("FRIDAY_WEB_OPEN_RESULTS", 2),
            min_sources=env_int("FRIDAY_WEB_MIN_SOURCES", 1),
            fast_web=os.getenv("FRIDAY_WEB_FAST", "true").lower() in {"1", "true", "yes"},
            keep_screenshots=os.getenv("FRIDAY_KEEP_SCREENSHOTS", "false").lower() in {"1", "true", "yes"},
            debug=os.getenv("FRIDAY_WEB_DEBUG", "false").lower() in {"1", "true", "yes"},
        ),
        LocalCommandHandler(dry_run=dry_run if local_dry_run is None else local_dry_run),
        MemoryHandler(store=memory_store, model=model_client),
    )
