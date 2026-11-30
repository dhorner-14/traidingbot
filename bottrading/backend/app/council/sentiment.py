"""Fuente del agente de sentimiento: índice Fear & Greed de alternative.me (sin clave). Caché de 6 h y falla suave:
si la fuente no responde, el agente se abstiene sin consultar al LLM. El texto externo pasa por el filtro del WP-12.

Sin datos futuros: se descarga el HISTÓRICO diario y se usa el último valor publicado hasta el cierre de la vela que
se decide (`as_of_ms`). Así, en la repetición o en el backtest, una vela de septiembre usa el índice de septiembre,
no el de hoy. Si el último valor tiene más de 2 días respecto de esa vela, el agente se abstiene.
"""
from __future__ import annotations

import time

from ..sanitize import sanitize_external_text

DEFAULT_URL = "https://api.alternative.me/fng/?limit=0"     # histórico completo (un valor por día, UTC)
DAY_MS = 86_400_000
MAX_AGE_MS = 2 * DAY_MS


class FearGreed:
    def __init__(self, url: str = DEFAULT_URL, cache_hours: float = 6.0, timeout_s: float = 5.0, get=None,
                 clock=time.time, on_filtered=None, on_error=None):
        self.url, self.ttl, self.timeout = url, cache_hours * 3600, timeout_s
        self._get = get
        self._clock, self.on_filtered, self.on_error = clock, on_filtered, on_error
        self._cache: tuple[float, list] | None = None

    def _fetch(self) -> dict:
        if self._get is None:
            import requests
            r = requests.get(self.url, timeout=self.timeout)
            r.raise_for_status()
            return r.json()
        return self._get(self.url, self.timeout)

    def _history(self) -> list | None:
        now = self._clock()
        if self._cache and now - self._cache[0] < self.ttl:
            return self._cache[1]
        try:
            rows = []
            for raw in self._fetch()["data"]:
                value = int(raw["value"])
                if not 0 <= value <= 100:
                    raise ValueError(f"valor fuera de rango: {value}")
                rows.append((int(raw["timestamp"]) * 1000, value, raw.get("value_classification", "")))
            rows.sort()
        except Exception as exc:                      # falla suave: el agente se abstiene
            if self.on_error:
                self.on_error(f"{type(exc).__name__}: {str(exc)[:120]}")
            return None
        self._cache = (now, rows)
        return rows

    def current(self, as_of_ms: int | None = None) -> dict | None:
        """Último valor publicado hasta `as_of_ms` (por defecto, ahora). None si no hay dato alineado."""
        as_of = int(self._clock() * 1000) if as_of_ms is None else int(as_of_ms)
        hist = self._history()
        if not hist:
            return None
        past = [h for h in hist if h[0] <= as_of]
        if not past or as_of - past[-1][0] > MAX_AGE_MS:
            return None
        ts, value, cls = past[-1]
        return {"fuente": "alternative.me Fear & Greed", "valor": value,
                "clasificacion": sanitize_external_text(cls, 40, self.on_filtered), "marca_tiempo": ts // 1000}
