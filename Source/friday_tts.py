from __future__ import annotations

import shutil
import subprocess
import tempfile
import wave
import winsound
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from friday_environment import env_path


@dataclass(frozen=True)
class PiperConfig:
    executable: Path
    model: Path
    config: Optional[Path] = None


class PiperTTS:
    """Local text-to-speech wrapper for Piper."""

    def __init__(
        self,
        config: Optional[PiperConfig] = None,
        voice_dir: Path | str | None = None,
    ) -> None:
        self.voice_dir = Path(voice_dir) if voice_dir else env_path("FRIDAY_VOICE_DIR", "C:/FRIDAY OPT/Voice")
        self.config = config or self.autodetect(self.voice_dir)

    def speak(self, text: str) -> str:
        if self.config is None:
            return self.status()

        config_issue = self._config_issue(self.config)
        if config_issue:
            return config_issue

        cleaned_text = self._clean_for_speech(text)
        if not cleaned_text:
            return "There was nothing to speak."

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as output:
            output_path = Path(output.name)

        command = [
            str(self.config.executable),
            "--model",
            str(self.config.model),
            "--output_file",
            str(output_path),
        ]

        if self.config.config is not None:
            command.extend(["--config", str(self.config.config)])

        result = subprocess.run(
            command,
            input=cleaned_text.encode("utf-8", errors="replace"),
            capture_output=True,
            timeout=60,
        )

        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace") if result.stderr else ""
            stdout = result.stdout.decode("utf-8", errors="replace") if result.stdout else ""
            return f"Piper failed: {(stderr or stdout).strip()}"

        try:
            self._play_wav(output_path)
        finally:
            try:
                output_path.unlink()
            except OSError:
                pass

        return "Spoken."

    def status(self) -> str:
        if self.config is not None:
            config_issue = self._config_issue(self.config)
            if config_issue:
                return config_issue

            config_status = (
                f", config {self.config.config}"
                if self.config.config is not None
                else ", no separate voice config found"
            )
            return (
                "Piper TTS is ready: "
                f"{self.config.executable}, voice {self.config.model}{config_status}."
            )

        piper_exe = self._find_piper_executable(self.voice_dir)
        model = self._find_amy_model(self.voice_dir)

        missing = []
        if piper_exe is None:
            missing.append("piper.exe")
        if model is None:
            missing.append("an Amy .onnx voice model")

        missing_text = " and ".join(missing) if missing else "required files"
        return (
            f"Piper TTS is not connected yet. Missing {missing_text}. "
            f"Put piper.exe, amy.onnx, and amy.onnx.json in {self.voice_dir}, "
            "or add piper to PATH."
        )

    @staticmethod
    def _config_issue(config: PiperConfig) -> str:
        if not config.executable.exists():
            return f"Piper TTS is not connected yet. Missing piper executable: {config.executable}"
        if not config.model.exists():
            return f"Piper TTS is not connected yet. Missing voice model: {config.model}"
        if config.config is not None and not config.config.exists():
            return f"Piper TTS is not connected yet. Missing voice config: {config.config}"
        return ""

    @classmethod
    def autodetect(cls, voice_dir: Path | str = "C:/FRIDAY OPT/Voice") -> Optional[PiperConfig]:
        voice_dir = Path(voice_dir)
        piper_exe = cls._find_piper_executable(voice_dir)
        model = cls._find_amy_model(voice_dir)

        if piper_exe is None or model is None:
            return None

        config = cls._matching_config(model)
        return PiperConfig(executable=piper_exe, model=model, config=config)

    @staticmethod
    def _find_piper_executable(voice_dir: Path) -> Optional[Path]:
        candidates = (
            voice_dir / "piper.exe",
            voice_dir / "piper" / "piper.exe",
            voice_dir / "piper_windows" / "piper.exe",
        )

        for candidate in candidates:
            if candidate.exists():
                return candidate

        from_path = shutil.which("piper")
        if from_path:
            return Path(from_path)

        return None

    @staticmethod
    def _find_amy_model(voice_dir: Path) -> Optional[Path]:
        if not voice_dir.exists():
            return None

        models = sorted(voice_dir.rglob("*amy*.onnx"))
        if models:
            return models[0]

        models = sorted(voice_dir.rglob("*.onnx"))
        if models:
            return models[0]

        return None

    @staticmethod
    def _matching_config(model: Path) -> Optional[Path]:
        candidates = (
            Path(str(model) + ".json"),
            model.with_suffix(model.suffix + ".json"),
            model.with_suffix(".json"),
        )
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return None

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(("Route:", "Reason:", "Understood as:")):
                continue
            if stripped.startswith(("Sources:", "Screenshots:", "- http", "- C:\\")):
                continue
            lines.append(stripped)

        spoken = " ".join(line for line in lines if line)
        spoken = spoken.replace("–", "-").replace("—", "-").replace("•", "-")
        return spoken[:1200]

    @staticmethod
    def _play_wav(path: Path) -> None:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() == 0 or wav.getframerate() == 0:
                raise ValueError("Generated WAV file is invalid.")

        winsound.PlaySound(str(path), winsound.SND_FILENAME)
