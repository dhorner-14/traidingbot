"""WP-5: tamaño de posición con riesgo fijo y Kelly fraccional."""
import json

import pytest

from app.metrics import wilson_interval
from app.sizing import SizingConfig, kelly_fraction_star, size_position

CFG = SizingConfig()
ENTRY, SL, C = 100.0, 95.0, 0.004            # riesgo por unidad r = 5 % + 0.4 % = 5.4 %
R = (ENTRY - SL) / ENTRY + C


def size(past, **kw):
    args = dict(equity=12_500.0, cash=12_500.0, entry=ENTRY, sl=SL, round_trip_pct=C, past_pnls=past,
                exposure_room=1e9, approved_cap=1e9)
    args.update(kw)
    cfg = kw.pop("cfg", CFG)
    args.pop("cfg", None)
    return size_position(cfg, **args)


def test_fixed_risk_before_kelly_gate():
    res = size([10.0] * 29)                                   # 29 < 30: todavía riesgo fijo
    assert res.method == "riesgo_fijo" and res.n_trades == 29
    assert res.notional == pytest.approx(0.01 * 12_500 / R)  # pierde 1 % del patrimonio si toca el SL
    assert res.notional * R == pytest.approx(125.0)


def test_kelly_numeric_example():
    # 40 operaciones: 24 ganadoras de +200 y 16 perdedoras de −100  →  b = 2
    past = [200.0] * 24 + [-100.0] * 16
    p_inf = wilson_interval(24, 40)[0]
    fstar = p_inf - (1 - p_inf) / 2.0
    big = SizingConfig(kelly_f_max=0.1, max_risk_at_sl_pct=0.1, max_order_notional=1e9)   # sin topes que interfieran
    res = size(past, cfg=big, cash=1e9)
    assert res.method == "kelly" and res.p_inf == pytest.approx(p_inf) and res.b == pytest.approx(2.0)
    assert res.kelly_f_star == pytest.approx(fstar) and fstar > 0
    assert res.risk_fraction == pytest.approx(0.5 * fstar)            # Kelly fraccional ½
    assert res.notional == pytest.approx(0.5 * fstar * 12_500 / R)
    assert kelly_fraction_star(0.6, 2.0) == pytest.approx(0.4)        # f* = 0.6 − 0.4/2


def test_negative_expectancy_blocks_the_trade():
    past = [100.0] * 12 + [-100.0] * 28                               # 30 % de acierto con b = 1
    res = size(past)
    assert res.method == "sin_operacion" and res.notional == 0 and "expectativa negativa" in res.reason


def test_kelly_is_capped_by_f_max():
    past = [300.0] * 35 + [-100.0] * 5
    res = size(past)
    assert res.method == "kelly" and res.risk_fraction == CFG.kelly_f_max


@pytest.mark.parametrize("kw,cap", [
    (dict(cash=500.0), "efectivo"),
    (dict(exposure_room=300.0), "exposicion"),
    (dict(approved_cap=200.0), "aprobado_por_riesgo"),
    (dict(entry=100.0, sl=99.9, round_trip_pct=0.0, cash=1e9), "max_order_notional"),   # SL muy cerca
])
def test_caps_always_apply(kw, cap):
    res = size([], **kw)
    assert res.binding_cap == cap and res.notional <= 12_500


def test_risk_at_sl_never_exceeds_cap():
    res = size([300.0] * 35 + [-100.0] * 5, cfg=SizingConfig(kelly_f_max=0.02, max_risk_at_sl_pct=0.02))
    assert res.notional * R <= 0.02 * 12_500 + 1e-9


def test_invalid_config_rejected():
    from app.errors import ConfigError
    with pytest.raises(ConfigError):
        SizingConfig(kelly_fraction=0.8).validate()                  # Kelly completo o más: prohibido


def test_agent_sizing_uses_only_past_trades(make_agent, db):
    """El tamaño de cada entrada solo ve operaciones cerradas antes de su vela (sin sesgo de futuro)."""
    a = make_agent(model_value=0.05)
    a.replay(steps=25, use_llm=False)
    sells = [o for o in db.orders("replay", None, 10_000) if o["side"] == "sell" and o["status"] == "executed"]
    entries = [d for d in db.decisions("replay", None, 10_000) if d["sizing_detail"]]
    assert entries
    for d in entries:
        detail = json.loads(d["sizing_detail"])
        past = [s for s in sells if s["candle_time"] < d["candle_time"]]
        assert detail["n_trades"] == len(past)
        assert d["sizing_method"] in ("riesgo_fijo", "kelly")
        assert d["risk_amount"] <= 0.02 * a.risk.sleeve_capital * 1.05      # riesgo en el SL acotado
