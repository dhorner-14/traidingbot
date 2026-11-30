"""WP-6: límites de portafolio, bloqueo por símbolo y global, kill switch y rearme."""
import shutil

import pytest
from fastapi.testclient import TestClient

from app.config import ROOT, Settings
from app.main import create_app
from app.risk import RiskContext, evaluate


def ctx(risk, **kw):
    d = dict(symbol="BTCUSDT", action="comprar", running=True, halted=False, data_age_hours=5.0, has_position=False,
             cash=12500.0, total_equity=50000.0, total_exposure=0.0, day_loss=0.0)
    d.update(kw)
    return RiskContext(**d)


@pytest.mark.parametrize("field,value,fragment", [
    ("portfolio_day_loss", 0.031, "pérdida diaria del portafolio"),
    ("daily_drawdown", 0.041, "drawdown diario"),
    ("drawdown", 0.16, "drawdown desde el máximo"),
    ("loss_streak", 3, "pérdidas consecutivas"),
])
def test_each_global_limit_blocks_buys_and_triggers_global_halt(risk, field, value, fragment):
    v = evaluate(risk, ctx(risk, **{field: value}))
    assert v.action == "mantener" and v.status == "bloqueado" and v.trigger_halt and fragment in v.reason
    sell = evaluate(risk, ctx(risk, **{field: value}, action="vender", has_position=True))
    assert sell.action == "vender"                                   # reducir riesgo siempre está permitido


def test_just_below_limits_is_allowed(risk):
    v = evaluate(risk, ctx(risk, portfolio_day_loss=0.029, daily_drawdown=0.039, drawdown=0.149, loss_streak=2))
    assert v.action == "comprar"


def test_symbol_halt_does_not_block_other_symbols(risk):
    assert evaluate(risk, ctx(risk, symbol_halted=True)).action == "mantener"
    assert evaluate(risk, ctx(risk, symbol="ETHUSDT")).action == "comprar"


def test_max_open_positions_limits_new_entries_without_halt(risk):
    v = evaluate(risk, ctx(risk, open_positions=3))
    assert v.action == "mantener" and "posiciones abiertas" in v.reason and not v.trigger_halt


def test_kill_switch_blocks_buys_but_not_sells(risk):
    assert evaluate(risk, ctx(risk, kill_switch=True)).action == "mantener"
    assert evaluate(risk, ctx(risk, kill_switch=True, action="vender", has_position=True)).action == "vender"


# ------------------------------------------------------------------ agente
def test_loss_streak_triggers_global_halt(make_agent, db):
    a = make_agent()
    a._update_streak("live", [-1.0, -2.0])
    assert not a.halted("live")
    a._update_streak("live", [5.0, -1.0, -1.0])                       # la ganancia reinicia la racha
    assert a.loss_streak("live") == 2 and not a.halted("live")
    a._update_streak("live", [-3.0])
    assert a.halted("live") and "racha" in a._flag_info("halted:live")["motivo"]
    assert "limit_reached" in {e["kind"] for e in db.events(20)}


def test_start_does_not_unblock_and_rearm_does(make_agent, db):
    a = make_agent(model_value=0.05)
    a._set_flag("halted:live", True, "prueba")
    a.start(); a._stop_evt.set()
    assert a.halted("live")                                           # Iniciar ya NO desbloquea
    a.run_live_cycle()
    assert all(d["final_action"] != "comprar" for d in db.decisions("live", None, 10))
    a.rearm("live")
    assert not a.halted("live") and a.loss_streak("live") == 0 and "rearm" in {e["kind"] for e in db.events(20)}


def test_kill_switch_cancels_pending_entries_and_keeps_brackets(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()                                               # entradas de mercado: brackets activos
    brackets = {o["order_id"] for o in db.open_paper_orders("live")}
    assert brackets
    from app import execution as X
    pending = X.new_order("live", "ADAUSDT", "live:ADAUSDT:1:entry", "entry", "limit", "buy", 10.0, 1,
                          limit_price=0.1, sl_price=0.09, tp_price=0.2, invalidation_price=0.09)
    with db.lock, db.conn:
        db.upsert_paper_order(db.conn, pending)
    res = a.kill("live")
    assert a.kill_switch_on("live") and res["kill"] and res["entradas_canceladas"] == 1
    po = {o["order_id"]: o for o in db.paper_orders("live", None, 100)}
    assert po["live:ADAUSDT:1:entry"]["status"] == "canceled"
    assert {o["order_id"] for o in db.open_paper_orders("live")} == brackets     # SL/TP siguen activos
    assert "kill_switch" in {e["kind"] for e in db.events(20)}


def test_portfolio_day_loss_ignores_days_with_bot_off(make_agent, db):
    """Un hueco de varios días no se convierte en 'pérdida diaria del portafolio'."""
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    for s in a.risk.symbols:                                          # hace días todo valía el doble
        last = a.mexc.data[s][-1].close
        db.save_sleeve("live", s, dict(cash=0.0, qty=12500 / last, entry_cost=12500.0, last_equity=25000.0,
                                       last_price=last))
    db.set_state("peak_equity:live", repr(4 * 12500.0))
    a.run_live_cycle()
    assert not a.halted("live")


# ------------------------------------------------------------------ API
@pytest.fixture
def client(make_agent, tmp_path):
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    agent = make_agent()
    st = Settings("k" * 20, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path,
                  risk_copy)
    with TestClient(create_app(st, agent)) as c:
        yield c, agent


def test_api_kill_rearm_requires_explicit_confirmation(client):
    c, agent = client
    h = {"X-API-Key": "k" * 20}
    assert c.post("/api/kill", headers=h).json()["kill"]
    st = c.get("/api/risk/status", headers=h).json()
    assert st["kill_switch"]["activo"] and {"perdida_diaria_portafolio", "drawdown_diario", "drawdown_maximo",
                                             "racha_perdidas", "posiciones_abiertas"} <= set(st["limites"])
    assert c.post("/api/rearm", json={"confirm": "si"}, headers=h).status_code == 422
    assert c.post("/api/rearm", json={}, headers=h).status_code == 422
    assert agent.kill_switch_on("live")
    assert c.post("/api/rearm", json={"confirm": "REARMAR"}, headers=h).status_code == 200
    assert not agent.kill_switch_on("live")
