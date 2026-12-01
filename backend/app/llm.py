"""LLM local (Ollama). Solo CONFIRMA o VETA entradas candidatas a través del consejo (WP-13/14).

No propone acciones, no recibe herramientas y no puede fijar tamaños, límites, SL o TP: su único esquema
de salida es el voto confirmar | vetar | abstener (council/schema.py)."""
from __future__ import annotations

import json
import time

import requests

from .errors import InvalidLLMResponse, LLMDeadlineExceeded, OllamaUnavailable
from .prompts import Prompt, load_prompts

SEED = 42                     # temperatura 0 y semilla fija: respuestas reproducibles


class OllamaClient:
    def __init__(self, base_url="http://127.0.0.1:11434", model="llama3.1:8b", timeout=60.0,
                 retries=2, base_delay=1.0, sleep=time.sleep, session=None, prompts: dict[str, Prompt] | None = None,
                 clock=time.perf_counter):
        self.base_url, self.model, self.timeout = base_url.rstrip("/"), model, timeout
        self.prompts = prompts if prompts is not None else load_prompts()   # verifica MANIFEST.json al arrancar
        self.retries, self.base_delay, self._sleep, self._clock = retries, base_delay, sleep, clock
        self.http = session or requests.Session()

    def _chat(self, messages: list[dict], fmt=None, timeout=None, deadline_at: float | None = None) -> str:
        """Una consulta con reintentos. `timeout` = máximo por intento; `deadline_at` (reloj `self._clock`) = plazo
        TOTAL que incluye intentos, reintentos y esperas: nunca se espera ni se reintenta más allá de él."""
        body = {"model": self.model, "messages": messages, "stream": False,
                "format": fmt or "json",
                "options": {"temperature": 0, "seed": SEED}}
        last = ""
        for attempt in range(self.retries):
            per_try = timeout or self.timeout
            if deadline_at is not None:
                remaining = deadline_at - self._clock()
                if remaining <= 0:
                    raise LLMDeadlineExceeded(f"Plazo total agotado antes del intento {attempt + 1} ({last or 'sin respuesta'}).")
                per_try = min(per_try, remaining)
            try:
                r = self.http.post(f"{self.base_url}/api/chat", json=body, timeout=per_try)
                r.raise_for_status()
                return r.json()["message"]["content"]
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                last = type(exc).__name__
            except requests.exceptions.HTTPError as exc:
                last = f"HTTP {exc.response.status_code if exc.response is not None else '?'}"
            except (KeyError, ValueError) as exc:
                raise InvalidLLMResponse(f"Ollama devolvió una estructura inesperada ({type(exc).__name__}).") from exc
            if attempt < self.retries - 1:
                wait = self.base_delay * 2 ** attempt
                if deadline_at is not None and self._clock() + wait >= deadline_at:
                    raise LLMDeadlineExceeded(f"Plazo total agotado: no queda tiempo para reintentar ({last}).")
                self._sleep(wait)
        raise OllamaUnavailable(f"Ollama no respondió en {self.base_url} ({last}). Verifica que esté corriendo "
                                f"(`ollama serve`) y que el modelo '{self.model}' esté descargado (`ollama pull {self.model}`). "
                                "Según `failure_mode` en config/council.yaml: con `fallback` el bot sigue con la política "
                                "de respaldo (las salidas siempre proceden); con `pause` se pausan las decisiones nuevas.")

    def health(self, timeout: float = 3.0) -> dict:
        """Estado de Ollama para /api/llm/health: responde, latencia y si el modelo está descargado."""
        t0 = self._clock()
        try:
            r = self.http.get(f"{self.base_url}/api/tags", timeout=timeout)
            r.raise_for_status()
            names = [m.get("name", "") for m in r.json().get("models", [])]
            ok, err = True, None
        except Exception as exc:                       # salud: cualquier falla es «no disponible»
            names, ok, err = [], False, type(exc).__name__
        return {"disponible": ok, "url": self.base_url, "modelo": self.model,
                "modelo_descargado": any(n == self.model or n.split(":")[0] == self.model.split(":")[0] and
                                         self.model in n for n in names) if ok else False,
                "latencia_ms": round((self._clock() - t0) * 1000, 1), "error": err}

    def vote(self, agent: str, payload: dict, timeout: float | None = None, deadline_at: float | None = None):
        """Consejo (WP-13): un agente de rol único responde confirmar | vetar | abstener con confianza y razón."""
        from .council.schema import VOTE_JSON_SCHEMA, parse_vote
        messages = [{"role": "system", "content": self.prompts[agent].text},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=float)}]
        return parse_vote(self._chat(messages, fmt=VOTE_JSON_SCHEMA, timeout=timeout, deadline_at=deadline_at), agent)

    def prompt_refs(self, names: list[str]) -> list[dict]:
        """Nombre, versión y sha256 de los prompts usados (se guardan en la decisión)."""
        return [self.prompts[n].ref() for n in names]

    def chat_raw(self, messages: list[dict]) -> str:
        """Usado por el proxy autenticado /api/llm/chat."""
        return self._chat(messages)


def is_local_or_private(url: str) -> bool:
    """True si OLLAMA_URL apunta a loopback o a una red privada (el LLM debe ser local o privado, WP-15)."""
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if host in ("localhost", "ollama", "host.docker.internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith(".local") or host.endswith(".internal") or host.endswith(".lan")
    return ip.is_loopback or ip.is_private or ip.is_link_local
