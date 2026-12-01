"""WP-8: limpieza, variables solo con el pasado, etiqueta «TP antes que SL», pliegues con separación y escalador."""
import numpy as np
import pytest

from app import dataset as D
from app import execution as X
from app.config import load_risk, load_strategy
from app.mexc import Candle

DAY = 86_400_000
CFG = load_strategy()
RISK = load_risk()
RULE = RISK.symbol_rules["BTCUSDT"]
COSTS = RISK.costs()


def flat(n, price=100.0, spread=0.01):
    return [Candle(i * DAY, price, price * (1 + spread), price * (1 - spread), price, 1e6, i * DAY + DAY - 1)
            for i in range(n)]


def bar(i, o, h, l_, c):
    return Candle(i * DAY, o, h, l_, c, 1e6, i * DAY + DAY - 1)


def plan_for(cs, t):
    from dataclasses import replace
    return X.plan_entry(cs[max(0, t + 1 - D.LABEL_HISTORY): t + 1], cs[t + 1].open, 1000.0,
                        replace(CFG, entry_order_type="market"), RULE, COSTS, cs[t].close_time + 60_000)[0]


def test_gap_is_max_of_lags_and_horizon():
    assert D.gap_days(20, 10) == 20 and D.gap_days(5, 10) == 10


def test_label_take_profit_first():
    cs = flat(130)
    t = 120
    p = plan_for(cs + [bar(130, 100, 100.5, 99.5, 100)], t)
    cs = cs[:t + 1] + [bar(t + 1, 100, 100.5, 99.5, 100), bar(t + 2, 100, p.tp_price + 1, 99.8, p.tp_price)]
    lab = D.label_at(cs, t, CFG, RULE, COSTS)
    assert lab.tp_antes_que_sl == 1 and lab.resultado == "take_profit" and lab.barras == 2 and lab.ret_neto > 0


def test_label_stop_loss_first_and_same_bar_counts_as_sl():
    cs = flat(121)
    p = plan_for(cs + [bar(121, 100, 100.5, 99.5, 100)], 120)
    down = cs + [bar(121, 100, 100.5, p.sl_price - 1, 99)]
    both = cs + [bar(121, 100, p.tp_price + 1, p.sl_price - 1, 100)]
    for series in (down, both):
        lab = D.label_at(series, 120, CFG, RULE, COSTS)
        assert lab.tp_antes_que_sl == 0 and lab.resultado == "stop_loss" and lab.ret_neto < 0


def test_label_time_exit_and_unresolved():
    cs = flat(140)
    lab = D.label_at(cs, 120, CFG, RULE, COSTS)                # nada se toca en 10 velas planas
    assert lab.tp_antes_que_sl == 0 and lab.resultado == "tiempo" and lab.barras == CFG.max_hold_days
    late = D.label_at(cs, 135, CFG, RULE, COSTS)               # faltan velas futuras: sin etiqueta
    assert late.tp_antes_que_sl is None and late.resultado == "sin_resolver"
    assert D.label_at(cs, 139, CFG, RULE, COSTS).y is None


def test_label_uses_the_bot_order_engine(monkeypatch):
    """La etiqueta se resuelve con execution.on_bar (la misma función del bot), no con una copia."""
    calls = []
    real = X.on_bar
    monkeypatch.setattr(X, "on_bar", lambda *a, **k: calls.append(1) or real(*a, **k))
    D.label_at(flat(140), 120, CFG, RULE, COSTS)
    assert len(calls) == CFG.max_hold_days


