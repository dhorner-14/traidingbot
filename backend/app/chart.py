"""Datos del gráfico de velas (WP-18): OHLCV + indicadores del WP-2 + marcadores de operaciones + niveles SL/TP.

Los indicadores salen de `indicators.py` (verificados contra TA-Lib). Solo velas cerradas. Los NaN de los primeros
valores (historia insuficiente) se envían como null.
"""
from __future__ import annotations

import math

import numpy as np

from .indicators import atr_wilder, bollinger, macd, rsi_wilder, sma, vwap_rolling


def _clean(a) -> list:
    return [None if v is None or not math.isfinite(float(v)) else round(float(v), 8) for v in np.asarray(a, float)]


def chart_payload(symbol: str, interval: str, candles: list, orders: list, sleeve: dict | None,
                  open_orders: list) -> dict:
    h = np.array([c.high for c in candles], float)
    l_ = np.array([c.low for c in candles], float)
    c = np.array([x.close for x in candles], float)
    bb = bollinger(c, 20, 2.0) if len(c) else {"upper": [], "middle": [], "lower": []}
    m = macd(c) if len(c) else {"macd": [], "signal": [], "hist": []}
    times = {x.open_time for x in candles}
    markers = []
    for od in sorted((x for x in orders if x.get("status") == "executed"), key=lambda x: x["id"]):
        if od.get("candle_time") not in times:
            continue
        markers.append({"t": od["candle_time"], "tipo": "entrada" if od["side"] == "buy" else "salida",
                        "precio": od.get("price"), "motivo": od.get("reason"), "pnl": od.get("pnl")})
    levels: dict = {"sl": None, "tp": None, "entrada": None, "pendientes": []}
    if sleeve and (sleeve.get("qty") or 0) > 0:
        levels.update(sl=sleeve.get("sl_price"), tp=sleeve.get("tp_price"), entrada=sleeve.get("entry_price"))
    for od in open_orders:
        if od.get("kind") == "entry" and od.get("status") in ("pending", "partial"):
            levels["pendientes"].append({"precio": od.get("limit_price"), "sl": od.get("sl_price"),
                                         "tp": od.get("tp_price"), "vence": od.get("expires_at")})
    return {
        "symbol": symbol, "interval": interval, "n": len(candles),
        "candles": [{"t": x.open_time, "o": x.open, "h": x.high, "l": x.low, "c": x.close, "v": x.volume}
                    for x in candles],
        "indicadores": {
            "sma20": _clean(sma(c, 20)) if len(c) else [],
            "bb_upper": _clean(bb["upper"]), "bb_middle": _clean(bb["middle"]), "bb_lower": _clean(bb["lower"]),
            "rsi14": _clean(rsi_wilder(c, 14)) if len(c) else [],
            "macd": _clean(m["macd"]), "macd_signal": _clean(m["signal"]), "macd_hist": _clean(m["hist"]),
            "atr14": _clean(atr_wilder(h, l_, c, 14)) if len(c) else [],
            # VWAP intradía (WP-24): ventana de un día de velas del intervalo; en diario no aplica
            "vwap": (_clean(vwap_rolling(h, l_, c, np.array([x.volume for x in candles], float),
                                         {"4h": 6, "60m": 24, "15m": 96}[interval]))
                     if interval in ("4h", "60m", "15m") and len(c) else []),
        },
        "marcadores": markers,
        "niveles": levels,
        "nota": "Solo velas cerradas. Indicadores de backend/app/indicators.py (verificados contra TA-Lib).",
    }
