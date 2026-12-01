"""Líneas base del WP-11A (definidas en el pre-registro de docs/MODELO.md antes de ver resultados).

- Comprar y mantener: `backtest._buy_hold_metrics`.
- Cruce de medias SMA10/SMA30: `SmaCrossModel`, que se enchufa en el MISMO `Agent` que el modelo (motor de órdenes,
  SL/TP, tamaño y riesgo).
- Azar: `random_baseline`, Monte Carlo con las mismas operaciones (número, duración y monto) que el modelo en días
  al azar, con los mismos costos.
- Modelo lineal por pliegue: `FoldLinearModel`, el modelo del protocolo reentrenado solo con el entrenamiento de
  cada pliegue (escalador incluido), para que el backtest en los pliegues de TR sea fuera de muestra.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from .features import compute_features
from .paper import PaperBroker
from .strategy import EntryFilters, regime


class SmaCrossModel:
    """+1 si SMA(fast) > SMA(slow) al cierre, −1 si no. El agente compra si el valor supera `delta` y sale si no."""

    def __init__(self, symbol: str = "", fast: int = 10, slow: int = 30):
        self.symbol, self.fast, self.slow = symbol, fast, slow
        self.version = f"sma{fast}_{slow}"

    def predict(self, closes) -> float:
        c = np.asarray(closes, float)
        if len(c) < self.slow:
            return -1.0
        return 1.0 if c[-self.fast:].mean() > c[-self.slow:].mean() else -1.0

    def info(self) -> dict:
        return {"symbol": self.symbol, "version": self.version, "type": "regla", "variables": 0, "delta_contrato": None}


class FoldLinearModel:
    """Regresión lineal del protocolo (20 rezagos → y) con StandardScaler, ajustada solo con `closes_train`."""

    def __init__(self, symbol: str, closes_train, lags: int = 20):
        from sklearn.linear_model import LinearRegression
        from sklearn.preprocessing import StandardScaler
        self.symbol = symbol
        self.variables = [f"r_t-{k}" for k in range(lags - 1, -1, -1)]
        c = np.asarray(closes_train, float)
        X = np.array([compute_features(c[: i + 1], self.variables)[0] for i in range(lags, len(c) - 1)])
        y = c[lags + 1:] / c[lags:-1] - 1
        self.scaler = StandardScaler().fit(X)
        self.model = LinearRegression().fit(self.scaler.transform(X), y)
        self.version = f"lineal-pliegue-{len(y)}"

    def predict(self, closes) -> float:
        x = self.scaler.transform(compute_features(closes, self.variables))
        return float(self.model.predict(x)[0])

    def info(self) -> dict:
        return {"symbol": self.symbol, "version": self.version, "type": "lineal", "variables": len(self.variables),
                "delta_contrato": None}


# ------------------------------------------------------------------------------------------------ azar
def _random_starts(rng, steps: int, durations: list[int]) -> list[int] | None:
    """Inicios al azar sin solaparse (barras y estrellas): cada operación ocupa [inicio, inicio + duración)."""
    n, total = len(durations), sum(durations)
    slack = steps - total
    if slack < 0:
        return None
    slots = np.sort(rng.choice(slack + n, size=n, replace=False))
    starts, used = [], 0
    for j, s in enumerate(slots):
        starts.append(int(s - j + used))
        used += durations[j]
    return starts


def random_baseline(trades: list[dict], candles: dict, steps: int, risk, n_runs: int = 1000, seed: int = 42) -> dict:
    """PnL total (USDT) de `n_runs` corridas al azar con las mismas operaciones que el modelo, por par.

    Compra a la apertura del día siguiente a la decisión y vende a la apertura del día de salida (o al último cierre)."""
    rng = np.random.default_rng(seed)
    by_sym = defaultdict(list)
    for t in trades:
        by_sym[t["simbolo"]].append(t)
    costs = risk.costs()
    totals = np.zeros(n_runs)
    for s, ts in by_sym.items():
        cs = candles[s]
        base = len(cs) - steps
        rule = risk.symbol_rules[s]
        durs = [int(t["dias"]) for t in ts]
        amts = [float(t["monto"]) for t in ts]

        def px(k):                                        # apertura de la vela siguiente a la decisión k
            i = base + k + 1
            return cs[i].open if i < len(cs) else cs[-1].close

        for r in range(n_runs):
            perm = rng.permutation(len(ts))
            d = [durs[i] for i in perm]
            starts = _random_starts(rng, steps, d)
            if starts is None:
                continue
            for j, i in enumerate(perm):
                b = PaperBroker(amts[i] * 1.01 + 10, qty_step=rule.qty_step, min_notional=rule.min_notional, costs=costs)
                cash0 = b.cash
                if b.buy(px(starts[j]), amts[i], "market").status != "executed":
                    continue
                b.sell(px(min(starts[j] + d[j], steps - 1)), "market")
                totals[r] += b.cash - cash0
    return {"pnl_usdt": totals, "n_corridas": n_runs, "semilla": seed,
            "operaciones_por_par": {s: len(v) for s, v in by_sym.items()}}


def empirical_p(model_value: float, samples) -> dict:
    s = np.asarray(samples, float)
    return {"percentil": round(float((s < model_value).mean() * 100), 1),
            "p_valor": round(float((1 + (s >= model_value).sum()) / (1 + len(s))), 4),
            "mediana": round(float(np.median(s)), 2), "p5": round(float(np.percentile(s, 5)), 2),
            "p95": round(float(np.percentile(s, 95)), 2)}


# ------------------------------------------------------------------------------------------------ régimen
def regime_series(candles: list, steps: int, f: EntryFilters | None = None) -> list[str]:
    """Régimen (tendencia/volatilidad) de cada día de decisión del periodo, con la información hasta ese cierre."""
    f = f or EntryFilters()
    n = len(candles)
    out = []
    for k in range(steps):
        i = n - steps + k
        r = regime(candles[max(0, i + 1 - 150): i + 1], f)
        out.append(f"{r['tendencia']}/{r['volatilidad']}")
    return out


def regime_table(trades_by_strategy: dict, candles: dict, steps: int) -> list[dict]:
    """Por régimen: días de mercado, rendimiento medio diario del activo (lo que gana comprar y mantener ese día) y,
    por estrategia, operaciones, acierto y rendimiento medio neto por operación (régimen al entrar)."""
    rows: defaultdict[str, dict[str, Any]] = defaultdict(lambda: {"dias": 0, "ret_activo": []})
    for s, cs in candles.items():
        regs = regime_series(cs, steps)
        n = len(cs)
        for k, reg in enumerate(regs):
            i = n - steps + k
            rows[reg]["dias"] += 1
            if i + 1 < n:
                rows[reg]["ret_activo"].append(cs[i + 1].close / cs[i].close - 1)
    for name, trades in trades_by_strategy.items():
        for t in trades:
            reg = t.get("regimen") or "sin_registro"
            if reg not in rows:
                rows[reg]
            rows[reg].setdefault(name, []).append(t["pnl"] / t["monto"] if t["monto"] else 0.0)
    table = []
    for reg, v in sorted(rows.items()):
        row = {"regimen": reg, "dias_par": v["dias"],
               "ret_diario_activo_pct": round(float(np.mean(v["ret_activo"])) * 100, 3) if v["ret_activo"] else None}
        for name in trades_by_strategy:
            r = v.get(name, [])
            row[f"{name}_operaciones"] = len(r)
            row[f"{name}_acierto_pct"] = round(float(np.mean([x > 0 for x in r])) * 100, 1) if r else None
            row[f"{name}_ret_medio_pct"] = round(float(np.mean(r)) * 100, 2) if r else None
        table.append(row)
    return table
