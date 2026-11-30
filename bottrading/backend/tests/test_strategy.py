"""WP-7: condiciones de entrada objetivas, régimen y ausencia de ventas en corto."""
import inspect
import json

import numpy as np

from app import paper, risk as riskmod
from app.mexc import Candle
from app.strategy import EntryFilters, entry_conditions, regime
from tests.conftest import FakeLLM, FakeMexc

F = EntryFilters()
DAY = 86_400_000


def series(closes, spread=0.01):
    out = []
    for i, c in enumerate(closes):
        ot = i * DAY
        out.append(Candle(ot, c, c * (1 + spread), c * (1 - spread), c, 1e6, ot + DAY - 1))
    return out


def trend_up(n=200):
    rng = np.random.default_rng(3)
    return series(100 * np.exp(np.cumsum(0.004 + rng.normal(0, 0.004, n))))


def test_orderly_uptrend_meets_all_conditions():
    ok, met, unmet, reg = entry_conditions(trend_up(), True, F)
    assert ok and unmet == [] and reg["tendencia"] == "alcista" and reg["volatilidad"] == "normal"
    assert {"señal del modelo", "cierre > SMA20", "cierre > SMA50"} <= set(met)


def test_without_model_signal_never_enters():
    ok, _, unmet, _ = entry_conditions(trend_up(), False, F)
    assert not ok and unmet == ["señal del modelo"]


def test_downtrend_fails_trend_conditions():
    cs = series(list(np.linspace(200, 100, 200)))
    ok, _, unmet, reg = entry_conditions(cs, True, F)
    assert not ok and "cierre > SMA50" in unmet and reg["tendencia"] == "bajista"


def test_volatility_spike_fails_volatility_condition():
    cs = trend_up()
    spike = [Candle(c.open_time, c.open, c.close * 1.15, c.close * 0.85, c.close, c.volume, c.close_time)
             for c in cs[-3:]]
    ok, _, unmet, reg = entry_conditions(cs[:-3] + spike, True, F)
    assert not ok and any("volatilidad" in u for u in unmet) and reg["volatilidad"] == "alta"


def test_filters_disabled_only_needs_signal():
    cs = series(list(np.linspace(200, 100, 200)))
    ok, met, unmet, _ = entry_conditions(cs, True, EntryFilters(enabled=False))
    assert ok and met == ["señal del modelo"]


def test_lateral_market_regime():
    # plano en 100, baja a 95 durante 20 velas y rebota a 102: cierre > SMA50 pero SMA20 < SMA50 → lateral
    cs = series([100.0] * 177 + [95.0] * 20 + [98.0, 100.0, 102.0])
    reg = regime(cs, F)
    assert reg["tendencia"] == "lateral" and reg["sma_rapida"] < reg["sma_lenta"] < cs[-1].close


def test_agent_stores_conditions_and_llm_cannot_skip_them(make_agent, db, risk):
    """Con tendencia bajista en todos los pares, ni el LLM proponiendo 'comprar' logra una entrada."""
    mexc = FakeMexc(risk.symbols, drift=-0.01)
    a = make_agent(model_value=0.05, mexc=mexc, llm=FakeLLM(action="comprar"), use_llm=True, filters=True)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    assert db.orders("live") == []
    d = db.decisions("live", "BTCUSDT", 1)[0]
    cond = json.loads(d["entry_conditions"])
    assert cond["incumplidas"] and d["regime"].startswith("bajista")
    assert d["final_action"] == "mantener" and "condiciones de entrada incumplidas" in d["risk_reason"]


def test_no_short_selling_path_exists():
    """Solo long: vender sin posición se rechaza en el riesgo y en el simulador, y no hay código de cortos."""
    b = paper.PaperBroker(1000.0)
    assert b.sell(100.0).status == "rejected" and b.qty == 0
    for mod in (paper, riskmod):
        src = inspect.getsource(mod).lower()
        assert "short" not in src.replace("sin ventas en corto", "") and "borrow" not in src and "margin" not in src
