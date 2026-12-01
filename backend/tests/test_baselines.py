"""WP-11A: líneas base (cruce, azar), extracción de operaciones y motor compartido entre backtest y agente."""
import importlib.util
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from app import agent as agentmod
from app.backtest import run_agent_variant
from app.baselines import (FoldLinearModel, SmaCrossModel, _random_starts, empirical_p, random_baseline,
                           regime_table)
from app.config import load_strategy
from tests.conftest import FakeModel, make_candles

ROOT = Path(__file__).resolve().parents[2]


def nofilter():
    s = load_strategy()
    return replace(s, entry_filters={**s.entry_filters, "enabled": False})


def candles_for(risk, n=200, drift=0.002):
    return {s: make_candles(n, seed=i, drift=drift) for i, s in enumerate(risk.symbols)}


def test_backtest_and_agent_share_the_same_engine(risk, monkeypatch):
    """El backtest no tiene lógica propia: cada paso es Agent.process_candle (riesgo, órdenes y tamaño del bot)."""
    calls = []
    real = agentmod.Agent.process_candle
    monkeypatch.setattr(agentmod.Agent, "process_candle", lambda self, *a, **k: calls.append(a[1]) or real(self, *a, **k))
    cs = candles_for(risk)
    for models in ({s: FakeModel(0.05) for s in risk.symbols}, {s: SmaCrossModel(s) for s in risk.symbols}):
        calls.clear()
        out = run_agent_variant(cs, models, risk, None, 30, False, strategy=nofilter(), keep_trades=True)
        assert len(calls) == 30 * len(risk.symbols) and out["pasos"] == 30


def test_trades_reconcile_with_final_equity(risk):
    cs = candles_for(risk)
    out = run_agent_variant(cs, {s: SmaCrossModel(s) for s in risk.symbols}, risk, None, 60, False,
                            strategy=nofilter(), keep_trades=True)
    assert out["trades"], "el cruce en tendencia alcista debe operar"
    pnl = sum(t["pnl"] for t in out["trades"])
    assert pnl == pytest.approx(out["patrimonio_final"] - risk.initial_capital, abs=0.05)
    assert all(t["dias"] >= 1 and t["monto"] > 0 and 0 <= t["entrada"] <= t["salida"] for t in out["trades"])
    assert len(out["equity_diaria"]) == 61


def test_sma_cross_signal():
    up = np.linspace(100, 130, 40)
    m = SmaCrossModel()
    assert m.predict(up) == 1.0 and m.predict(up[::-1]) == -1.0 and m.predict(up[:20]) == -1.0


def test_random_starts_do_not_overlap():
    rng = np.random.default_rng(0)
    for _ in range(200):
        d = list(rng.integers(1, 8, size=5))
        st = _random_starts(rng, 60, d)
        spans = sorted(zip(st, [s + x for s, x in zip(st, d)]))
        assert spans[0][0] >= 0 and spans[-1][1] <= 60
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    assert _random_starts(rng, 5, [3, 3]) is None


def test_random_baseline_keeps_trade_count_and_costs(risk):
    cs = candles_for(risk, drift=0.0)
    trades = [{"simbolo": "BTCUSDT", "dias": 3, "monto": 100.0, "pnl": 0.0}] * 4
    r = random_baseline(trades, cs, 60, risk, n_runs=50)
    assert r["operaciones_por_par"] == {"BTCUSDT": 4} and len(r["pnl_usdt"]) == 50
    flat = {s: [replace(c, open=100.0, high=100.0, low=100.0, close=100.0) for c in v] for s, v in cs.items()}
    rf = random_baseline(trades, flat, 60, risk, n_runs=10)
    assert (rf["pnl_usdt"] < 0).all()                     # precio fijo: el azar solo paga costos


def test_empirical_p_value():
    s = np.arange(100.0)
    assert empirical_p(1000.0, s)["p_valor"] == pytest.approx(1 / 101, abs=1e-4)
    assert empirical_p(-1.0, s)["p_valor"] == 1.0 and empirical_p(49.5, s)["percentil"] == 50.0


def test_fold_linear_model_uses_only_training_closes():
    c = 100 * np.exp(np.cumsum(np.random.default_rng(4).normal(0, 0.02, 400)))
    m1 = FoldLinearModel("X", c[:300])
    assert m1.scaler.n_samples_seen_ == 300 - 21          # filas de entrenamiento: solo los cierres recibidos
    assert np.isfinite(m1.predict(c[:330]))


def test_regime_table_counts_days(risk):
    cs = candles_for(risk)
    tab = regime_table({"modelo": [{"simbolo": "BTCUSDT", "regimen": "alcista/normal", "pnl": 1.0, "monto": 10.0}]}, cs, 30)
    assert sum(r["dias_par"] for r in tab) == 30 * len(risk.symbols)
    assert sum(r["modelo_operaciones"] for r in tab) == 1


def test_baselines_script_refuses_te(risk):
    spec = importlib.util.spec_from_file_location("run_baselines", ROOT / "scripts" / "run_baselines.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with pytest.raises(SystemExit):
        mod.periods(risk, ["VA", "TE"])
