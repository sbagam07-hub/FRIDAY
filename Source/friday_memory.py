from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class MemoryEntry:
    created_at: str
    text: str
    source: str


class MemoryStore:
    """Simple local JSONL memory store for FRIDAY."""

    def __init__(self, memory_dir: Path) -> None:
        if memory_dir.suffix:
            self.memory_dir = memory_dir.parent
            self.memory_file = memory_dir
        else:
            self.memory_dir = memory_dir
            self.memory_file = memory_dir / "memories.jsonl"
            self.memory_dir.mkdir(parents=True, exist_ok=True)

    def remember(self, text: str, source: str) -> MemoryEntry:
        entry = MemoryEntry(
            created_at=datetime.now().isoformat(timespec="seconds"),
            text=text.strip(),
            source=source.strip(),
        )
        with self.memory_file.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry.__dict__, ensure_ascii=False) + "\n")
        return entry

    def all(self) -> list[MemoryEntry]:
        if not self.memory_file.exists():
            return []

        entries: list[MemoryEntry] = []
        for line in self.memory_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            entries.append(
                MemoryEntry(
                    created_at=str(data.get("created_at", "")),
                    text=str(data.get("text", "")),
                    source=str(data.get("source", "")),
                )
            )
        return entries

    def search(self, query: str, limit: int = 5) -> list[MemoryEntry]:
        query_terms = self._terms(query)
        scored: list[tuple[int, MemoryEntry]] = []

        for entry in self.all():
            memory_terms = self._terms(entry.text)
            score = len(query_terms.intersection(memory_terms))
            if score:
                scored.append((score, entry))

        scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)
        return [entry for _, entry in scored[:limit]]

    @staticmethod
    def _terms(text: str) -> set[str]:
        words = re.findall(r"[a-zA-Z0-9]+", text.lower())
        stop_words = {
            "a",
            "an",
            "and",
            "are",
            "at",
            "do",
            "i",
            "is",
            "me",
            "my",
            "of",
            "the",
            "to",
            "what",
            "you",
        }
        return {word for word in words if word not in stop_words}


class MemoryHandler:
    def __init__(self, store: MemoryStore, model: Optional[object] = None) -> None:
        self.store = store
        self.model = model

    def __call__(self, command: str) -> str:
        lowered = command.lower().strip()

        if self._is_write_command(lowered):
            memory_text = self._extract_memory_text(command)
            if not memory_text:
                return "I can remember that, but I need you to tell me what to save."

            entry = self.store.remember(memory_text, source=command)
            return f"I'll remember that: {entry.text}"

        return self.recall(command)

    def recall(self, query: str) -> str:
        matches = self.store.search(query)
        if not matches:
            all_entries = self.store.all()
            if not all_entries:
                return "I do not have any saved memories yet."
            matches = all_entries[-5:]

        memory_text = "\n".join(
            f"- {entry.text} (saved {entry.created_at})" for entry in matches
        )

        if self.model is None:
            return "Here is what I remember:\n" + memory_text

        prompt = (
            "Use these saved memories to answer the user. "
            "Answer in English and do not invent details that are not in memory.\n\n"
            f"User question: {query}\n\n"
            f"Saved memories:\n{memory_text}"
        )
        return self.model.ask(prompt)

    @staticmethod
    def _is_write_command(lowered: str) -> bool:
        return lowered.startswith(
            (
                "remember ",
                "remind yourself ",
                "save that ",
                "keep in mind ",
                "make a note ",
                "note that ",
            )
        )

    @staticmethod
    def _extract_memory_text(command: str) -> str:
        lowered = command.lower()
        prefixes = (
            "remember that ",
            "remember ",
            "remind yourself that ",
            "remind yourself ",
            "save that ",
            "keep in mind that ",
            "keep in mind ",
            "make a note that ",
            "make a note ",
            "note that ",
        )
        for prefix in prefixes:
            if lowered.startswith(prefix):
                return command[len(prefix):].strip()
        return command.strip()
