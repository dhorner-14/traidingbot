"""WP-10: contrato v2 (probabilidad calibrada), verificación de hashes antes de pickle.load y p_min del contrato."""
import json
import pickle

import numpy as np
import pytest

from app import model as modelmod
from app.classifier import PlattCalibrator
from app.dataset import feature_names
from app.errors import ModelContractError
from app.model import ForecastModel, load_models, sha256_file
from tests.conftest import make_candles


def build_v2(d, p_min=0.3, **overrides):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    rng = np.random.default_rng(0)
    X = rng.normal(0, 1, (400, 28))
    y = (X[:, 0] + rng.normal(0, 1, 400) > 1).astype(int)
    sc = StandardScaler().fit(X)
    clf = LogisticRegression().fit(sc.transform(X), y)
    cal = PlattCalibrator().fit(clf.predict_proba(sc.transform(X))[:, 1], y)
    d.mkdir(parents=True, exist_ok=True)
    for name, obj in (("model.pkl", clf), ("scaler.pkl", sc), ("calibrator.pkl", cal)):
        (d / name).write_bytes(pickle.dumps(obj))
    contract = {"contract_version": 2, "output": "probability", "label": "tp_before_sl", "horizon_days": 10,
                "variables": feature_names(), "calibrator": "calibrator.pkl", "p_min": p_min, "model_version": "test-v2",
                "model_type": "logistica", "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"],
                "artifacts_sha256": {f: sha256_file(d / f) for f in ("model.pkl", "scaler.pkl", "calibrator.pkl")}}
    contract.update(overrides)
    (d / "features.json").write_text(json.dumps(contract), encoding="utf-8")
    return d


def test_v2_returns_calibrated_probability_in_unit_interval(tmp_path):
    m = ForecastModel("BTCUSDT", build_v2(tmp_path / "clasificador"))
    for seed in range(5):
        p = m.predict_candles(make_candles(200, seed=seed, drift=0.01 * (seed - 2)))
        assert 0.0 <= p <= 1.0
    assert m.info()["type"] == "probabilidad" and m.info()["label"] == "tp_before_sl"
    with pytest.raises(ModelContractError):
        m.predict([c.close for c in make_candles(200)])              # v2 exige velas OHLCV


def test_p_min_comes_from_the_contract(tmp_path):
    assert ForecastModel("BTCUSDT", build_v2(tmp_path / "a", p_min=0.27)).threshold == pytest.approx(0.27)
    assert ForecastModel("BTCUSDT", build_v2(tmp_path / "b", p_min=0.35)).threshold == pytest.approx(0.35)


@pytest.mark.parametrize("artifact", ["model.pkl", "scaler.pkl", "calibrator.pkl"])
def test_tampered_artifact_is_rejected_before_unpickling(tmp_path, monkeypatch, artifact):
    d = build_v2(tmp_path / "c")
    (d / artifact).write_bytes((d / artifact).read_bytes() + b"\x00")
    monkeypatch.setattr(modelmod.pickle, "load", lambda *a, **k: pytest.fail("pickle.load antes de verificar el hash"))
    with pytest.raises(ModelContractError, match="hash"):
        ForecastModel("BTCUSDT", d)


@pytest.mark.parametrize("override", [{"p_min": 1.5}, {"p_min": 0}, {"label": "y"}, {"output": "regression"},
                                      {"variables": feature_names()[:-1]}, {"symbols": ["ETHUSDT"]},
                                      {"artifacts_sha256": {"model.pkl": "x"}}])
def test_invalid_v2_contracts_are_rejected(tmp_path, override):
    with pytest.raises(ModelContractError):
        ForecastModel("BTCUSDT", build_v2(tmp_path / "d", **override))


def test_v2_contract_missing_keys(tmp_path):
    d = build_v2(tmp_path / "e")
    c = json.loads((d / "features.json").read_text(encoding="utf-8"))
    del c["horizon_days"]
    (d / "features.json").write_text(json.dumps(c), encoding="utf-8")
    with pytest.raises(ModelContractError, match="incompleto"):
        ForecastModel("BTCUSDT", d)


def test_load_models_selects_the_model_set(tmp_path):
    build_v2(tmp_path / "clasificador")
    ms = load_models(tmp_path, ["BTCUSDT", "ETHUSDT"], "clasificador")
    assert set(ms) == {"BTCUSDT", "ETHUSDT"} and all(m.is_v2 for m in ms.values())
    with pytest.raises(ModelContractError):
        load_models(tmp_path, ["BTCUSDT"], "otro")


def test_agent_signal_uses_contract_p_min(tmp_path, make_agent, db):
    a = make_agent()
    m = ForecastModel("BTCUSDT", build_v2(tmp_path / "clasificador", p_min=1e-9))   # siempre ≥ p_min
    a.models = {s: m for s in a.risk.symbols}
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert d["delta"] == pytest.approx(1e-9) and 0 <= d["forecast"] <= 1 and d["signal"] == "comprar"


def test_frozen_classifier_loads_and_returns_probability():
    """El modelo congelado del repositorio (si existe) pasa la verificación de hashes y da una probabilidad válida."""
    from pathlib import Path
    from app.backtest import _read_clean_csv, iso_to_ms
    root = Path(__file__).resolve().parents[2]
    d = root / "models" / "clasificador"
    if not (d / "features.json").exists():
        pytest.skip("sin modelo congelado")
    m = ForecastModel("BTCUSDT", d)
    cs = _read_clean_csv(root / "data" / "processed" / "BTCUSDT_1d_limpio.csv", until_ms=iso_to_ms("2025-06-01"))
    p = m.predict_candles(cs[-120:])                       # las mismas 120 velas que pide el agente
    assert 0 <= p <= 1 and m.threshold == json.loads((d / "features.json").read_text(encoding="utf-8"))["p_min"]



@pytest.mark.parametrize("flag", [True, False])
def test_contrary_signal_exit_flag(make_agent, flag):
    """Enmienda 3: con contrary_signal_exit = false, perder la señal no cierra la posición (solo SL/TP/tiempo/riesgo)."""
    a = make_agent(model_value=0.05, contrary_exit=flag)
    cs = a.mexc.data["BTCUSDT"]
    a.process_candle("replay", "BTCUSDT", cs[:-1], cs[-1].open, cs[-2].close_time + 60_000, "model")
    assert a.sleeve("replay", "BTCUSDT")["qty"] > 0
    for m in a.models.values():
        m.value = -0.05                                            # el modelo deja de dar señal
    a.process_candle("replay", "BTCUSDT", cs, cs[-1].close, cs[-1].close_time + 60_000, "model")
    reasons = [o["reason"] for o in a.db.orders("replay", "BTCUSDT") if o["side"] == "sell"]
    assert ("senal_contraria" in reasons) is flag
