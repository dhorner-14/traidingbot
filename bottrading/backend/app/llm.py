"""LLM local (Ollama). Solo PROPONE; las reglas de riesgo y el simulador deciden lo que se ejecuta."""
from __future__ import annotations

import json
import time
from typing import Literal

import requests
from pydantic import BaseModel, Field, ValidationError

from .errors import InvalidLLMResponse, OllamaUnavailable
from .prompts import Prompt, load_prompts

ACCIONES = ("comprar", "mantener", "vender")
SEED = 42                     # temperatura 0 y semilla fija: respuestas reproducibles

JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "accion": {"type": "string", "enum": list(ACCIONES)},
        "simbolo": {"type": "string"},
        "fecha_vela": {"type": "string"},
        "justificacion": {"type": "string"},
    },
    "required": ["accion", "simbolo", "fecha_vela", "justificacion"],
}


class Proposal(BaseModel):
    accion: Literal["comprar", "mantener", "vender"]
    simbolo: str
    fecha_vela: str
    justificacion: str = Field(min_length=1, max_length=300)


class OllamaClient:
    def __init__(self, base_url="http://127.0.0.1:11434", model="llama3.1:8b", timeout=60.0,
                 retries=2, base_delay=1.0, sleep=time.sleep, session=None, prompts: dict[str, Prompt] | None = None):
        self.base_url, self.model, self.timeout = base_url.rstrip("/"), model, timeout
        self.prompts = prompts if prompts is not None else load_prompts()   # verifica MANIFEST.json al arrancar
        self.retries, self.base_delay, self._sleep = retries, base_delay, sleep
        self.http = session or requests.Session()

    def _chat(self, messages: list[dict], use_schema=True, fmt=None, timeout=None) -> str:
        body = {"model": self.model, "messages": messages, "stream": False,
                "format": fmt or (JSON_SCHEMA if use_schema else "json"),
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
        return self._chat(messages, use_schema=False)

    def propose(self, snapshot: dict, symbol: str, candle_date: str, allowed_symbols: list[str]) -> Proposal:
        prompt = self.prompts["propuesta"]
        messages = [{"role": "system", "content": prompt.text},
                    {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)}]
        content = self._chat(messages)
        return parse_proposal(content, symbol, candle_date, allowed_symbols)


def parse_proposal(content: str, symbol: str, candle_date: str, allowed_symbols: list[str]) -> Proposal:
    try:
        data = json.loads(content)
    except (TypeError, ValueError) as exc:
        raise InvalidLLMResponse(f"El LLM no devolvió JSON válido: {str(content)[:120]!r}.") from exc
    if not isinstance(data, dict):
        raise InvalidLLMResponse("El LLM devolvió JSON que no es un objeto.")
    try:
        p = Proposal(**data)
    except (ValidationError, TypeError) as exc:
        raise InvalidLLMResponse(f"JSON del LLM con campos/tipos inválidos: {str(exc)[:200]}") from exc
    if p.simbolo not in allowed_symbols:
        raise InvalidLLMResponse(f"Símbolo no permitido propuesto por el LLM: {p.simbolo!r}.")
    if p.simbolo != symbol:
        raise InvalidLLMResponse(f"El LLM propuso {p.simbolo} pero se consultó {symbol}.")
    if p.fecha_vela != candle_date:
        raise InvalidLLMResponse(f"fecha_vela {p.fecha_vela!r} no coincide con la vela consultada {candle_date!r}.")
    return p
