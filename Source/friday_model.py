from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from friday_environment import env_int, load_environment


DEFAULT_OLLAMA_URL = "http://localhost:11434/api/generate"
DEFAULT_QWEN_MODEL = "qwen2.5:7b"


@dataclass(frozen=True)
class OllamaModelClient:
    """
    Minimal Ollama client for FRIDAY.

    Ollama runs locally, so FRIDAY can answer model-routed requests without an
    OpenAI API key. Set FRIDAY_MODEL to choose a different local model.
    """

    model: str = DEFAULT_QWEN_MODEL
    url: str = DEFAULT_OLLAMA_URL
    timeout_seconds: int = 45

    @classmethod
    def from_environment(cls) -> "OllamaModelClient":
        load_environment()
        model = os.getenv("FRIDAY_MODEL", DEFAULT_QWEN_MODEL)
        url = os.getenv("OLLAMA_GENERATE_URL", DEFAULT_OLLAMA_URL)
        timeout_seconds = env_int("FRIDAY_MODEL_TIMEOUT_SECONDS", 45)
        return cls(model=model, url=url, timeout_seconds=timeout_seconds)

    def ask(self, prompt: str) -> str:
        payload = {
            "model": self.model,
            "prompt": self._build_prompt(prompt),
            "stream": False,
        }

        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            if error.code == 404 and "model" in body.lower():
                return (
                    f"Ollama is running, but the model '{self.model}' is not installed yet.\n\n"
                    f"Install it with: ollama pull {self.model}\n"
                    "Or set FRIDAY_MODEL to a model you already have."
                )
            return f"Ollama request failed with HTTP {error.code}: {body}"
        except urllib.error.URLError:
            return (
                "I could not reach Ollama. Start Ollama, then run:\n\n"
                f"ollama pull {self.model}\n"
                "ollama serve"
            )
        except TimeoutError:
            return "Ollama request timed out."

        response_text = data.get("response")
        if isinstance(response_text, str) and response_text.strip():
            return response_text.strip()

        return "Ollama responded, but I could not find text in the response."

    def _build_prompt(self, prompt: str) -> str:
        return (
            "You are FRIDAY, a concise, helpful desktop assistant. "
            "Answer directly and keep responses practical. "
            "Default to two to four short sentences unless the user asks for detail. "
            "Do not ramble, add analogies, or introduce unrelated examples. "
            "Always respond in English unless the user explicitly asks for another language. "
            "Do not switch languages because of source text or model defaults.\n\n"
            f"User request:\n{prompt}"
        )


ModelClient = OllamaModelClient


def build_model_client() -> Optional[ModelClient]:
    return OllamaModelClient.from_environment()
