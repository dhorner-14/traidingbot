"""Los nueve escenarios de error exigidos + ciclo, replay y riesgo.
(La prueba 5, clave incorrecta, está en test_api.py.)"""
import time
from dataclasses import replace

from app.agent import Agent
from app.db import Database
from app.errors import InvalidLLMResponse, MexcUnavailable, OllamaUnavailable
from tests.conftest import NOW_MS, FakeLLM, FakeMexc, FakeModel, make_candles


def kinds(db):
    return [e["kind"] for e in db.events(200)]


# 1) API sin respuesta o con límite de solicitudes ---------------------------------------------------------
def test_01_mexc_down_pauses_and_no_orders(make_agent, db):
    mexc = FakeMexc(["BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT"])
    mexc.fail = MexcUnavailable("MEXC no respondió (límite de solicitudes HTTP 429)", rate_limited=True)
    a = make_agent(mexc=mexc)
    a.start(); a._stop_evt.set()
    out = a.run_live_cycle()
    assert a.status == "paused" and "429" in a.pause_reason
    assert db.orders("live") == [] and "dependency_failure" in kinds(db)
    assert list(out)[0] == "BTCUSDT" and len(out) == 1          # se detiene al primer fallo


# 2) Dato atrasado ---------------------------------------------------------------------------------------------
def test_02_stale_data_blocks_decisions(make_agent, db, risk):
    mexc = FakeMexc(risk.symbols, last_open=(NOW_MS // 86_400_000 - 6) * 86_400_000)   # última vela de hace ~6 días
    a = make_agent(mexc=mexc)
    a.start(); a._stop_evt.set()
    out = a.run_live_cycle()
    assert db.decisions("live") == [] and db.orders("live") == []
    assert "stale_data" in kinds(db)
    assert "atrasados" in out["BTCUSDT"]["error"] and "máx." in out["BTCUSDT"]["error"]


# 3) Ollama detenido ---------------------------------------------------------------------------------------------
def test_03_ollama_down_pauses(make_agent, db):
    """Modo `pause` (protocolo del curso): con una entrada candidata y Ollama caído se pausan las decisiones nuevas."""
    from dataclasses import replace
    a = make_agent(llm=FakeLLM(error=OllamaUnavailable("Ollama no respondió; ejecuta `ollama serve`")), use_llm=True)
    a.council.cfg = replace(a.council.cfg, failure_mode="pause")
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    assert a.status == "paused" and "ollama" in a.pause_reason.lower()
    assert db.orders("live") == []


def test_03b_ollama_down_fallback_keeps_running(make_agent, db):
    """Modo `fallback` (por defecto, WP-15): el bot no se pausa; política conservadora = sin entradas nuevas."""
    a = make_agent(llm=FakeLLM(error=OllamaUnavailable("Ollama no respondió; ejecuta `ollama serve`")), use_llm=True)
    assert a.council.cfg.failure_mode == "fallback" and a.council.cfg.fallback_policy == "conservative"
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert a.status == "running" and db.orders("live") == []
    assert d["decision_source"] == "fallback" and "respaldo conservador" in d["risk_reason"]
    assert "llm_unavailable" in kinds(db)


# 4) JSON inválido del LLM ----------------------------------------------------------------------------------------
def test_04_invalid_llm_json_is_rejected_without_trading(make_agent, db):
    a = make_agent(llm=FakeLLM(error=InvalidLLMResponse("El LLM no devolvió JSON válido")), use_llm=True)
    a.start(); a._stop_evt.set()
    out = a.run_live_cycle()
    d = out["BTCUSDT"]
    assert d["final_action"] == "mantener" and d["risk_status"] == "rechazado"
    assert db.orders("live") == [] and "invalid_json" in kinds(db) and a.status == "running"


# 6) Saldo insuficiente --------------------------------------------------------------------------------------------
def test_06_insufficient_balance_is_rejected_and_logged(make_agent, db, risk):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    db.save_sleeve("live", "BTCUSDT", dict(cash=2.0, qty=0.0, entry_cost=0.0, last_equity=2.0, last_price=100.0))
    db.set_state("peak_equity:live", repr(2.0 + 3 * 12_500.0))   # aísla el escenario: sin drawdown previo (WP-6)
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert d["final_action"] == "mantener" and d["risk_status"] == "bloqueado" and "insuficiente" in d["risk_reason"]
    assert db.orders("live", "BTCUSDT") == []


def test_06b_simulator_rejection_is_stored_as_rejected_order(make_agent, db, risk):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    r = risk.symbol_rules["BTCUSDT"]
    risk.symbol_rules["BTCUSDT"] = type(r)(qty_step=1000.0, min_notional=r.min_notional, delta=r.delta)   # paso enorme → qty 0
    a.run_live_cycle()
    o = db.orders("live", "BTCUSDT")
    assert o and o[0]["status"] == "rejected" and "tamaño mínimo" in o[0]["reason"]
    risk.symbol_rules["BTCUSDT"] = r


# 7) Evento duplicado --------------------------------------------------------------------------------------------
def test_07_duplicate_candle_processed_once(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    n_orders, n_dec = len(db.orders("live")), len(db.decisions("live"))
    out = a.run_live_cycle()                                   # la misma vela llega otra vez
    assert all(v.get("skipped") for v in out.values())
    assert len(db.orders("live")) == n_orders and len(db.decisions("live")) == n_dec
    cs = a.mexc.closed_candles("BTCUSDT", 40)
    assert a.process_candle("live", "BTCUSDT", cs, cs[-1].close, NOW_MS)["skipped"] == "duplicado"
    assert "duplicate" in kinds(db)


# 8) Reinicio del backend ------------------------------------------------------------------------------------------
def test_08_restart_recovers_state_without_duplicates(make_agent, tmp_path, risk):
    path = tmp_path / "persist.db"
    db1 = Database(path)
    a1 = make_agent(model_value=0.05, database=db1)
    a1.start(); a1._stop_evt.set()
    a1.run_live_cycle()
    before = db1.all_sleeves("live")
    n_orders = len(db1.orders("live"))
    assert n_orders > 0
    db1.close()

    db2 = Database(path)                                        # "reinicio": nuevo proceso, misma base
    a2 = make_agent(model_value=0.05, database=db2)
    assert a2.status == "paused" and "reiniciado" in a2.pause_reason          # no reanuda solo
    assert db2.all_sleeves("live") == before                                   # efectivo y posición recuperados
    a2.start(); a2._stop_evt.set()
    out = a2.run_live_cycle()
    assert all(v.get("skipped") for v in out.values()) and len(db2.orders("live")) == n_orders
    db2.close()


# 9) Botón de detención --------------------------------------------------------------------------------------------
def test_09_stop_blocks_orders_and_keeps_position(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    held = {s: v["qty"] for s, v in db.all_sleeves("live").items()}
    assert any(q > 0 for q in held.values())
    a.stop()
    out = a.run_live_cycle()
    assert "detenido" in out["skipped"] or "stopped" in out["skipped"]
    assert {s: v["qty"] for s, v in db.all_sleeves("live").items()} == held       # detener NO liquida
    snap = a.snapshot("live")
    assert snap["status"] == "stopped" and any(s["in_position"] for s in snap["symbols"].values())
    a.liquidate("live", prices={s: 100.0 for s in held})                           # liquidar es explícito
    assert all(v["qty"] == 0 for v in db.all_sleeves("live").values())


# ---------------------------------------------------------------------------- ciclo y reglas
def test_full_cycle_with_llm_records_everything(make_agent, db):
    llm = FakeLLM()
    a = make_agent(model_value=0.05, llm=llm, use_llm=True)
    a.start(); a._stop_evt.set()
    out = a.run_live_cycle()
    # WP-14: el consejo se consulta solo con entradas candidatas aprobadas por el riesgo. Las 3 primeras pasan
    # (3 agentes LLM cada una; el de sentimiento se abstiene sin fuente) y la 4.ª la bloquea el máximo de 3
    # posiciones abiertas ANTES de llegar al LLM.
    assert llm.calls == 3 * 3 and all("final_action" in v for v in out.values())
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert d["strategy"] == "llm" and d["llm_action"] == "confirmar" and d["latency_ms"] is not None
    assert d["final_action"] == "comprar" and db.equity_series("live", "BTCUSDT")
    blocked = db.decisions("live", "ADAUSDT", 1)[0]
    assert blocked["llm_action"] is None and blocked["final_action"] == "mantener"


def test_exposure_limit_holds_across_symbols(make_agent, db, risk):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    snap = a.snapshot("live")
    invested = sum(s["qty"] * s["last_price"] for s in snap["symbols"].values())
    assert invested <= risk.max_total_exposure * snap["total_equity"] + 1e-6


def _crash_last_candle(mexc, symbol, factor=0.5):
    cs = mexc.data[symbol]
    cs[-1] = replace(cs[-1], close=cs[-2].close * factor, low=cs[-2].close * factor * 0.99)


def test_daily_loss_halts_new_orders(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    _crash_last_candle(a.mexc, "BTCUSDT")                      # la vela cae 50 % → límite 5 %
    last = a.mexc.data["BTCUSDT"][-1].close
    db.save_sleeve("live", "BTCUSDT", dict(cash=0.0, qty=100.0, entry_cost=1.0, last_equity=1.0, last_price=last))
    a.run_live_cycle()                                         # el modelo dice comprar y ya hay posición → mantener
    assert a.halted("live", "BTCUSDT") and "limit_reached" in kinds(db)    # WP-6: bloqueo del símbolo
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert d["risk_status"] == "bloqueado" and db.orders("live", "BTCUSDT") == []


def test_daily_loss_still_allows_selling(make_agent, db):
    """El bloqueo impide comprar, pero no deja la posición atrapada: vender reduce el riesgo."""
    a = make_agent(model_value=-0.05)                          # señal: salir → la regla propone vender
    a.start(); a._stop_evt.set()
    _crash_last_candle(a.mexc, "BTCUSDT")
    last = a.mexc.data["BTCUSDT"][-1].close
    db.save_sleeve("live", "BTCUSDT", dict(cash=0.0, qty=100.0, entry_cost=1.0, last_equity=1.0, last_price=last))
    a.run_live_cycle()
    assert a.halted("live", "BTCUSDT")
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert d["final_action"] == "vender"
    assert db.orders("live", "BTCUSDT")[0]["side"] == "sell" and db.all_sleeves("live")["BTCUSDT"]["qty"] == 0


def test_multi_day_gap_is_not_a_daily_loss(make_agent, db):
    """Si el bot estuvo apagado, la caída de varios días no cuenta como 'pérdida diaria'."""
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    last = a.mexc.data["BTCUSDT"][-1].close
    db.save_sleeve("live", "BTCUSDT", dict(cash=0.0, qty=100.0, entry_cost=1.0,
                                           last_equity=last * 100 * 2, last_price=last))   # hace días valía el doble
    a.run_live_cycle()
    assert not a.halted("live")


def test_idle_poll_updates_market_price(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()                                         # compra en la vela nueva
    before = a.snapshot("live")
    a.mexc.price = lambda s: a.mexc.data[s][-1].close * 1.10   # el mercado sube 10 % sin vela nueva
    out = a.run_live_cycle()
    assert all(v.get("skipped") == "sin vela nueva" for v in out.values())
    after = a.snapshot("live")
    assert after["total_equity"] > before["total_equity"] and after["last_check"]
    assert db.decisions("live", "BTCUSDT", 10).__len__() == 1    # no se tomó otra decisión


def test_restart_after_stop_keeps_loop_alive(make_agent):
    a = make_agent(model_value=0.0)
    a.poll_seconds = 30
    a.start()
    a.stop()
    a.start()                                                  # detener e iniciar enseguida
    time.sleep(0.2)
    assert a.status == "running" and a._thread is not None and a._thread.is_alive()
    a.shutdown()


def test_replay_runs_20_cycles_per_symbol_in_separate_mode(make_agent, db, risk):
    a = make_agent(model_value=0.002)
    res = a.replay(steps=20, use_llm=False)
    assert res["steps_done"] == 20 * len(risk.symbols) and res["error"] is None
    assert len(db.decisions("replay", "BTCUSDT", 100)) == 20
    assert db.decisions("live") == []                          # no se mezcla con la conexión en vivo
    first = db.decisions("replay", "BTCUSDT", 100)[-1]
    cs = a.mexc.data["BTCUSDT"]
    nxt = [c for c in cs if c.open_time > next(c2.open_time for c2 in cs if c2.close == first["price"])][0]
    assert first["exec_price"] == nxt.open                     # señal en el cierre de t → ejecución en la apertura de t+1


def test_models_cannot_see_future(make_agent):
    """El pronóstico del paso k solo recibe cierres hasta la vela k, con la MISMA ventana que el camino en vivo
    (MIN_HISTORY velas; WP-22). Antes la repetición pasaba una ventana creciente."""
    from app.agent import MIN_HISTORY
    seen = []

    class Spy(FakeModel):
        def predict(self, closes):
            seen.append((len(closes), closes[-1]))
            return 0.0

    a = make_agent()
    a.models = {s: Spy() for s in a.risk.symbols}
    steps = 5
    a.replay(steps=steps, use_llm=False)
    cs = a.mexc.data[a.risk.symbols[0]][-(steps + MIN_HISTORY):]
    per_symbol = seen[::len(a.risk.symbols)]
    assert [n for n, _ in per_symbol] == [MIN_HISTORY] * steps
    assert [c for _, c in per_symbol] == [cs[len(cs) - steps + k].close for k in range(steps)]
