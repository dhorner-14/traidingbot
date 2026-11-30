"""LLM local (Ollama). Solo CONFIRMA o VETA entradas candidatas a través del consejo (WP-13/14).

No propone acciones, no recibe herramientas y no puede fijar tamaños, límites, SL o TP: su único esquema
de salida es el voto confirmar | vetar | abstener (council/schema.py)."""
from __future__ import annotations

import json
import time

import requests

from .errors import InvalidLLMResponse, OllamaUnavailable
from .prompts import Prompt, load_prompts

SEED = 42                     # temperatura 0 y semilla fija: respuestas reproducibles


class OllamaClient:
    def __init__(self, base_url="http://127.0.0.1:11434", model="llama3.1:8b", timeout=60.0,
                 retries=2, base_delay=1.0, sleep=time.sleep, session=None, prompts: dict[str, Prompt] | None = None):
        self.base_url, self.model, self.timeout = base_url.rstrip("/"), model, timeout
        self.prompts = prompts if prompts is not None else load_prompts()   # verifica MANIFEST.json al arrancar
        self.retries, self.base_delay, self._sleep = retries, base_delay, sleep
        self.http = session or requests.Session()

    def _chat(self, messages: list[dict], fmt=None, timeout=None) -> str:
        body = {"model": self.model, "messages": messages, "stream": False,
                "format": fmt or "json",
                "options": {"temperature": 0, "seed": SEED}}
        last = ""
        for attempt in range(self.retries):
            try:
                r = self.http.post(f"{self.base_url}/api/chat", json=body, timeout=timeout or self.timeout)
                r.raise_for_status()
                return r.json()["message"]["content"]
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                last = type(exc).__name__
            except requests.exceptions.HTTPError as exc:
                last = f"HTTP {exc.response.status_code if exc.response is not None else '?'}"
            except (KeyError, ValueError) as exc:
                raise InvalidLLMResponse(f"Ollama devolvió una estructura inesperada ({type(exc).__name__}).") from exc
            if attempt < self.retries - 1:
                self._sleep(self.base_delay * 2 ** attempt)
        raise OllamaUnavailable(f"Ollama no respondió en {self.base_url} ({last}). Verifica que esté corriendo "
                                f"(`ollama serve`) y que el modelo '{self.model}' esté descargado (`ollama pull {self.model}`). "
                                "Se pausan las decisiones nuevas.")

    def vote(self, agent: str, payload: dict, timeout: float | None = None):
        """Consejo (WP-13): un agente de rol único responde confirmar | vetar | abstener con confianza y razón."""
        from .council.schema import VOTE_JSON_SCHEMA, parse_vote
        messages = [{"role": "system", "content": self.prompts[agent].text},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=float)}]
        return parse_vote(self._chat(messages, fmt=VOTE_JSON_SCHEMA, timeout=timeout), agent)

    def prompt_refs(self, names: list[str]) -> list[dict]:
        """Nombre, versión y sha256 de los prompts usados (se guardan en la decisión)."""
        return [self.prompts[n].ref() for n in names]

    def chat_raw(self, messages: list[dict]) -> str:
        """Usado por el proxy autenticado /api/llm/chat."""
        return self._chat(messages)
