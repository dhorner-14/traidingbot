"""WP-22: ejecución realista y consistencia backtest ↔ paper.

- Prueba dorada: la misma secuencia de velas por el backtest (repetición) y por el camino «en vivo» (FakeMexc que
  entrega las velas una a una) produce decisiones, órdenes y PnL idénticos.
- Mutación del futuro: tras decidir la vela t, alterar todas las velas posteriores (y agregar una vela abierta) no
  cambia la decisión, las variables, la probabilidad, el SL/TP ni el tamaño de t.
- Deslizamiento medido con el libro: VWAP, anotación de ejecuciones en vivo, modo book y reporte.
"""
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from app.agent import MIN_HISTORY, Agent
from app.backtest import StaticMexc, _read_clean_csv, iso_to_ms
from app.config import load_risk, load_strategy
from app.db import Database
from app.mexc import DAY_MS, Candle
from app.model import load_models
from app.slippage import book_fill, summary
from tests.conftest import make_candles

ROOT = Path(__file__).resolve().parents[2]


class Momentum:
    """Modelo de prueba que depende de las velas (no constante): compra/vende según el impulso de 5 días."""

    def predict(self, closes):
        c = np.asarray(closes, float)
        return float(c[-1] / c[-6] - 1)

    def info(self):
        return {"symbol": "X", "version": "momentum", "type": "fake", "variables": 1, "delta_contrato": None}


class StepMexc:
    """Camino en vivo: en el paso k solo existen las velas cerradas hasta la k; el ticker es la apertura de k+1."""

    def __init__(self, data):
        self.data, self.k = data, None

    def closed_candles(self, symbol, limit=60):
        return self.data[symbol][: self.k + 1][-limit:]

    def price(self, symbol):
        cs = self.data[symbol]
        return cs[self.k + 1].open if self.k + 1 < len(cs) else cs[self.k].close


def _strategy():
    s = load_strategy()
    return replace(s, entry_filters={**s.entry_filters, "enabled": False}, contrary_signal_exit=True)


def _norm_decisions(db, mode):
    keys = ("symbol", "candle_time", "forecast", "signal", "final_action", "risk_status", "exec_price", "sl_price",
            "tp_price", "size_notional", "risk_amount", "rr_net", "exit_reason")
    return sorted((tuple(d[k] for k in keys) for d in db.decisions(mode, None, 100000)), key=lambda x: (x[1], x[0]))


def _norm_orders(db, mode):
    keys = ("symbol", "candle_time", "side", "status", "qty", "price", "fee", "pnl", "reason")
    return sorted((tuple(o[k] for k in keys) for o in db.orders(mode, None, 100000)), key=lambda x: (x[1], x[0], x[2]))


def test_golden_backtest_and_live_paths_are_identical():
    risk = load_risk()
    data = {s: make_candles(MIN_HISTORY + 60, seed=i, drift=0.003 * (1 if i % 2 else -0.5)) for i, s in enumerate(risk.symbols)}
    models = {s: Momentum() for s in risk.symbols}
    steps = 45
    # (a) backtest: repetición sobre todas las velas
    db_bt = Database(":memory:")
    bt = Agent(risk, db_bt, StaticMexc(data), None, models,
               use_llm=False, strategy=_strategy())
    bt.replay(steps=steps, use_llm=False)
    # (b) en vivo: un ciclo por vela, con el reloj justo después de cada cierre
    n = len(data[risk.symbols[0]]) - 1
    feed = StepMexc(data)
    clock = {"t": 0.0}
    db_live = Database(":memory:")
    lv = Agent(risk, db_live, feed, None, models, use_llm=False, clock=lambda: clock["t"], strategy=_strategy())
    lv.start(); lv._stop_evt.set()
    for k in range(n - steps + 1, n + 1):                  # mismas velas de decisión que la repetición
        feed.k = k
        clock["t"] = (data[risk.symbols[0]][k].close_time + 60_000) / 1000
        lv.run_live_cycle()
    a, b = _norm_decisions(db_bt, "replay"), _norm_decisions(db_live, "live")
    assert len(a) == steps * len(risk.symbols) and a == b
    oa, ob = _norm_orders(db_bt, "replay"), _norm_orders(db_live, "live")
    assert oa and oa == ob, "las ejecuciones deben coincidir una a una"
    assert any(o[2] == "buy" for o in oa) and any(o[2] == "sell" for o in oa)
    pnl = lambda db, m: round(sum(s["cash"] + s["qty"] * s["last_price"] for s in db.all_sleeves(m).values()), 8)
    assert pnl(db_bt, "replay") == pnl(db_live, "live")


