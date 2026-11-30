"""WP-4: plan de entrada (SL/TP/tamaño/invalidación), bracket/OCO, parciales, vencimiento y prioridad de salidas."""
from dataclasses import replace

import pytest

from app import execution as X
from app.config import SymbolRule, StrategyConfig
from app.costs import CostModel
from app.mexc import Candle
from app.paper import PaperBroker
from tests.conftest import make_candles

DAY = X.DAY_MS
CFG = StrategyConfig()
RULE = SymbolRule(qty_step=0.001, min_notional=5, delta=0.001, price_tick=0.01)
COSTS = CostModel(0.001, 0.001, 2, 5)
T0 = 1_790_000_000_000


def bar(o, h, l, c, v=1_000_000.0, k=1):
    ot = T0 + k * DAY
    return Candle(ot, o, h, l, c, v, ot + DAY - 1)


def opened(sl=90.0, tp=120.0, qty=10.0, entry_time=T0):
    """Posición abierta con su bracket, como la deja una entrada de mercado."""
    b = PaperBroker(0.0, qty=qty, entry_cost=qty * 100.0, qty_step=0.001, min_notional=5, costs=COSTS)
    pos = dict(sl_price=sl, tp_price=tp, entry_time=entry_time, entry_atr=5.0, oco_id="oco", invalidation_price=sl,
               entry_price=100.0)
    orders = X.make_bracket("replay", "X", "e1", "oco", qty, sl, tp, T0)
    return pos, orders, b


def statuses(orders):
    return {o["kind"]: o["status"] for o in orders}


# ------------------------------------------------------------------ plan de entrada
def test_plan_has_sl_tp_size_risk_and_invalidation_before_entry():
    cs = make_candles(60)
    plan, why = X.plan_entry(cs, cs[-1].close, 10_000.0, CFG, RULE, COSTS, T0)
    assert why == "" and plan is not None
    assert plan.sl_price < plan.entry_price < plan.tp_price
    assert plan.size_notional == 10_000.0 and plan.risk_amount > 0 and plan.rr_net >= CFG.min_rr_net
    assert plan.invalidation_price == plan.sl_price and "cierre diario" in plan.invalidation_rule
    # riesgo = monto × (distancia al SL + costo de ida y vuelta)
    c = COSTS.round_trip_pct("market", "market")
    assert plan.risk_amount == pytest.approx(10_000 * ((plan.entry_price - plan.sl_price) / plan.entry_price + c))


def test_levels_are_rounded_to_tick():
    cs = make_candles(60)
    rule = replace(RULE, price_tick=0.5)
    plan, _ = X.plan_entry(cs, 101.2345, 1000.0, replace(CFG, entry_order_type="limit"), rule, COSTS, T0)
    for v in (plan.sl_price, plan.tp_price, plan.entry_price):
        assert abs(v / 0.5 - round(v / 0.5)) < 1e-9
    assert X.round_down(1.23456, 0.0001) == 1.2345 and X.round_up(1.23451, 0.0001) == 1.2346


def test_rejects_when_net_rr_below_one():
    cs = make_candles(60)
    plan, why = X.plan_entry(cs, cs[-1].close, 1000.0, replace(CFG, tp_atr_mult=1.0, sl_atr_mult=1.5), RULE, COSTS, T0)
    assert plan is None and "RR neto insuficiente" in why


def test_swing_stop_uses_recent_lows():
    cs = make_candles(60)
    plan, _ = X.plan_entry(cs, cs[-1].close, 1000.0, replace(CFG, sl_mode="swing", tp_atr_mult=6.0), RULE, COSTS, T0)
    assert plan.sl_price == X.round_down(min(c.low for c in cs[-10:]) - 0.01, 0.01)


# ------------------------------------------------------------------ salidas
def test_stop_loss_hit_cancels_take_profit_oco():
    pos, orders, b = opened()
    out = X.on_bar(pos, orders, bar(95, 97, 89, 92), b, CFG, T0 + DAY)
    assert out.exit_reason == "stop_loss" and b.qty == 0
    assert statuses(orders) == {"stop_loss": "filled", "take_profit": "canceled"}
    assert out.fills[0][0].price == pytest.approx(90 * (1 - 0.0007))        # stop → mercado: spread + desliz.
    assert pos["sl_price"] is None                                           # posición limpia


