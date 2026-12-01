"""Comparación sobre el MISMO periodo y con los MISMOS costos:
modelo sin LLM · agente con LLM · comprar y mantener.

Reutiliza el mismo Agent (riesgo + simulador) sobre una base en memoria, así que no hay lógica duplicada.
Al final se liquidan las posiciones al último cierre y se cobra el costo de venta, en las tres estrategias.
"""
from __future__ import annotations

from pathlib import Path

from .agent import MIN_HISTORY, Agent
from .config import RiskConfig
from .db import Database
from .mexc import DAY_MS, Candle
from .paper import PaperBroker


class CsvMexc:
    """Velas diarias limpias del notebook (`data/processed/<SIMBOLO>_1d_limpio.csv`) con la interfaz de MexcClient.

    Permite backtests largos (VA y TE completos) sin el límite de 500 velas por consulta de MEXC. `until` recorta la
    serie a las velas que abren antes de esa fecha (ms UTC) para simular el pasado sin ver el futuro.
    """

    def __init__(self, symbols: list[str], directory: Path, until_ms: int | None = None):
        self.data = {s: _read_clean_csv(directory / f"{s}_1d_limpio.csv", until_ms) for s in symbols}

    def closed_candles(self, symbol, limit=60):
        return self.data[symbol][-limit:]

    def price(self, symbol):
        return self.data[symbol][-1].close


def partition_bounds(outputs_dir: Path, symbol: str) -> dict:
    """Fechas de TR/VA/TE que fijó el notebook (`outputs/tabla_particiones.csv`), por fecha de EMISIÓN de la señal.

    Devuelve {"TR": (inicio, fin), "VA": (...), "TE": (...)} como fechas ISO. Es la única fuente de los cortes: así
    ningún script puede elegir a mano un periodo que se meta en TE.
    """
    import csv
    path = outputs_dir / "tabla_particiones.csv"
    if not path.exists():
        raise FileNotFoundError(f"Falta {path}. Ejecuta notebooks/avance1_mexc.ipynb.")
    with path.open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["simbolo"] == symbol]
    return {r["conjunto"]: (r["emision_inicio"], r["emision_fin"]) for r in rows}


def iso_to_ms(day: str) -> int:
    from datetime import datetime, timezone
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp() * 1000)


def _read_clean_csv(path: Path, until_ms: int | None = None) -> list:
    import csv
    from datetime import datetime
    if not path.exists():
        raise FileNotFoundError(f"Falta {path}. Ejecuta notebooks/avance1_mexc.ipynb para generarlo.")
    out = []
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            ot = int(datetime.fromisoformat(row["fecha"]).timestamp() * 1000)
            if until_ms is not None and ot >= until_ms:
                break
            out.append(Candle(ot, float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]),
                              float(row["volume"]), ot + DAY_MS - 1))
    return out


class StaticMexc:
    """Entrega siempre las mismas velas (ya descargadas) con la interfaz de MexcClient."""

    def __init__(self, candles_by_symbol: dict):
        self.data = candles_by_symbol

    def closed_candles(self, symbol, limit=60):
        return self.data[symbol][-limit:]

    def price(self, symbol):
        return self.data[symbol][-1].close


def _metrics(initial: float, series: list, final: float, orders: list, decisions: list | None = None) -> dict:
    """Métricas de una estrategia. Todas salen de `metrics.py` (mismas fórmulas que la API)."""
    from . import metrics as M
    equity = [initial] + list(series) + [final]
    executed = [o for o in orders if o["status"] == "executed"]
    pnls = [o["pnl"] for o in executed if o["side"] == "sell" and o.get("pnl") is not None]
    decisions = decisions or []
    lat = [d["latency_ms"] for d in decisions if d.get("latency_ms") is not None]
    fees = sum(o.get("fee") or 0 for o in executed)
    spread = sum(o.get("spread_cost") or 0 for o in executed)
    slip = sum(o.get("slippage_cost") or 0 for o in executed)
    s = M.summary(pnls, equity, costs={"comisiones": fees, "spread": spread, "deslizamiento": slip,
                                         "total": fees + spread + slip})
    dd = s["max_drawdown"] or 0.0
    return {
        "patrimonio_final": round(final, 2),
        "rendimiento_neto_pct": round((final / initial - 1) * 100, 3),
        "max_drawdown_pct": round(dd * 100, 3),
        "max_drawdown_duracion_velas": s["max_drawdown_duracion_velas"],
        "operaciones_cerradas": len(pnls),
        "win_rate_pct": round(s["win_rate"] * 100, 2) if s["win_rate"] is not None else None,   # None = no definido
        "win_rate_ic95_pct": [round(x * 100, 1) for x in s["win_rate_ic95"]] if s["win_rate_ic95"] else None,
        "muestra_pequena": s["muestra_pequena"],
        "expectativa_usdt": None if s["expectativa_usdt"] is None else round(s["expectativa_usdt"], 2),
        "profit_factor": None if s["profit_factor"] is None else round(s["profit_factor"], 3),
        "rr_neto": None if s["rr_neto"] is None else round(s["rr_neto"], 3),
        "sharpe": None if s["sharpe"] is None else round(s["sharpe"], 3),
        # Comisiones + medio spread + deslizamiento de todas las ejecuciones (WP-1).
        "costos_totales": round(fees + spread + slip, 4),
        "comisiones": round(fees, 4),
        "acciones_rechazadas": sum(1 for d in decisions if d["risk_status"] in ("bloqueado", "rechazado")),
        "latencia_media_ms": round(sum(lat) / len(lat), 1) if lat else None,
    }


