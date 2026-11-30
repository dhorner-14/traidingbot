"""WP-9: agente con clasificador (velas + umbral propio), regla de selección pre-registrada y bootstrap."""
import json
from pathlib import Path

import numpy as np
import pytest

from app.classifier import ClassifierModel, ProbLookupModel, select_model
from app.dataset import day, feature_names
from app.stats import block_bootstrap_indices, bootstrap_se_total, daily_returns_from_equity
from tests.conftest import FakeModel

ROOT = Path(__file__).resolve().parents[2]


class ProbModel:
    """Clasificador falso: devuelve siempre `p` y usa su propio umbral."""

    def __init__(self, p, threshold=0.3):
        self.p, self.threshold, self.seen = p, threshold, None

    def predict_candles(self, candles):
        self.seen = candles
        return self.p

    def info(self):
        return {"symbol": "X", "version": "prob", "type": "clasificador", "variables": 28, "delta_contrato": 0.3}


def test_agent_uses_candles_and_model_threshold(make_agent, db):
    a = make_agent()
    a.models = {s: ProbModel(0.35) for s in a.risk.symbols}       # 0.35 > p_min 0.30 → compra
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert d["delta"] == pytest.approx(0.3) and d["signal"] == "comprar"
    assert hasattr(a.models["BTCUSDT"].seen[-1], "high")           # recibió velas OHLCV, no solo cierres


def test_agent_probability_below_threshold_does_not_buy(make_agent, db):
    a = make_agent()
    a.models = {s: ProbModel(0.25) for s in a.risk.symbols}
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    assert db.decisions("live", "BTCUSDT", 1)[0]["signal"] != "comprar" and db.orders("live") == []


def test_regression_models_keep_symbol_delta(make_agent, db):
    a = make_agent(model_value=0.01)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    assert db.decisions("live", "BTCUSDT", 1)[0]["delta"] == pytest.approx(a.risk.symbol_rules["BTCUSDT"].delta)


def test_prob_lookup_fails_loudly_on_missing_date():
    from app.mexc import Candle
    c = Candle(0, 1, 1, 1, 1, 1, 86_399_999)
    m = ProbLookupModel("X", {day(0): 0.4}, 0.3)
    assert m.predict_candles([c]) == 0.4
    with pytest.raises(KeyError):
        m.predict_candles([Candle(86_400_000, 1, 1, 1, 1, 1, 2 * 86_400_000 - 1)])


def row(name, bm, bse, bva, pnl, pse):
    return {"modelo": name, "brier_medio": bm, "brier_se": bse, "brier_va": bva, "pnl_va": pnl, "pnl_se": pse}


def test_selection_prefers_simplest_within_one_se():
    rows = [row("tasa_base", 0.150, 0.01, 0.130, 0.0, 0.0), row("logistica", 0.142, 0.01, 0.120, 0.5, 0.4),
            row("hgb", 0.138, 0.01, 0.118, 0.8, 0.5), row("lstm", 0.137, 0.01, 0.117, 0.9, 0.6)]
    s = select_model(rows)
    assert s["elegido"] == "logistica" and s["mejor_brier"] == "lstm"


def test_selection_rejects_models_not_better_than_base_rate():
    rows = [row("tasa_base", 0.15, 0.01, 0.120, 0.0, 0.0), row("hgb", 0.14, 0.01, 0.125, 3.0, 0.5)]
    s = select_model(rows)
    assert s["elegido"] is None and "no hay señal" in s["motivo"]


def test_selection_requires_pnl_within_one_se():
    rows = [row("tasa_base", 0.15, 0.01, 0.13, 0.0, 0.0), row("logistica", 0.14, 0.01, 0.12, -2.0, 0.3),
            row("hgb", 0.14, 0.01, 0.12, 1.0, 0.5)]
    assert select_model(rows)["elegido"] == "hgb"


def test_block_bootstrap():
    rng = np.random.default_rng(0)
    idx = block_bootstrap_indices(25, 10, rng)
    assert len(idx) == 25 and idx.min() >= 0 and idx.max() < 25
    runs = np.split(idx[:20], 2)
    assert all((np.diff(r) == 1).all() for r in runs)                # bloques contiguos
    assert bootstrap_se_total(np.zeros(50)) == 0.0
    assert bootstrap_se_total(rng.normal(0, 0.01, 300)) > 0
    np.testing.assert_allclose(daily_returns_from_equity([100, 110, 99]), [0.1, -0.1])


def test_exported_classifier_reproduces_dataset_probabilities():
    """El modelo exportado (si existe) calcula sus variables con las velas y coincide con las del conjunto de datos."""
    import pickle
    d = ROOT / "models" / "clasificador" / "wp9"
    if not (d / "model.pkl").exists():
        pytest.skip("sin modelo exportado")
    contract = json.loads((d / "contract.json").read_text(encoding="utf-8"))
    assert contract["variables"] == feature_names()
    import hashlib
    assert hashlib.sha256((d / "model.pkl").read_bytes()).hexdigest() == contract["sha256"]
    from app.backtest import _read_clean_csv, iso_to_ms
    pipe = pickle.loads((d / "model.pkl").read_bytes())
    cs = _read_clean_csv(ROOT / "data" / "processed" / "BTCUSDT_1d_limpio.csv", until_ms=iso_to_ms("2025-03-01"))
    m = ClassifierModel("BTCUSDT", pipe, contract["variables"], 0.3, contract["modelo"])
    import pandas as pd
    ds = pd.read_csv(ROOT / "data" / "processed" / "BTCUSDT_dataset_v2.csv")
    x = ds[ds.fecha_emision.astype(str) == day(cs[-1].open_time)][feature_names()].to_numpy()
    ref = float(pipe.predict_proba(x)[0, 1])
    assert m.predict_candles(cs[-160:]) == pytest.approx(ref, abs=0.01)   # ventana de 160 velas vs historia completa
