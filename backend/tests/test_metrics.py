"""WP-3: métricas con incertidumbre."""
import math

import pytest

from app import metrics as M


def test_wilson_known_value():
    lo, hi = M.wilson_interval(8, 10)
    assert lo == pytest.approx(0.4902, abs=1e-4) and hi == pytest.approx(0.9433, abs=1e-4)
    assert M.wilson_interval(0, 0) is None
    lo, hi = M.wilson_interval(0, 5)
    assert lo == 0.0 and 0 < hi < 1
    with pytest.raises(ValueError):
        M.wilson_interval(6, 5)


def test_win_rate_expectancy_profit_factor_rr():
    pnls = [100.0, -50.0, 30.0, -20.0]
    assert M.win_rate(pnls) == 0.5 and M.win_rate([]) is None
    assert M.expectancy(pnls) == pytest.approx(15.0)
    assert M.profit_factor(pnls) == pytest.approx(130 / 70)
    assert M.profit_factor([10.0, 5.0]) is None                          # sin pérdidas: no definido
    assert M.rr_net(pnls) == pytest.approx(65 / 35)
    assert M.expectancy_r([2.0, -1.0, -1.0, 2.0]) == pytest.approx(0.5)


def test_max_drawdown_and_duration():
    eq = [100, 110, 99, 88, 95, 112, 105]
    d = M.max_drawdown(eq)
    assert d["max_drawdown"] == pytest.approx((110 - 88) / 110)
    assert d["pico_idx"] == 1 and d["valle_idx"] == 3 and d["duracion_velas"] == 4    # se recupera en el índice 5
    d2 = M.max_drawdown([100, 90, 80])                                                # no se recupera
    assert d2["max_drawdown"] == pytest.approx(0.2) and d2["duracion_velas"] == 2
    assert M.max_drawdown([1, 2, 3])["max_drawdown"] == 0.0


def test_sharpe_synthetic():
    r = [0.01, -0.005, 0.02, 0.0, -0.01]
    eq = [100.0]
    for x in r:
        eq.append(eq[-1] * (1 + x))
    mean = sum(r) / len(r)
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1))
    assert M.sharpe(eq) == pytest.approx(mean / sd * math.sqrt(365))
    assert M.sharpe([100.0, 100.0, 100.0]) is None                     # sin variación
    assert M.sharpe([100.0]) is None


def test_summary_flags_small_sample():
    s = M.summary([10.0, -5.0], [100, 105, 100], round_trip_cost_pct=0.002, net_returns=[0.01, -0.005])
    assert s["operaciones"] == 2 and s["muestra_pequena"] and s["win_rate_ic95"] is not None
    assert s["equilibrio"]["acierto_equilibrio"] is not None
    empty = M.summary([], [])
    assert empty["win_rate"] is None and empty["win_rate_ic95"] is None and empty["muestra_pequena"]


def test_api_metrics_match_backtest_formulas(make_agent, db):
    """Los valores del endpoint salen de las mismas funciones que usan los scripts."""
    a = make_agent(model_value=0.05)
    a.replay(steps=10, use_llm=False)
    a.liquidate("replay", prices={s: a.mexc.data[s][-1].close for s in a.risk.symbols})
    perf = a.performance("replay")
    pnls = [o["pnl"] for o in db.orders("replay", None, 1000) if o["side"] == "sell" and o["status"] == "executed"]
    # Desde el WP-4 una operación puede cerrarse por SL, TP, tiempo o liquidación: se cuentan las reales.
    assert perf["operaciones"] == len(pnls) >= 4
    assert perf["win_rate"] == M.win_rate(pnls)
    assert perf["costos"]["total"] > 0 and 0 <= perf["exposicion"] <= 1
    final = sum(s["cash"] for s in db.all_sleeves("replay").values())
    assert perf["rendimiento_total"] == pytest.approx(final / a.risk.initial_capital - 1, abs=1e-9)
    one = a.performance("replay", "BTCUSDT")
    btc = [o for o in db.orders("replay", "BTCUSDT", 1000) if o["side"] == "sell" and o["status"] == "executed"]
    assert one["operaciones"] == len(btc) >= 1 and one["symbol"] == "BTCUSDT"
