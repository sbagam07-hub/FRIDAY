from __future__ import annotations

import os
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path


@dataclass(frozen=True)
class AppMatch:
    name: str
    command: str
    score: float
    source: str


class AppCatalog:
    """Discovers launchable apps without FRIDAY needing a hardcoded app list."""

    def __init__(self) -> None:
        self._apps: dict[str, tuple[str, str]] | None = None

    def find(self, app_name: str) -> AppMatch | None:
        query = self._normalize(app_name)
        if not query:
            return None

        apps = self._load_apps()
        if query in apps:
            command, source = apps[query]
            return AppMatch(name=query, command=command, score=1.0, source=source)

        best: AppMatch | None = None
        for name, (command, source) in apps.items():
            score = self._score(query, name)
            if best is None or score > best.score:
                best = AppMatch(name=name, command=command, score=score, source=source)

        if best and best.score >= 0.55:
            return best

        return None

    def _load_apps(self) -> dict[str, tuple[str, str]]:
        if self._apps is not None:
            return self._apps

        apps: dict[str, tuple[str, str]] = {}
        self._add_start_menu_shortcuts(apps)
        self._add_path_commands(apps)
        self._add_windows_shell_apps(apps)
        self._apps = apps
        return apps

    def _add_start_menu_shortcuts(self, apps: dict[str, tuple[str, str]]) -> None:
        start_menu_dirs = [
            Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.getenv("PROGRAMDATA", "C:/ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]

        for start_menu_dir in start_menu_dirs:
            if not start_menu_dir.exists():
                continue

            for shortcut in start_menu_dir.rglob("*.lnk"):
                name = self._normalize(shortcut.stem)
                if name:
                    apps.setdefault(name, (str(shortcut), "start menu"))

    def _add_path_commands(self, apps: dict[str, tuple[str, str]]) -> None:
        path_value = os.getenv("PATH", "")
        for raw_dir in path_value.split(os.pathsep):
            path_dir = Path(raw_dir.strip('"'))
            try:
                if not path_dir.exists() or not path_dir.is_dir():
                    continue
                executables = list(path_dir.glob("*"))
            except OSError:
                continue

            for executable in executables:
                if executable.suffix.lower() not in {".exe", ".bat", ".cmd"}:
                    continue
                name = self._normalize(executable.stem)
                if name:
                    apps.setdefault(name, (str(executable), "path"))

    def _add_windows_shell_apps(self, apps: dict[str, tuple[str, str]]) -> None:
        shell_apps_root = (
            Path(os.getenv("LOCALAPPDATA", ""))
            / "Microsoft"
            / "WindowsApps"
        )
        if not shell_apps_root.exists():
            return

        for alias in shell_apps_root.glob("*.exe"):
            name = self._normalize(alias.stem)
            if name:
                apps.setdefault(name, (str(alias), "windows app alias"))

    def _score(self, query: str, candidate: str) -> float:
        if query in candidate or candidate in query:
            shorter = min(len(query), len(candidate))
            longer = max(len(query), len(candidate))
            return 0.75 + (0.25 * shorter / longer)

        query_words = set(query.split())
        candidate_words = set(candidate.split())
        overlap = len(query_words.intersection(candidate_words)) / max(len(query_words), 1)
        ratio = SequenceMatcher(None, query, candidate).ratio()
        return max(ratio, overlap)

    @staticmethod
    def _normalize(value: str) -> str:
        cleaned = value.lower().replace(".exe", "")
        cleaned = cleaned.replace("-", " ").replace("_", " ")
        cleaned = " ".join(cleaned.split())
        suffixes = (" shortcut", " app")
        for suffix in suffixes:
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].strip()
        return cleaned
