"""Fuente del agente de sentimiento: índice Fear & Greed de alternative.me (sin clave). Caché de 6 h y falla suave:
si la fuente no responde, el agente se abstiene sin consultar al LLM. El texto externo pasa por el filtro del WP-12."""
from __future__ import annotations

import time

from ..sanitize import sanitize_external_text

DEFAULT_URL = "https://api.alternative.me/fng/?limit=1"


class FearGreed:
    def __init__(self, url: str = DEFAULT_URL, cache_hours: float = 6.0, timeout_s: float = 5.0, get=None,
                 clock=time.time, on_filtered=None, on_error=None):
        self.url, self.ttl, self.timeout = url, cache_hours * 3600, timeout_s
        self._get = get
        self._clock, self.on_filtered, self.on_error = clock, on_filtered, on_error
        self._cache: tuple[float, dict] | None = None

    def _fetch(self) -> dict:
        if self._get is None:
            import requests
            r = requests.get(self.url, timeout=self.timeout)
            r.raise_for_status()
            return r.json()
        return self._get(self.url, self.timeout)

    def current(self) -> dict | None:
        now = self._clock()
        if self._cache and now - self._cache[0] < self.ttl:
            return self._cache[1]
        try:
            raw = self._fetch()["data"][0]
            value = int(raw["value"])
            if not 0 <= value <= 100:
                raise ValueError(f"valor fuera de rango: {value}")
            data = {"fuente": "alternative.me Fear & Greed", "valor": value,
                    "clasificacion": sanitize_external_text(raw.get("value_classification", ""), 40, self.on_filtered),
                    "marca_tiempo": int(raw.get("timestamp", 0))}
        except Exception as exc:                      # falla suave: el agente se abstiene
            if self.on_error:
                self.on_error(f"{type(exc).__name__}: {str(exc)[:120]}")
            return None
        self._cache = (now, data)
        return data
