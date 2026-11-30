"""Deslizamiento medido con el libro de órdenes público (WP-22).

Para una orden a mercado de cierto monto (compra) o cantidad (venta) se recorre el libro de MEXC (`/api/v3/depth`)
y se calcula el VWAP de llenado. El deslizamiento real, en puntos básicos sobre el precio medio, es
    compra: (VWAP / medio − 1) · 10⁴        venta: (1 − VWAP / medio) · 10⁴
y se compara con el supuesto del modelo de costos (medio spread + deslizamiento fijo, `config/risk.yaml`).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np


@dataclass
class BookFill:
    side: str
    ref_mid: float
    vwap_fill: float
    filled_qty: float
    filled_notional: float
    complete: bool               # False si el libro consultado no alcanzó para todo el monto
    slip_real_bps: float
    slip_assumed_bps: float
    levels_used: int

    def as_dict(self) -> dict:
        return asdict(self)


def book_fill(depth: dict, side: str, assumed_bps: float, notional: float | None = None,
              qty: float | None = None) -> BookFill:
    bids = [(float(p), float(q)) for p, q in depth.get("bids", [])]
    asks = [(float(p), float(q)) for p, q in depth.get("asks", [])]
    if not bids or not asks:
        raise ValueError("libro vacío")
    mid = (bids[0][0] + asks[0][0]) / 2
    levels = asks if side == "buy" else bids
    got_q = got_n = 0.0
    used = 0
    for price, avail in levels:
        if notional is not None:
            need_n = float(notional) - got_n
            if need_n <= 1e-12:
                break
            take = min(avail, need_n / price)
        else:
            need_q = float(qty or 0.0) - got_q
            if need_q <= 1e-15:
                break
            take = min(avail, need_q)
        got_q += take
        got_n += take * price
        used += 1
    if got_q <= 0:
        raise ValueError("sin profundidad")
    vwap = got_n / got_q
    complete = (notional is not None and got_n >= notional * (1 - 1e-9)) or (qty is not None and got_q >= qty * (1 - 1e-9))
    slip = (vwap / mid - 1) * 1e4 if side == "buy" else (1 - vwap / mid) * 1e4
    return BookFill(side, mid, vwap, got_q, got_n, bool(complete), float(slip), float(assumed_bps), used)


def summary(values) -> dict:
    v = np.asarray([x for x in values if x is not None], float)
    if len(v) == 0:
        return {"n": 0, "media": None, "p50": None, "p75": None, "p95": None}
    return {"n": int(len(v)), "media": round(float(v.mean()), 3), "p50": round(float(np.percentile(v, 50)), 3),
            "p75": round(float(np.percentile(v, 75)), 3), "p95": round(float(np.percentile(v, 95)), 3)}
