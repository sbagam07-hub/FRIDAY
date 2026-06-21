from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Callable, Optional

from friday_environment import load_environment
from friday_interpreter import CommandInterpreter


class Route(str, Enum):
    """The path FRIDAY chooses for a user request."""

    LOCAL = "local"
    WEB = "web"
    MODEL = "model"
    AGENT = "agent"
    MEMORY = "memory"


@dataclass(frozen=True)
class Decision:
    route: Route
    reason: str
    original_text: str = ""
    canonical_text: str = ""


@dataclass(frozen=True)
class FridayResponse:
    message: str
    decision: Decision


ModelFunction = Callable[[str], str]
WebFunction = Callable[[str], str]
LocalFunction = Callable[[str], Optional[str]]
MemoryFunction = Callable[[str], str]


class FridayAgent:
    """
    The middle layer between FRIDAY's input and the model.

    FRIDAY should send user input here first. This agent decides whether the
    request should be handled locally, searched on the web, sent to the model,
    or treated as a multi-step agent task.
    """

    def __init__(
        self,
        model: Optional[ModelFunction] = None,
        web: Optional[WebFunction] = None,
        local: Optional[LocalFunction] = None,
        memory: Optional[MemoryFunction] = None,
        interpreter: Optional[CommandInterpreter] = None,
    ) -> None:
        load_environment()
        self.model = model
        self.web = web
        self.local = local
        self.memory = memory
        interpreter_model = model if os.getenv("FRIDAY_INTERPRETER_MODE", "rules").lower() == "ai" else None
        self.interpreter = interpreter or CommandInterpreter(model=interpreter_model)

    def handle(self, user_input: str) -> FridayResponse:
        interpreted = self.interpreter.interpret(user_input)
        text = interpreted.canonical

        if not text:
            decision = Decision(Route.LOCAL, "No input was provided.", user_input, text)
            return FridayResponse("I did not hear a command.", decision)

        decision = self.decide(text, original_text=interpreted.original)
        if self._should_keep_interpreter_canonical(interpreted.canonical, decision.canonical_text):
            route = decision.route
            reason = decision.reason
            if self._is_local_command(interpreted.canonical.lower()):
                route = Route.LOCAL
                reason = "Interpreter produced an executable local action."
            decision = Decision(
                route,
                reason,
                decision.original_text,
                interpreted.canonical,
            )
        text = decision.canonical_text or text

        try:
            if decision.route == Route.LOCAL:
                message = self._handle_local(text)
            elif decision.route == Route.WEB:
                message = self._handle_web(text)
            elif decision.route == Route.MEMORY:
                message = self._handle_memory(text)
            elif decision.route == Route.AGENT:
                message = self._handle_agent_task(text)
            else:
                message = self._handle_model(text)
        except Exception as error:
            message = f"I hit an error while handling that request: {error}"

        return FridayResponse(message, decision)

    def decide(self, text: str, original_text: str = "") -> Decision:
        if self._is_local_command(text):
            return Decision(Route.LOCAL, "Local command detected by rule.", original_text, text)

        if os.getenv("FRIDAY_ROUTER_MODE", "rules").lower() == "ai":
            model_decision = self._decide_with_model(text, original_text=original_text)
            if model_decision is not None:
                return model_decision

        return self._decide_with_rules(text, original_text=original_text)

    def _decide_with_model(self, text: str, original_text: str = "") -> Optional[Decision]:
        if self.model is None:
            return None

        prompt = (
            "You are FRIDAY's routing agent. Choose the best tool route for the user's request.\n"
            "Return ONLY valid JSON. No markdown, no commentary.\n\n"
            f"Today's date is {date.today().isoformat()}.\n\n"
            "Routes:\n"
            "- local: only safe PC actions FRIDAY can directly execute now, such as opening or closing installed apps or websites.\n"
            "- web: only current, recent, live, or source-backed facts that likely require up-to-date information.\n"
            "- memory: remembering user facts or answering from saved user memory.\n"
            "- model: stable knowledge, explanation, coding help, writing, or normal conversation that does not need a live web lookup.\n"
            "- agent: multi-step work where FRIDAY must plan and combine tools before answering.\n\n"
            "Decision rules:\n"
            "- Prefer model for definitions, explanations, coding, planning, summaries, and ordinary conversation.\n"
            "- Use web only when the user explicitly asks for current, latest, live, recent, or source-backed information.\n"
            "- If the user asks for prices, weather, news, sports scores, stock information, market rates, recent events, or verification, use web.\n"
            "- Do not use local for debugging, coding, research, writing, or planning unless the user asks to open/close an app or website.\n"
            "- Use agent only when more than one tool/action step is needed.\n"
            "- Preserve the user's intent in canonical_text. For web, canonical_text should be the search/query request.\n\n"
            "JSON schema:\n"
            "{\"route\":\"web|model|local|memory|agent\",\"canonical_text\":\"...\",\"reason\":\"...\"}\n\n"
            f"Original user text: {original_text or text}\n"
            f"Interpreted text: {text}\n"
            "JSON:"
        )

        raw = self.model(prompt)
        parsed = self._parse_json_object(raw)
        if not parsed:
            return None

        route_name = str(parsed.get("route", "")).strip().lower()
        try:
            route = Route(route_name)
        except ValueError:
            return None

        canonical_text = str(parsed.get("canonical_text", text)).strip() or text
        reason = str(parsed.get("reason", "AI router selected this route.")).strip()
        if not reason:
            reason = "AI router selected this route."

        if route == Route.LOCAL and not self._is_local_command(canonical_text.lower()):
            return Decision(
                Route.AGENT,
                "AI selected local, but the command is not an executable local action.",
                original_text,
                canonical_text,
            )

        return Decision(route, reason, original_text, canonical_text)

    @staticmethod
    def _parse_json_object(text: str) -> Optional[dict[str, object]]:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return None
            try:
                parsed = json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                return None

        if isinstance(parsed, dict):
            return parsed
        return None

    @staticmethod
    def _should_keep_interpreter_canonical(interpreted_text: str, model_text: str) -> bool:
        interpreted = interpreted_text.lower()
        model = model_text.lower()
        return (
            interpreted.startswith(("open http://", "open https://"))
            and not model.startswith(("open http://", "open https://"))
        )

    def _decide_with_rules(self, text: str, original_text: str = "") -> Decision:
        command = text.lower()

        if self._is_memory_command(command):
            return Decision(Route.MEMORY, "This looks like something I should remember.", original_text, text)

        if self._is_memory_lookup(command):
            return Decision(Route.MEMORY, "This looks like a memory lookup.", original_text, text)

        if self._is_local_command(command):
            return Decision(
                Route.LOCAL,
                "This looks like a device, app, or website command.",
                original_text,
                text,
            )

        if self._is_web_command(command):
            return Decision(Route.WEB, "This is an explicit web search request.", original_text, text)

        if self._needs_current_information(command):
            return Decision(Route.WEB, "This looks like a time-sensitive or current-information request.", original_text, text)

        if self._needs_multi_step_work(command):
            return Decision(Route.AGENT, "This needs planning or multiple steps.", original_text, text)

        if self._looks_like_factual_question(command):
            return Decision(Route.WEB, "This looks like a factual question, so I will search before answering.", original_text, text)

        return Decision(Route.MODEL, "This is a normal model request.", original_text, text)

    def _handle_local(self, text: str) -> str:
        if self.local is None:
            return "I know this should be handled locally, but no local handler is connected yet."

        result = self.local(text)
        if result:
            return result

        if self.model is not None:
            return self._handle_agent_task(text)

        return "I tried the local handler, but it did not return anything."

    def _handle_web(self, text: str) -> str:
        if self.web is None:
            return "I know this needs the web, but no web handler is connected yet."

        return self.web(text)

    def _handle_memory(self, text: str) -> str:
        if self.memory is None:
            return "I understand you want me to remember that, but memory is not connected yet."

        return self.memory(text)

    def _handle_model(self, text: str) -> str:
        if self.model is None:
            return "I know this should go to the model, but no model handler is connected yet."

        return self.model(text)

    def _handle_agent_task(self, text: str) -> str:
        if self.model is None:
            return "I know this needs agent work, but no model handler is connected yet."

        prompt = (
            "You are FRIDAY's agent. Decide the next best action for this request. "
            "Use local tools for local actions, web tools for current information, "
            "and the model only when reasoning is needed.\n\n"
            f"User request: {text}"
        )
        return self.model(prompt)

    @staticmethod
    def _is_local_command(command: str) -> bool:
        local_phrases = (
            "open ",
            "launch ",
            "start ",
            "close ",
            "stop ",
            "play ",
            "pause ",
            "resume ",
            "mute",
            "unmute",
            "volume",
            "set volume",
            "shutdown",
            "restart",
        )
        return command.startswith(local_phrases)

    @staticmethod
    def _needs_current_information(command: str) -> bool:
        web_phrases = (
            "latest",
            "current",
            "today",
            "right now",
            "news",
            "weather",
            "price",
            "prices",
            "stock",
            "stocks",
            "rate",
            "rates",
            "score",
            "scores",
            "market",
            "released",
            "published",
            "updated",
            "live",
        )
        return any(phrase in command for phrase in web_phrases)

    @staticmethod
    def _is_web_command(command: str) -> bool:
        web_command_phrases = (
            "search ",
            "find ",
            "look up ",
            "google ",
            "bing ",
            "show me results for ",
        )
        return command.startswith(web_command_phrases)

    @staticmethod
    def _is_memory_command(command: str) -> bool:
        memory_phrases = (
            "remember ",
            "remind yourself ",
            "save that ",
            "keep in mind ",
            "make a note ",
            "note that ",
        )
        return command.startswith(memory_phrases)

    @staticmethod
    def _is_memory_lookup(command: str) -> bool:
        memory_lookup_phrases = (
            "what do you remember",
            "what have you remembered",
            "what do you know about me",
            "what do you know about my",
            "what is my",
            "what's my",
            "who am i",
            "who are you talking to",
            "do you remember",
            "tell me what you remember",
        )
        return command.startswith(memory_lookup_phrases)

    @staticmethod
    def _needs_multi_step_work(command: str) -> bool:
        agent_phrases = (
            "plan",
            "research",
            "compare",
            "organize",
            "schedule",
            "book",
            "buy",
            "automate",
            "debug",
            "fix",
            "build",
            "create",
        )
        return any(phrase in command for phrase in agent_phrases)

    @staticmethod
    def _looks_like_factual_question(command: str) -> bool:
        question_starts = (
            "what ",
            "what's ",
            "who ",
            "who's ",
            "when ",
            "where ",
            "which ",
            "why ",
            "how ",
            "tell me about ",
            "give me information on ",
            "give me info on ",
        )
        return command.endswith("?") or command.startswith(question_starts)