def run_agent_variant(candles: dict, models: dict, risk: RiskConfig, llm, steps: int, use_llm: bool,
                      keep_orders: bool = False, strategy=None, keep_trades: bool = False) -> dict:
    """Corre el MISMO `Agent` (riesgo, motor de órdenes, tamaño) en modo repetición sobre una base en memoria.
    `keep_trades` agrega las operaciones cerradas y la serie diaria de patrimonio (WP-11A)."""
    db = Database(":memory:")
    agent = Agent(risk, db, StaticMexc(candles), llm, models, use_llm=use_llm, strategy=strategy)
    res = agent.replay(steps=steps, use_llm=use_llm)
    if res["error"]:
        return {"error": res["error"]}
    agent.liquidate("replay", prices={s: candles[s][-1].close for s in candles})
    decisions = db.decisions("replay", None, 100000)
    times = sorted({d["candle_time"] for d in decisions})
    by_t: dict[int, float] = {}
    for e in db.equity_series("replay", None, 100000):
        if e["candle_time"] in times:
            by_t[e["candle_time"]] = by_t.get(e["candle_time"], 0.0) + e["equity"]
    series = [by_t[t] for t in times if t in by_t]
    final = sum(s["cash"] for s in db.all_sleeves("replay").values())
    orders = db.orders("replay", None, 100000)
    out = _metrics(risk.initial_capital, series, final, orders, decisions)
    out["pasos"] = len(times)
    if keep_orders:
        from .metrics import closed_trade_returns
        out["retornos_netos"] = closed_trade_returns(orders)
    if keep_trades:
        out["trades"] = extract_trades(orders, decisions, times)
        out["equity_diaria"] = [risk.initial_capital] + series
    db.close()
    return out


def run_compare(candles: dict, models: dict, risk: RiskConfig, llm, steps: int, include_llm=True) -> dict:
    results = {"modelo_sin_llm": run_agent_variant(candles, models, risk, llm, steps, use_llm=False)}
    if include_llm:
        results["agente_con_llm"] = run_agent_variant(candles, models, risk, llm, steps, use_llm=True)
    results["comprar_y_mantener"] = _buy_hold_metrics(candles, risk, steps)
    return results


def _buy_hold_metrics(candles: dict, risk: RiskConfig, steps: int) -> dict:
    n = min(len(v) for v in candles.values())
    steps = min(steps, n - MIN_HISTORY)
    series, orders, final = [0.0] * steps, [], 0.0
    for sym, cs in candles.items():
        r = risk.symbol_rules[sym]
        b = PaperBroker(risk.sleeve_capital, qty_step=r.qty_step, min_notional=r.min_notional, costs=risk.costs())
        start = len(cs) - steps
        fill = b.buy(cs[start + 1].open if start + 1 < len(cs) else cs[start].close, risk.sleeve_capital)
        orders.append(fill.as_order())
        for k in range(steps):
            series[k] += b.equity(cs[start + k].close)
        if b.qty > 0:
            sell = b.sell(cs[-1].close)
            orders.append(sell.as_order())
        final += b.cash
    out = _metrics(risk.initial_capital, series, final, orders)
    out.update({"pasos": steps, "mae_rmse": "no aplica", "latencia_media_ms": None, "acciones_rechazadas": 0})
    return out


def extract_trades(orders: list, decisions: list, times: list) -> list[dict]:
    """Operaciones cerradas a partir de las ejecuciones: compra(s) que abren → venta que deja la cantidad en 0.
    `entrada`/`salida` son índices de paso (0 = primera vela del periodo); el régimen es el de la decisión de entrada."""
    idx = {t: i for i, t in enumerate(times)}
    regime = {(d["symbol"], d["candle_time"]): d.get("regime") for d in decisions}
    open_: dict[str, dict] = {}
    out: list[dict] = []
    for o in sorted((o for o in orders if o["status"] == "executed"), key=lambda o: o["id"]):
        s = o["symbol"]
        if o["side"] == "buy":
            tr = open_.setdefault(s, {"simbolo": s, "entrada": idx.get(o["candle_time"], len(times) - 1),
                                      "regimen": regime.get((s, o["candle_time"])), "monto": 0.0, "pnl": 0.0})
            tr["monto"] += o["notional"] or 0.0
        elif s in open_:
            tr = open_[s]
            tr["pnl"] += o["pnl"] or 0.0
            if (o.get("qty_after") or 0.0) <= 0:
                tr["salida"] = idx.get(o["candle_time"], len(times) - 1)
                tr["motivo"] = o.get("reason")
                tr["dias"] = max(1, tr["salida"] - tr["entrada"])
                out.append(open_.pop(s))
    return out
