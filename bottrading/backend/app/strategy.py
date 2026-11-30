"""Tesis de la estrategia (WP-7): seguimiento de tendencia con confirmación, solo long.

Entrar largo solo si se cumplen TODAS las condiciones objetivas:
  1. señal del modelo (hoy: pronóstico > delta; con el contrato v2 del WP-10: probabilidad ≥ p_min);
  2. cierre por encima de la SMA corta (20) y de la SMA larga (50): tendencia de fondo alcista;
  3. volatilidad relativa (ATR14 / precio) por debajo de su percentil `vol_percentile_max` de las últimas
     `vol_lookback` velas: se evitan los picos de volatilidad, donde el SL por ATR queda demasiado lejos.
Funciona en tendencias ordenadas; falla en mercados laterales (cruces falsos) y en picos de volatilidad.
No hay ruta de venta en corto (ver docs/ESTRATEGIA.md: spot de MEXC, el protocolo prohíbe cortos).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from .indicators import atr_wilder, sma


@dataclass
class EntryFilters:
    enabled: bool = True
    sma_fast: int = 20
    sma_slow: int = 50
    vol_percentile_max: float = 0.80
    vol_lookback: int = 100
    atr_period: int = 14

    @property
    def history_needed(self) -> int:
        return max(self.sma_slow, self.vol_lookback + self.atr_period) + 1


def regime(candles: list, f: EntryFilters) -> dict:
    """Clasifica la última vela: tendencia (alcista | bajista | lateral) y volatilidad (alta | normal)."""
    c = np.array([x.close for x in candles], dtype=float)
    h = np.array([x.high for x in candles], dtype=float)
    l_ = np.array([x.low for x in candles], dtype=float)
    fast, slow = sma(c, f.sma_fast)[-1], sma(c, f.sma_slow)[-1]
    atr = atr_wilder(h, l_, c, f.atr_period)
    rel = atr / c
    window = rel[-f.vol_lookback:]
    window = window[~np.isnan(window)]
    pctl = float((window < rel[-1]).mean()) if len(window) >= 10 and not np.isnan(rel[-1]) else None
    if np.isnan(fast) or np.isnan(slow):
        trend = "indefinida"
    elif c[-1] > slow and fast > slow:
        trend = "alcista"
    elif c[-1] < slow and fast < slow:
        trend = "bajista"
    else:
        trend = "lateral"
    vol = "indefinida" if pctl is None else ("alta" if pctl > f.vol_percentile_max else "normal")
    return {"tendencia": trend, "volatilidad": vol, "sma_rapida": None if np.isnan(fast) else float(fast),
            "sma_lenta": None if np.isnan(slow) else float(slow), "atr_rel": None if np.isnan(rel[-1]) else float(rel[-1]),
            "percentil_vol": pctl}


def entry_conditions(candles: list, model_signal: bool, f: EntryFilters) -> tuple[bool, list[str], list[str], dict]:
    """(se cumplen todas, condiciones cumplidas, incumplidas, régimen). Sin filtros activos solo cuenta la señal."""
    reg = regime(candles, f)
    checks = [("señal del modelo", bool(model_signal))]
    if f.enabled:
        close = candles[-1].close
        checks += [
            (f"cierre > SMA{f.sma_fast}", reg["sma_rapida"] is not None and close > reg["sma_rapida"]),
            (f"cierre > SMA{f.sma_slow}", reg["sma_lenta"] is not None and close > reg["sma_lenta"]),
            (f"volatilidad bajo su percentil {f.vol_percentile_max:.0%}",
             reg["percentil_vol"] is not None and reg["percentil_vol"] <= f.vol_percentile_max),
        ]
    met = [name for name, ok in checks if ok]
    unmet = [name for name, ok in checks if not ok]
    return not unmet, met, unmet, reg


def as_dict(f: EntryFilters) -> dict:
    return asdict(f)
