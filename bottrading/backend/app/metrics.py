"""Métricas de desempeño como funciones puras (sin E/S). Las usan el backtest, los scripts y la API."""
from __future__ import annotations


def breakeven_win_rate(avg_win_pct: float, avg_loss_pct: float, round_trip_cost_pct: float) -> float | None:
    """Acierto mínimo para no perder dinero, con costos.

    Con ganancia bruta media W, pérdida bruta media L (ambas positivas, en fracción del monto) y costo de ida y
    vuelta c, una operación ganadora deja W − c y una perdedora cuesta L + c. La expectativa es cero cuando
    p·(W − c) = (1 − p)·(L + c), es decir:   p* = (L + c) / (W + L).

    Devuelve None si W + L = 0 (sin información). Puede ser > 1: entonces ni acertando siempre se cubren costos.
    """
    if avg_win_pct < 0 or avg_loss_pct < 0 or round_trip_cost_pct < 0:
        raise ValueError("W, L y c deben ser no negativos (L es la magnitud de la pérdida)")
    denom = avg_win_pct + avg_loss_pct
    if denom == 0:
        return None
    return (avg_loss_pct + round_trip_cost_pct) / denom


def closed_trade_returns(orders: list[dict]) -> list[float]:
    """Rendimiento NETO de cada operación cerrada (venta ejecutada) como fracción del costo de entrada.

    En cada venta: ingreso neto = monto − comisión, y `pnl` = ingreso neto − costo de entrada,
    así que costo de entrada = monto − comisión − pnl.
    """
    out = []
    for o in orders:
        if o.get("side") != "sell" or o.get("status") != "executed" or o.get("pnl") is None:
            continue
        entry = (o["notional"] or 0) - (o.get("fee") or 0) - o["pnl"]
        if entry > 0:
            out.append(o["pnl"] / entry)
    return out


def breakeven_from_trades(net_returns: list[float], round_trip_cost_pct: float) -> dict:
    """W y L BRUTOS (se suma de vuelta el costo de ida y vuelta) y el acierto de equilibrio con ese costo."""
    gross = [r + round_trip_cost_pct for r in net_returns]
    wins = [g for g in gross if g > 0]
    losses = [-g for g in gross if g <= 0]
    w = sum(wins) / len(wins) if wins else 0.0
    l_ = sum(losses) / len(losses) if losses else 0.0
    return {"n": len(gross), "W_bruto": w, "L_bruto": l_, "costo_ida_vuelta": round_trip_cost_pct,
            "acierto_equilibrio": breakeven_win_rate(w, l_, round_trip_cost_pct) if gross else None,
            "acierto_observado": (len(wins) / len(gross)) if gross else None}