def test_take_profit_hit_is_maker_at_limit():
    pos, orders, b = opened()
    out = X.on_bar(pos, orders, bar(110, 125, 108, 121), b, CFG, T0 + DAY)
    assert out.exit_reason == "take_profit" and out.fills[0][0].price == pytest.approx(120.0)
    assert out.fills[0][0].fee_type == "maker"
    assert statuses(orders) == {"stop_loss": "canceled", "take_profit": "filled"}


def test_both_touched_in_same_bar_stop_wins():
    pos, orders, b = opened()
    out = X.on_bar(pos, orders, bar(100, 130, 85, 110), b, CFG, T0 + DAY)
    assert out.exit_reason == "stop_loss"


def test_gap_through_stop_fills_at_open():
    pos, orders, b = opened()
    out = X.on_bar(pos, orders, bar(80, 82, 78, 81), b, CFG, T0 + DAY)
    assert out.exit_reason == "stop_loss" and out.fills[0][0].price == pytest.approx(80 * (1 - 0.0007))


def test_ticker_check_exits_between_candles():
    pos, orders, b = opened()
    assert X.on_price(pos, orders, 95.0, b, T0).exit_reason is None
    out = X.on_price(pos, orders, 121.0, b, T0)
    assert out.exit_reason == "take_profit" and out.fills[0][0].price == pytest.approx(120.0)


def test_time_exit_due_after_max_hold_days():
    pos, _, _ = opened(entry_time=T0)
    assert not X.time_exit_due(pos, T0 + (CFG.max_hold_days - 1) * DAY, CFG)
    assert X.time_exit_due(pos, T0 + CFG.max_hold_days * DAY, CFG)


def test_exit_priority_order_is_documented():
    assert X.EXIT_PRIORITY == ("riesgo", "stop_loss", "take_profit", "senal_contraria", "tiempo")


# ------------------------------------------------------------------ entradas límite
def pending_entry(qty=10.0, limit=99.0, sl=90.0, tp=120.0, expires=T0 + 2 * DAY):
    return X.new_order("replay", "X", "e1", "entry", "limit", "buy", qty, T0, limit_price=limit, expires_at=expires,
                       oco_id="oco", invalidation_price=sl, invalidation_rule="r", sl_price=sl, tp_price=tp, atr=5.0)


def fresh():
    return PaperBroker(5_000.0, qty_step=0.001, min_notional=5, costs=COSTS), {k: None for k in X.POSITION_FIELDS}


def test_limit_fills_and_creates_bracket():
    b, pos = fresh()
    orders = [pending_entry()]
    out = X.on_bar(pos, orders, bar(101, 103, 98.5, 102), b, CFG, T0 + DAY)
    assert out.entry_filled and b.qty == pytest.approx(10.0) and out.fills[0][0].fee_type == "maker"
    assert orders[0]["status"] == "filled" and pos["sl_price"] == 90.0
    assert {o["kind"] for o in orders} == {"entry", "stop_loss", "take_profit"}


def test_limit_expired_is_marked_expired():
    b, pos = fresh()
    orders = [pending_entry(expires=T0 + DAY)]                      # vence antes del cierre de la vela k=1
    X.on_bar(pos, orders, bar(101, 103, 98.5, 102), b, CFG, T0 + DAY)
    assert orders[0]["status"] == "expired" and b.qty == 0


def test_pending_entry_invalidated_by_close_below_level():
    b, pos = fresh()
    orders = [pending_entry(limit=95.0, sl=99.5)]                  # el límite no se toca y el cierre perfora 99.5
    X.on_bar(pos, orders, bar(101, 102, 99.0, 99.2), b, CFG, T0 + DAY)
    assert orders[0]["status"] == "canceled" and "invalidada" in orders[0]["reason"]