def test_future_mutation_does_not_change_the_decision_at_t():
    """Con el clasificador congelado y velas reales: alterar el futuro no cambia nada de la decisión en t."""
    risk, strat = load_risk(), load_strategy()
    models = load_models(ROOT / "models", risk.symbols, strat.modelo)
    sym = "BTCUSDT"
    cs = _read_clean_csv(ROOT / "data" / "processed" / f"{sym}_1d_limpio.csv", until_ms=iso_to_ms("2025-06-01"))
    t = len(cs) - 30

    def decide(candles):
        db = Database(":memory:")
        ag = Agent(risk, db, StaticMexc({s: candles for s in risk.symbols}), None, models, use_llm=False, strategy=strat)
        window = candles[max(0, t + 1 - MIN_HISTORY): t + 1]
        ag.process_candle("replay", sym, window, candles[t + 1].open, candles[t].close_time + 60_000, "model")
        d = db.decisions("replay", sym, 1)[0]
        audit = json.loads(next(r["payload_json"] for r in db.audit_rows() if r["kind"] == "decision"))
        return d, audit, models[sym].last_features.copy()

    base, base_audit, base_feat = decide(cs)
    rng = np.random.default_rng(7)
    mutated = cs[: t + 1]
    nxt = cs[t + 1]                         # la apertura de t+1 es el precio de ejecución conocido al decidir
    mutated.append(Candle(nxt.open_time, nxt.open, nxt.open * 1.5, nxt.open * 0.5, nxt.open * 1.3, nxt.volume * 9,
                          nxt.close_time))
    for c in cs[t + 2:]:
        f = float(rng.uniform(0.3, 3.0))
        mutated.append(Candle(c.open_time, c.open * f, c.high * f * 1.2, c.low * f * 0.8, c.close * f, c.volume * f, c.close_time))
    last = mutated[-1]
    mutated.append(Candle(last.open_time + DAY_MS, last.close, last.close * 2, last.close / 2, last.close * 1.7, 1.0,
                          last.close_time + DAY_MS))      # vela «abierta» al final
    mut, mut_audit, mut_feat = decide(mutated)
    for k in ("forecast", "delta", "signal", "final_action", "sl_price", "tp_price", "size_notional", "risk_amount",
              "rr_net", "entry_conditions", "regime", "invalidation_rule", "exec_price"):
        assert mut[k] == base[k], k
    assert mut_feat == base_feat
    assert mut_audit["velas"]["sha256"] == base_audit["velas"]["sha256"]
    assert mut_audit["variables"] == base_audit["variables"]


def test_book_vwap_and_slippage_sign():
    depth = {"bids": [["99", "1"], ["98", "10"]], "asks": [["101", "1"], ["102", "10"]]}
    b = book_fill(depth, "buy", 7.0, notional=101 + 2 * 102)
    assert b.ref_mid == 100 and b.filled_qty == pytest.approx(3) and b.vwap_fill == pytest.approx((101 + 204) / 3)
    assert b.slip_real_bps == pytest.approx(((305 / 3) / 100 - 1) * 1e4) and b.complete and b.levels_used == 2
    s = book_fill(depth, "sell", 7.0, qty=2)
    assert s.vwap_fill == pytest.approx(98.5) and s.slip_real_bps == pytest.approx(150)
    big = book_fill(depth, "buy", 7.0, notional=10_000)
    assert not big.complete
    assert summary([1, 2, 3, 4])["p50"] == 2.5 and summary([])["n"] == 0
    with pytest.raises(ValueError):
        book_fill({"bids": [], "asks": []}, "buy", 7, notional=1)


class BookMexc(StepMexc):
    def __init__(self, data, k):
        super().__init__(data)
        self.k = k

    def depth(self, symbol, limit=100):
        p = self.price(symbol)
        return {"bids": [[p * 0.9999, 1e6]], "asks": [[p * 1.0001, 0.001], [p * 1.0011, 1e6]]}


@pytest.mark.parametrize("model", ["fixed", "book"])
def test_live_fills_record_measured_slippage(model):
    risk = replace(load_risk(), slippage_model=model)
    data = {s: make_candles(MIN_HISTORY + 5, seed=i, drift=0.004) for i, s in enumerate(risk.symbols)}
    feed = BookMexc(data, MIN_HISTORY + 3)
    clock = (data[risk.symbols[0]][feed.k].close_time + 60_000) / 1000
    from tests.conftest import FakeModel
    db = Database(":memory:")
    ag = Agent(risk, db, feed, None, {s: FakeModel(0.05) for s in risk.symbols}, use_llm=False, clock=lambda: clock,
               strategy=_strategy())
    ag.start(); ag._stop_evt.set()
    ag.run_live_cycle()
    buys = [o for o in db.orders("live", None, 100) if o["side"] == "buy" and o["status"] == "executed"]
    assert buys and all(o["slip_real_bps"] is not None and o["ref_mid"] and o["vwap_fill"] for o in buys)
    assert all(o["slip_assumed_bps"] == risk.spread_bps + risk.slippage_bps for o in buys)
    o = buys[0]
    expected_cost = (o["vwap_fill"] / o["ref_mid"] - 1) * 1e4
    assert o["slip_real_bps"] == pytest.approx(expected_cost)
    if model == "book":                          # el costo de mercado sale del libro: sin medio spread fijo
        assert o["spread_cost"] == 0
        assert o["slippage_cost"] == pytest.approx(o["qty"] * o["price"] * (1 - 1 / (1 + o["slip_real_bps"] / 1e4)), rel=0.02)
    else:
        assert o["spread_cost"] > 0


def test_backtest_does_not_measure_the_book():
    risk = load_risk()
    data = {s: make_candles(MIN_HISTORY + 10, seed=i, drift=0.004) for i, s in enumerate(risk.symbols)}
    from tests.conftest import FakeModel
    db = Database(":memory:")
    ag = Agent(risk, db, BookMexc(data, MIN_HISTORY + 8), None, {s: FakeModel(0.05) for s in risk.symbols},
               use_llm=False, strategy=_strategy())
    ag.replay(steps=5, use_llm=False)
    assert all(o["slip_real_bps"] is None for o in db.orders("replay", None, 1000))

