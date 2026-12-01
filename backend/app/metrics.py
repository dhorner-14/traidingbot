"""Métricas de desempeño como funciones puras (sin E/S). Las usan el backtest, los scripts y la API.

Convenciones (docs/METRICAS.md):
- Una «operación» es una venta ejecutada (cierra la posición); su resultado es el `pnl` neto de todos los costos.
- Sharpe: rendimientos diarios del patrimonio, tasa libre de riesgo 0, anualizado con √365 (cripto opera 24/7).
- Con menos de `SMALL_SAMPLE` operaciones se marca `muestra_pequena`; sin operaciones el acierto es «no definido».
"""
from __future__ import annotations

import math

SMALL_SAMPLE = 30
DAYS_PER_YEAR = 365


def win_rate(pnls: list[float]) -> float | None:
    return (sum(1 for p in pnls if p > 0) / len(pnls)) if pnls else None


def wilson_interval(wins: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """Intervalo de Wilson para una proporción (por defecto al 95 %). None si n = 0."""
    if n <= 0:
        return None
    if not 0 <= wins <= n:
        raise ValueError("wins debe estar entre 0 y n")
    p = wins / n
    z2 = z * z
    center = (p + z2 / (2 * n)) / (1 + z2 / n)
    margin = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, center - margin), min(1.0, center + margin)


def expectancy(pnls: list[float]) -> float | None:
    """PnL neto medio por operación (USDT)."""
    return sum(pnls) / len(pnls) if pnls else None


def expectancy_r(r_multiples: list[float]) -> float | None:
    """Expectativa en múltiplos de R (R = pérdida si se toca el SL; disponible desde el WP-4)."""
    return sum(r_multiples) / len(r_multiples) if r_multiples else None


def profit_factor(pnls: list[float]) -> float | None:
    """Ganancia bruta / pérdida bruta (de operaciones netas). None si no hay pérdidas (no definido)."""
    gains = sum(p for p in pnls if p > 0)
    losses = -sum(p for p in pnls if p < 0)
    return None if losses == 0 else gains / losses


def rr_net(pnls: list[float]) -> float | None:
    """Ganancia neta media / pérdida neta media (en magnitud)."""
    w = [p for p in pnls if p > 0]
    l_ = [-p for p in pnls if p < 0]
    if not w or not l_:
        return None
    return (sum(w) / len(w)) / (sum(l_) / len(l_))


def max_drawdown(equity: list[float]) -> dict:
    """Caída máxima desde un pico (fracción) y su duración en velas (del pico a la recuperación o al final)."""
    peak, peak_i, mdd, start, end = -math.inf, 0, 0.0, None, None
    for i, v in enumerate(equity):
        if v > peak:
            peak, peak_i = v, i
        dd = (peak - v) / peak if peak > 0 else 0.0
        if dd > mdd:
            mdd, start, end = dd, peak_i, i
    duration = 0
    if start is not None and end is not None:
        recovered = next((j for j in range(end, len(equity)) if equity[j] >= equity[start]), None)
        duration = (recovered if recovered is not None else len(equity) - 1) - start
    return {"max_drawdown": mdd, "duracion_velas": duration, "pico_idx": start, "valle_idx": end}


def daily_returns(equity: list[float]) -> list[float]:
    return [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity)) if equity[i - 1] > 0]


def sharpe(equity: list[float], periods_per_year: int = DAYS_PER_YEAR) -> float | None:
    r = daily_returns(equity)
    if len(r) < 2:
        return None
    mean = sum(r) / len(r)
    var = sum((x - mean) ** 2 for x in r) / (len(r) - 1)
    if var <= 0:
        return None
    return mean / math.sqrt(var) * math.sqrt(periods_per_year)


def summary(pnls: list[float], equity: list[float], *, costs: dict | None = None, exposure: float | None = None,
            r_multiples: list[float] | None = None, round_trip_cost_pct: float | None = None,
            net_returns: list[float] | None = None) -> dict:
    """Todas las métricas juntas, con banderas de muestra pequeña e intervalos."""
    n = len(pnls)
    wins = sum(1 for p in pnls if p > 0)
    dd = max_drawdown(equity) if equity else {"max_drawdown": None, "duracion_velas": None}
    wi = wilson_interval(wins, n)
    out = {
        "operaciones": n,
        "muestra_pequena": n < SMALL_SAMPLE,
        "win_rate": win_rate(pnls),
        "win_rate_ic95": list(wi) if wi else None,
        "expectativa_usdt": expectancy(pnls),
        "expectativa_r": expectancy_r(r_multiples or []),
        "profit_factor": profit_factor(pnls),
        "rr_neto": rr_net(pnls),
        "max_drawdown": dd["max_drawdown"],
        "max_drawdown_duracion_velas": dd["duracion_velas"],
        "sharpe": sharpe(equity),
        "rendimiento_total": (equity[-1] / equity[0] - 1) if len(equity) >= 2 and equity[0] > 0 else None,
        "exposicion": exposure,
        "costos": costs or {},
    }
    if round_trip_cost_pct is not None and net_returns is not None:
        out["equilibrio"] = breakeven_from_trades(net_returns, round_trip_cost_pct)
    return out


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