def test_partial_fill_over_two_bars_with_participation_cap():
    b, pos = fresh()
    orders = [pending_entry(qty=10.0, expires=T0 + 4 * DAY)]       # sigue viva durante las dos velas
    X.on_bar(pos, orders, bar(101, 103, 98.5, 102, v=60.0, k=1), b, CFG, T0 + DAY)      # 10 % de 60 = 6
    assert orders[0]["status"] == "partial" and b.qty == pytest.approx(6.0)
    sl = next(o for o in orders if o["kind"] == "stop_loss")
    assert sl["qty"] == pytest.approx(6.0)
    X.on_bar(pos, orders, bar(100, 101, 98.0, 100, v=60.0, k=2), b, CFG, T0 + 2 * DAY - 1)
    assert orders[0]["status"] == "filled" and b.qty == pytest.approx(10.0)
    assert sl["qty"] == pytest.approx(10.0)                         # el bracket sigue a la posición
    assert b.avg_entry_price == pytest.approx(b.entry_cost / 10.0)


def test_entry_fill_and_stop_in_same_bar_is_conservative():
    b, pos = fresh()
    orders = [pending_entry()]
    out = X.on_bar(pos, orders, bar(101, 103, 88, 95), b, CFG, T0 + DAY)                 # toca 99 y luego 88 < SL
    assert out.exit_reason == "stop_loss" and b.qty == 0


def test_cancel_pending_entries():
    orders = [pending_entry()]
    out = X.cancel_pending_entries(orders, "señal contraria", T0)
    assert orders[0]["status"] == "canceled" and "e1" in out.changed


# ------------------------------------------------------------------ integración con el agente
def test_agent_never_creates_entry_without_full_plan(make_agent, db):
    a = make_agent(model_value=0.05)
    a.replay(steps=15, use_llm=False)
    entries = [o for o in db.paper_orders("replay", None, 1000) if o["kind"] == "entry"]
    assert entries
    for e in entries:
        assert e["sl_price"] and e["tp_price"] and e["invalidation_rule"] and e["decision_id"]
        d = next(x for x in db.decisions("replay", e["symbol"], 1000) if x["id"] == e["decision_id"])
        assert d["sl_price"] == e["sl_price"] and d["size_notional"] > 0 and d["risk_amount"] > 0
        assert d["rr_net"] >= 1.0 and d["invalidation_rule"]


def test_agent_limit_entries_flow(make_agent, db):
    from app.config import load_strategy
    a = make_agent(model_value=0.05)
    a.strategy = replace(load_strategy(), entry_order_type="limit")
    a.replay(steps=15, use_llm=False)
    entries = [o for o in db.paper_orders("replay", None, 1000) if o["kind"] == "entry"]
    assert entries and all(e["type"] == "limit" for e in entries)
    assert {e["status"] for e in entries} <= {"pending", "partial", "filled", "expired", "canceled"}
    fills = [o for o in db.orders("replay", None, 1000) if o["side"] == "buy" and o["status"] == "executed"]
    assert all(f["fee_type"] == "maker" for f in fills)


def test_liquidation_cancels_brackets(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    assert db.open_paper_orders("live", "BTCUSDT")
    a.liquidate("live", prices={s: 100.0 for s in a.risk.symbols})
    assert db.open_paper_orders("live") == [] and all(v["qty"] == 0 for v in db.all_sleeves("live").values())


def test_legacy_position_without_stop_gets_protected(make_agent, db):
    """Una posición abierta antes del WP-4 (sin SL/TP) recibe un bracket en la siguiente vela."""
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    last = a.mexc.data["BTCUSDT"][-1].close
    db.save_sleeve("live", "BTCUSDT", dict(cash=0.0, qty=10.0, entry_cost=10.0 * last, last_equity=10 * last,
                                           last_price=last))
    a.run_live_cycle()
    s = db.get_sleeve("live", "BTCUSDT")
    kinds = {o["kind"] for o in db.open_paper_orders("live", "BTCUSDT")}
    assert s["qty"] == 0 or (s["sl_price"] and s["tp_price"] and kinds == {"stop_loss", "take_profit"})
    assert "legacy_position_protected" in {e["kind"] for e in db.events(50)}


def test_order_created_after_bar_cannot_fill_on_that_bar():
    pos, orders, b = opened()
    late = T0 + 5 * DAY                                             # creado después del cierre de la vela k=1
    for o in orders:
        o["created_at"] = late
    out = X.on_bar(pos, orders, bar(80, 82, 78, 81, k=1), b, CFG, late)
    assert out.exit_reason is None and b.qty == 10.0                # no hay llenado ficticio
