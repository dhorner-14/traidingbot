"""Modo demo sin claves (WP-23, `DEMO_MODE=1`): no necesita MEXC, Ollama ni claves reales.

- `DemoMexc`: velas diarias de muestra versionadas en `data/demo/<PAR>_1d.csv` (datos reales de MEXC de TR/VA,
  anteriores a TE). Las fechas se **desplazan** para que la última vela haya cerrado ayer (UTC); así el ciclo «en vivo»
  y la repetición funcionan hoy. El ticker es el último cierre con una oscilación pequeña y determinista. El libro es
  sintético.
- `DemoLLM`: consejo simulado con reglas sobre los mismos datos que recibiría el LLM. Respeta el esquema
  confirmar | vetar | abstener y los prompts versionados.
- El modelo es el clasificador congelado incluido en `models/clasificador/`.
La API sigue exigiendo la clave: si `API_KEY` no está definida, se genera una aleatoria y se imprime una sola vez.
"""
from __future__ import annotations

import csv
import math
import time
from pathlib import Path

from .council import Vote
from .mexc import DAY_MS, Candle
from .prompts import load_prompts


class DemoMexc:
    def __init__(self, symbols: list[str], directory: Path, clock=time.time):
        self._clock = clock
        self.raw = {s: self._read(Path(directory) / f"{s}_1d.csv") for s in symbols}

    @staticmethod
    def _read(path: Path) -> list[Candle]:
        if not path.exists():
            raise FileNotFoundError(f"Falta {path}: el modo demo necesita las velas de muestra de data/demo/.")
        with path.open(encoding="utf-8") as fh:
            return [Candle(int(r["open_time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                           float(r["volume"]), int(r["open_time"]) + DAY_MS - 1) for r in csv.DictReader(fh)]

    def _shifted(self, symbol: str) -> list[Candle]:
        cs = self.raw[symbol]
        today = int(self._clock() * 1000) // DAY_MS * DAY_MS
        off = (today - DAY_MS) - cs[-1].open_time                 # la última vela abrió ayer y ya cerró
        return [Candle(c.open_time + off, c.open, c.high, c.low, c.close, c.volume, c.close_time + off) for c in cs]

    def closed_candles(self, symbol: str, limit: int = 60) -> list[Candle]:
        return self._shifted(symbol)[-limit:]

    def price(self, symbol: str) -> float:
        last = self.raw[symbol][-1].close
        return last * (1 + 0.002 * math.sin(self._clock() / 60))

    def depth(self, symbol: str, limit: int = 100) -> dict:
        p = self.price(symbol)
        bids = [[p * (1 - 0.0001 * (i + 1)), 50_000 / p] for i in range(20)]
        asks = [[p * (1 + 0.0001 * (i + 1)), 50_000 / p] for i in range(20)]
        return {"bids": bids, "asks": asks, "timestamp": int(self._clock() * 1000)}


def _vote(agent: str, voto: str, confianza: float, razon: str) -> Vote:
    return Vote.model_validate({"agente": agent, "voto": voto, "confianza": confianza, "razon": razon})


class DemoLLM:
    """Consejo simulado por reglas (sin Ollama). Mismo esquema de salida que el LLM real."""

    model = "demo-reglas"

    def __init__(self):
        self.prompts = load_prompts()

    def prompt_refs(self, names):
        return [self.prompts[n].ref() for n in names]

    def vote(self, agent: str, payload: dict, timeout=None, deadline_at=None) -> Vote:
        if agent == "tecnico":
            rsi = (payload.get("indicadores") or {}).get("rsi14")
            if rsi is not None and rsi > 75:
                return _vote(agent, voto="vetar", confianza=0.6, razon=f"RSI {rsi:.0f}: sobrecompra extrema")
            return _vote(agent, voto="confirmar", confianza=0.6, razon="indicadores sin contradicción (demo)")
        if agent == "riesgo":
            rr = (payload.get("plan") or {}).get("rr_neto") or 0
            dd = payload.get("drawdown") or 0
            ok = rr >= 1.5 and dd < 0.10
            return _vote(agent, voto="confirmar" if ok else "vetar", confianza=0.7,
                        razon=f"RR neto {rr:.2f}, drawdown {dd:.1%} (demo)")
        if agent == "regimen":
            trend = payload.get("tendencia")
            if trend == "alcista" and payload.get("volatilidad") == "normal":
                return _vote(agent, voto="confirmar", confianza=0.8, razon="tendencia alcista ordenada (demo)")
            return _vote(agent, voto="vetar", confianza=0.5, razon=f"régimen {trend}/{payload.get('volatilidad')} (demo)")
        return _vote(agent, voto="abstener", confianza=0.0, razon="sin fuente de sentimiento en la demo")

    def health(self, timeout: float = 3.0) -> dict:
        return {"disponible": True, "url": "demo", "modelo": self.model, "modelo_descargado": True,
                "latencia_ms": 0.0, "error": None}

    def chat_raw(self, messages):
        return "Modo demo: el LLM está simulado por reglas y no conversa."
