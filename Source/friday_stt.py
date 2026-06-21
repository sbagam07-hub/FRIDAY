from __future__ import annotations

import os
import queue
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# faster-whisper and some scientific Python builds can load separate OpenMP
# runtimes in the same process on Windows. Set this before importing them.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import numpy as np
import speech_recognition as sr
import sounddevice as sd
from faster_whisper import WhisperModel

from friday_environment import env_int, load_environment


@dataclass(frozen=True)
class STTConfig:
    model: str = "Systran/faster-whisper-base"
    device: str = "cpu"
    compute_type: str = "int8"
    sample_rate: int = 16000
    input_device: Optional[int] = None
    local_files_only: bool = True
    listen_timeout: int = 10
    phrase_time_limit: int = 12


class PushToTalkSTT:
    """Records microphone audio and transcribes it with local faster-whisper."""

    def __init__(self, config: Optional[STTConfig] = None) -> None:
        load_environment()
        self.config = config or self.from_environment()
        self._model: Optional[WhisperModel] = None

    @classmethod
    def from_environment(cls) -> STTConfig:
        input_device = os.getenv("FRIDAY_STT_INPUT_DEVICE")
        return STTConfig(
            model=os.getenv("FRIDAY_STT_MODEL", "Systran/faster-whisper-base"),
            device=os.getenv("FRIDAY_STT_DEVICE", "cpu"),
            compute_type=os.getenv("FRIDAY_STT_COMPUTE_TYPE", "int8"),
            sample_rate=env_int("FRIDAY_STT_SAMPLE_RATE", 16000),
            input_device=int(input_device) if input_device else None,
            local_files_only=os.getenv("FRIDAY_STT_LOCAL_ONLY", "true").lower()
            not in {"0", "false", "no"},
            listen_timeout=env_int("FRIDAY_STT_LISTEN_TIMEOUT", 10),
            phrase_time_limit=env_int("FRIDAY_STT_PHRASE_LIMIT", 12),
        )

    def status(self) -> str:
        try:
            self._load_model()
        except Exception as error:
            return f"Speech input is not ready: {error}"

        device_text = (
            f"input device {self.config.input_device}"
            if self.config.input_device is not None
            else "default input device"
        )
        return f"Speech input is ready: {self.config.model} on {self.config.device}, {device_text}."

    def record_until_enter(self) -> Path:
        input("Press Enter to start recording...")
        print("Listening. Press Enter to stop.")

        audio_queue: queue.Queue[np.ndarray] = queue.Queue()

        def callback(indata, frames, time, status) -> None:
            if status:
                print(f"Audio warning: {status}")
            audio_queue.put(indata.copy())

        with sd.InputStream(
            samplerate=self.config.sample_rate,
            channels=1,
            dtype="float32",
            device=self.config.input_device,
            callback=callback,
        ):
            input()

        chunks: list[np.ndarray] = []
        while not audio_queue.empty():
            chunks.append(audio_queue.get())

        if not chunks:
            raise RuntimeError("No microphone audio was recorded.")

        audio = np.concatenate(chunks, axis=0).reshape(-1)
        return self._write_wav(audio)

    def listen_once(self) -> str:
        wav_path = self.record_until_enter()
        try:
            return self.transcribe(wav_path)
        finally:
            try:
                wav_path.unlink()
            except OSError:
                pass

    def listen_for_phrase(self) -> str:
        recognizer = sr.Recognizer()
        recognizer.dynamic_energy_threshold = True

        with sr.Microphone(
            device_index=self.config.input_device,
            sample_rate=self.config.sample_rate,
        ) as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.4)
            audio = recognizer.listen(
                source,
                timeout=self.config.listen_timeout,
                phrase_time_limit=self.config.phrase_time_limit,
            )

        wav_path = self._write_audio_data(audio)
        try:
            return self.transcribe(wav_path)
        finally:
            try:
                wav_path.unlink()
            except OSError:
                pass

    def transcribe(self, wav_path: Path) -> str:
        model = self._load_model()
        segments, _ = model.transcribe(
            str(wav_path),
            beam_size=5,
            language="en",
            vad_filter=True,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return text

    def _load_model(self) -> WhisperModel:
        if self._model is None:
            self._model = WhisperModel(
                self.config.model,
                device=self.config.device,
                compute_type=self.config.compute_type,
                local_files_only=self.config.local_files_only,
            )
        return self._model

    @staticmethod
    def _write_audio_data(audio: sr.AudioData) -> Path:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as output:
            wav_path = Path(output.name)

        with wave.open(str(wav_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(audio.sample_width)
            wav.setframerate(audio.sample_rate)
            wav.writeframes(audio.get_raw_data())

        return wav_path

    def _write_wav(self, audio: np.ndarray) -> Path:
        audio = np.clip(audio, -1.0, 1.0)
        pcm = (audio * 32767).astype(np.int16)

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as output:
            wav_path = Path(output.name)

        with wave.open(str(wav_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.config.sample_rate)
            wav.writeframes(pcm.tobytes())

        return wav_path


def list_input_devices() -> str:
    devices = sd.query_devices()
    lines = []
    for index, device in enumerate(devices):
        if int(device.get("max_input_channels", 0)) > 0:
            lines.append(f"{index}: {device['name']} ({device['max_input_channels']} channels)")
    return "\n".join(lines)
