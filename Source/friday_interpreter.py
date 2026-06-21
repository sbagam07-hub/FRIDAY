from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class InterpretedCommand:
    original: str
    canonical: str
    changed: bool
    reason: str


class CommandInterpreter:
    """
    Converts casual speech into commands FRIDAY's router can act on.

    This keeps only generic command-shape cleanup locally. Entity-specific
    choices, such as which website URL a name maps to, are left to the model
    router so FRIDAY does not carry a hardcoded site catalog.
    """

    def __init__(self, model: Optional[Callable[[str], str]] = None) -> None:
        self.model = model

    def interpret(self, user_input: str) -> InterpretedCommand:
        original = user_input.strip()
        lowered = self._clean(original)

        if not lowered:
            return InterpretedCommand(original, original, False, "empty input")

        site_command = self._interpret_site_command(original, lowered)
        if site_command is not None:
            return site_command

        app_command = self._interpret_polite_app_command(original, lowered)
        if app_command is not None:
            return app_command

        if self._looks_like_app_launch(lowered):
            return InterpretedCommand(original, original, False, "direct app command")

        if self._should_use_model_interpreter(lowered):
            semantic_command = self._interpret_with_model(original)
            if semantic_command is not None:
                return semantic_command

        return InterpretedCommand(original, original, False, "already canonical")

    def _interpret_site_command(self, original: str, lowered: str) -> InterpretedCommand | None:
        casual_openers = (
            "chuck on",
            "put on",
            "bring up",
            "pull up",
            "load up",
            "go to",
            "take me to",
            "open up",
            "open",
        )

        for opener in casual_openers:
            if lowered.startswith(f"{opener} "):
                target = lowered.removeprefix(f"{opener} ").strip()
                url = self._site_url_for(target)
                if url:
                    return InterpretedCommand(
                        original=original,
                        canonical=f"open {url}",
                        changed=True,
                        reason=f"interpreted '{opener}' as opening a website",
                    )

        return None

    def _interpret_polite_app_command(self, original: str, lowered: str) -> InterpretedCommand | None:
        patterns = (
            r"^(?:can you|could you|would you)(?: please)? open (.+?)(?: for me)?$",
            r"^please open (.+?)(?: for me)?$",
            r"^open the app (.+?)(?: for me)?$",
            r"^(?:can you|could you|would you)(?: please)? launch (.+?)(?: for me)?$",
            r"^(?:can you|could you|would you)(?: please)? start (.+?)(?: for me)?$",
        )

        for pattern in patterns:
            match = re.match(pattern, lowered)
            if match:
                target = match.group(1).strip()
                if target:
                    return InterpretedCommand(
                        original=original,
                        canonical=f"open {target}",
                        changed=True,
                        reason="interpreted polite app launch",
                    )

        return None

    def _site_url_for(self, target: str) -> str | None:
        target = target.strip()
        explicit_url = self._explicit_url_for(target)
        if explicit_url:
            return explicit_url

        without_fillers = re.sub(r"\b(the|website|site|app)\b", "", target).strip()
        known_url = self._known_site_url_for(without_fillers)
        if known_url:
            return known_url

        return self._explicit_url_for(without_fillers)

    @staticmethod
    def _known_site_url_for(target: str) -> str | None:
        normalized = re.sub(r"[^a-z0-9]+", " ", target.lower()).strip()
        known_sites = {
            "amazon": "https://www.amazon.com",
            "bing": "https://www.bing.com",
            "chatgpt": "https://chatgpt.com",
            "discord": "https://discord.com",
            "facebook": "https://www.facebook.com",
            "gmail": "https://mail.google.com",
            "google": "https://www.google.com",
            "instagram": "https://www.instagram.com",
            "netflix": "https://www.netflix.com",
            "reddit": "https://www.reddit.com",
            "spotify": "https://open.spotify.com",
            "twitch": "https://www.twitch.tv",
            "x": "https://x.com",
            "twitter": "https://x.com",
            "youtube": "https://www.youtube.com",
        }
        return known_sites.get(normalized)

    @staticmethod
    def _explicit_url_for(target: str) -> str | None:
        if target.startswith(("http://", "https://")):
            return target

        if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:/[^\s]*)?", target):
            return f"http://{target}"

        if re.fullmatch(r"localhost(?::\d+)?(?:/[^\s]*)?", target, flags=re.IGNORECASE):
            return f"http://{target}"

        if re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}(?::\d+)?(?:/[^\s]*)?",
            target,
            flags=re.IGNORECASE,
        ):
            return f"https://{target}"

        return None

    def _should_use_model_interpreter(self, lowered: str) -> bool:
        command_markers = (
            "chuck on",
            "put on",
            "bring up",
            "pull up",
            "load up",
            "go to",
            "take me to",
            "open",
            "close",
            "start",
            "launch",
            "play",
            "search",
            "find",
            "look up",
            "show me",
        )
        return any(marker in lowered for marker in command_markers)

    def _looks_like_app_launch(self, lowered: str) -> bool:
        if lowered.startswith(("open ", "start ", "launch ", "close ", "stop ")):
            return True

        polite_markers = (
            "can you open ",
            "can you please open ",
            "could you open ",
            "could you please open ",
            "please open ",
            "open the app ",
        )
        return any(marker in lowered for marker in polite_markers)

    def _interpret_with_model(self, original: str) -> InterpretedCommand | None:
        if self.model is None:
            return None

        prompt = (
            "You convert casual assistant requests into one canonical command.\n"
            "Return ONLY valid JSON, no markdown and no explanation.\n\n"
            "Use English for canonical commands unless the user explicitly asks for another language.\n\n"
            "Canonical command options:\n"
            "- open <app-or-url>\n"
            "- close <app>\n"
            "- search <query>\n"
            "- model <question-or-chat>\n"
            "- agent <multi-step-task>\n\n"
            "Rules:\n"
            "- If the user wants a known website, use a full https URL.\n"
            "- If you do not know the website, do not invent a URL. Use open <target> instead.\n"
            "- If the user gives a domain like example.com, convert it to https://example.com.\n"
            "- If the user wants news/weather/current information, use search.\n"
            "- If the user is asking a normal knowledge/chat question, use model.\n"
            "- Do not execute anything. Only rewrite the command.\n\n"
            "Examples:\n"
            "{\"input\":\"open example.com\",\"canonical\":\"open https://example.com\"}\n"
            "{\"input\":\"show me current updates about the topic\",\"canonical\":\"search current updates about the topic\"}\n"
            "{\"input\":\"what does this concept mean\",\"canonical\":\"model what does this concept mean\"}\n\n"
            f"User input: {original}\n"
            "JSON:"
        )

        raw_response = self.model(prompt).strip()
        data = self._parse_json(raw_response)
        if not data:
            return None

        canonical = str(data.get("canonical", "")).strip()
        if not canonical or canonical.lower() == original.lower():
            return None

        canonical = self._strip_model_prefix(canonical)
        return InterpretedCommand(
            original=original,
            canonical=canonical,
            changed=True,
            reason="model interpreted casual language",
        )

    def _parse_json(self, text: str) -> dict[str, object] | None:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, flags=re.DOTALL)
            if not match:
                return None
            try:
                parsed = json.loads(match.group(0))
            except json.JSONDecodeError:
                return None

        if isinstance(parsed, dict):
            return parsed

        return None

    @staticmethod
    def _strip_model_prefix(canonical: str) -> str:
        lowered = canonical.lower()
        if lowered.startswith("model "):
            return canonical[6:].strip()
        if lowered.startswith("agent "):
            return canonical[6:].strip()
        return canonical

    @staticmethod
    def _clean(text: str) -> str:
        return " ".join(text.lower().strip().split())