def test_features_use_only_the_past():
    rng = np.random.default_rng(0)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 200)))
    cs = [bar(i, c, c * 1.01, c * 0.99, c) for i, c in enumerate(closes)]
    names, full = D.feature_matrix(cs)
    assert len(names) == full.shape[1] == 28
    for i in (80, 120, 199):
        _, part = D.feature_matrix(cs[: i + 1])
        np.testing.assert_allclose(part[-1], full[i], rtol=1e-12)
    mutated = cs[:150] + [bar(i, 1.0, 2.0, 0.5, 1.0) for i in range(150, 200)]   # futuro alterado
    _, mut = D.feature_matrix(mutated)
    np.testing.assert_allclose(mut[:150], full[:150], rtol=1e-12)
    assert full[120, names.index("r_t-0")] == pytest.approx(closes[120] / closes[119] - 1)


def test_folds_are_expanding_with_gap_and_no_overlap():
    n = 1612
    em = np.arange(n) * DAY
    folds = D.expanding_folds(n, n_folds=4, gap=20)
    assert len(folds) >= 3
    for prev, f in zip(folds, folds[1:]):
        assert f.train[1] > prev.train[1] and f.train[0] == 0
    for f in folds:
        assert f.purge[1] - f.purge[0] == 20 and f.train[1] == f.purge[0] and f.purge[1] == f.test[0]
        assert D.overlap_violations(em, f.idx("train"), f.idx("test"), 20, 10) == []
    bad = D.Fold("x", (0, 100), (100, 100), (100, 200))       # sin separación: se detecta
    assert D.overlap_violations(em, bad.idx("train"), bad.idx("test"), 20, 10)
    with pytest.raises(ValueError):
        D.expanding_folds(n, n_folds=2)


def test_purge_tail_before_next_set():
    em = np.arange(100) * DAY
    kept = D.purge_tail(em, np.arange(80), 80 * DAY, 20)
    assert kept.max() == 60 and D.overlap_violations(em, kept, np.arange(80, 100), 20, 10) == []


def test_scaler_is_refit_per_fold_with_train_only():
    rng = np.random.default_rng(1)
    Xa = rng.normal(0, 1, (500, 3)) + np.linspace(0, 5, 500)[:, None]   # deriva: cada pliegue tiene otra media
    folds = D.expanding_folds(500, 3, gap=20)
    means = []
    for f in folds:
        sc, xtr, _ = D.fit_scaler_in_fold(Xa, f)
        np.testing.assert_allclose(sc.mean_, Xa[f.idx("train")].mean(axis=0))
        means.append(sc.mean_[0])
        Xb = Xa.copy()
        Xb[f.test[0]:] = 1e6                                              # la prueba no influye en el escalador
        np.testing.assert_allclose(D.fit_scaler_in_fold(Xb, f)[0].mean_, sc.mean_)
    assert means[0] < means[1] < means[2]


def test_cleaning_report_detects_each_problem():
    raw, noise = [], np.random.default_rng(2).normal(0, 0.01, 60)
    for i in range(60):
        p = 100.0 * (1 + noise[i]) * (1.5 if i == 40 else 1.0)                             # 40: atípico
        raw.append({"open_time": i * DAY, "open": p, "high": p * 1.01, "low": p * 0.99, "close": p,
                    "volume": 0.0 if i == 10 else 5.0, "close_time": i * DAY + DAY - 1, "quote_volume": 1.0})
    raw.append(dict(raw[5]))                                              # duplicada
    raw[20] = {**raw[20], "high": raw[20]["open"] * 0.9}                  # OHLC incoherente
    clean = [Candle(r["open_time"], r["open"], r["high"], r["low"], r["close"], r["volume"], r["close_time"])
             for r in raw[:60] if r["open_time"] not in (20 * DAY, 30 * DAY, 59 * DAY)]
    rep = D.cleaning_report("X", raw, clean)
    assert rep["duplicadas"] == 1 and rep["ohlc_incoherente"] == 1 and rep["volumen_cero"] == 1
    assert rep["huecos"] == 2 and rep["dias_faltantes"] == 2 and rep["atipicos"] >= 1
    assert all(k in D.CLEANING_ACTIONS for k in ("duplicadas", "ohlc_incoherente", "huecos", "atipicos"))
