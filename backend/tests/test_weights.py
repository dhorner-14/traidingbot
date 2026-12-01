"""WP-17: aprendizaje de pesos auditado (piso, techo, normalización, determinismo, sombra y mínimo de 20)."""
import json
from dataclasses import replace

import pytest

from app.config import load_risk, load_strategy
from app.council import weights as W
from app.council.learning import WeightLearner
from app.db import Database
from app.mexc import Candle
from tests.conftest import FakeLLM

DAY = 86_400_000
EQ = {"tecnico": 0.25, "riesgo": 0.25, "regimen": 0.25, "sentimiento": 0.25}


def bar(i, o, h, l_, c):
    return Candle(i * DAY, o, h, l_, c, 1e6, i * DAY + DAY - 1)


def test_projection_respects_floor_ceiling_and_sum():
    w = W.project({"tecnico": 100.0, "riesgo": 0.0, "regimen": 0.0, "sentimiento": 0.0})
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["tecnico"] == pytest.approx(W.W_MAX) and all(v >= W.W_MIN - 1e-12 for v in w.values())
    w2 = W.project({"a": 1.0, "b": 1.0, "c": 1.0, "d": 1e-9})
    assert w2["d"] == pytest.approx(W.W_MIN) and sum(w2.values()) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        W.project({"a": 1.0})                                  # un agente no puede quedar ≤ 0.60


def test_rewards_follow_the_documented_rule():
    votes = [{"agente": "tecnico", "voto": "confirmar", "confianza": 0.8},
             {"agente": "riesgo", "voto": "vetar", "confianza": 0.5},
             {"agente": "regimen", "voto": "abstener", "confianza": 0.9}]
    assert W.rewards(votes, won=True) == {"tecnico": 0.8, "riesgo": -0.5, "regimen": 0.0}
    assert W.rewards(votes, won=False) == {"tecnico": -0.8, "riesgo": 0.5, "regimen": 0.0}


def test_update_is_multiplicative_normalized_and_deterministic():
    r = {"tecnico": 0.8, "riesgo": -0.5, "regimen": 0.0, "sentimiento": 0.0}
    a, b = W.update(EQ, r), W.update(dict(EQ), dict(r))
    assert a == b and sum(a.values()) == pytest.approx(1.0)
    assert a["tecnico"] > 0.25 > a["riesgo"] and a["regimen"] == pytest.approx(a["sentimiento"])
    import math
    raw = {k: EQ[k] * math.exp(W.ETA * r[k]) for k in EQ}
    assert a["tecnico"] == pytest.approx(raw["tecnico"] / sum(raw.values()))
    w = dict(EQ)
    for _ in range(500):                                       # aciertos sostenidos: tope en 0.60, piso en 0.10
        w = W.update(w, {"tecnico": 1.0, "riesgo": -1.0, "regimen": -1.0, "sentimiento": -1.0})
    assert w["tecnico"] == pytest.approx(W.W_MAX) and min(w.values()) >= W.W_MIN - 1e-12


def test_shadow_outcome_uses_the_order_engine():
    cfg, risk = load_strategy(), load_risk()
    rule, costs = risk.symbol_rules["BTCUSDT"], risk.costs()
    ok, ret, why = W.shadow_outcome(100, 95, 110, [bar(1, 100, 101, 99, 100), bar(2, 101, 111, 100, 110)], 10, cfg,
                                    costs, rule, 0)
    assert ok and why == "take_profit" and ret > 0
    ok, ret, why = W.shadow_outcome(100, 95, 110, [bar(1, 100, 111, 94, 100)], 10, cfg, costs, rule, 0)
    assert ok and why == "stop_loss" and ret < 0                          # misma vela: gana el SL
    assert W.shadow_outcome(100, 95, 110, [bar(1, 100, 101, 99, 100)], 10, cfg, costs, rule, 0)[0] is False
    flat = [bar(i, 100, 101, 99, 100) for i in range(1, 13)]
    ok, ret, why = W.shadow_outcome(100, 95, 110, flat, 10, cfg, costs, rule, 0)
    assert ok and why == "tiempo"


class Plan:
    entry_price, sl_price, tp_price, size_notional = 100.0, 95.0, 110.0, 1000.0


def _learner():
    db = Database(":memory:")
    return db, WeightLearner(db, EQ, load_strategy(), load_risk())


def _record(db, i, confirmed=False):
    votes = [{"agente": "tecnico", "voto": "confirmar", "confianza": 0.9},
             {"agente": "riesgo", "voto": "vetar", "confianza": 0.9},
             {"agente": "regimen", "voto": "abstener", "confianza": 0.5},
             {"agente": "sentimiento", "voto": "abstener", "confianza": 0.0}]
    with db.lock, db.conn:
        WeightLearner.record(db.conn, "replay", "BTCUSDT", i, i * DAY, i * DAY + DAY + 60_000, votes, confirmed, Plan)


def test_no_update_before_twenty_results_then_ordered_updates():
    db, L = _learner()
    winners = [bar(100 + k, 100, 111, 99, 110) for k in range(1, 3)]   # TP: la entrada vetada habría ganado
    for i in range(19):
        _record(db, i)
    L.resolve("replay", "BTCUSDT", [c for c in winners] + [bar(-5, 1, 1, 1, 1)], [])
    assert L.history("replay") == [] and L.current("replay") == W.project(EQ)
    _record(db, 19)
    L.resolve("replay", "BTCUSDT", winners, [])
    h = L.history("replay")
    assert len(h) == 20 and [r["outcome_id"] for r in h] == sorted(r["outcome_id"] for r in h)
    w = L.current("replay")
    assert w["tecnico"] > 0.25 > w["riesgo"]                   # confirmó y ganó / vetó y habría ganado
    assert sum(w.values()) == pytest.approx(1.0) and min(w.values()) >= W.W_MIN - 1e-12
    assert "weights_updated" in {e["kind"] for e in db.events(100)}


def test_real_outcome_resolves_with_closed_position_pnl():
    db, L = _learner()
    _record(db, 1, confirmed=True)
    assert L.resolve("replay", "BTCUSDT", [], []) == []        # sigue abierta
    done = L.resolve("replay", "BTCUSDT", [], [-25.0])
    assert done[0]["motivo"] == "real" and done[0]["ret"] == pytest.approx(-0.025)
    assert done[0]["rewards"]["tecnico"] < 0 and done[0]["rewards"]["riesgo"] > 0


def test_agent_learns_from_vetoes_in_shadow_and_uses_prior_weights(make_agent, db):
    risk_before = load_risk().to_yaml_dict()
    a = make_agent(model_value=0.05, llm=FakeLLM(action="vetar"), use_llm=True)
    a.learner.min_results = 1
    cs = a.mexc.data["BTCUSDT"]
    n = len(cs)
    for k in range(n - 15, n):                                 # 15 velas: vetos que luego se resuelven en sombra
        a.process_candle("replay", "BTCUSDT", cs[:k + 1], cs[k + 1].open if k + 1 < n else cs[k].close,
                         cs[k].close_time + 60_000, "llm")
    rows = db._query("SELECT * FROM agent_outcomes WHERE mode='replay'", [])
    assert rows and all(r["shadow"] == 1 for r in rows) and any(r["resolved"] for r in rows)
    first = json.loads(db.decisions("replay", "BTCUSDT", 100)[-1]["agent_trace"])
    assert first["coordinacion"]["pesos"] == pytest.approx(W.project(EQ))       # pesos vigentes antes de decidir
    assert load_risk().to_yaml_dict() == risk_before                            # los pesos no tocan el riesgo
