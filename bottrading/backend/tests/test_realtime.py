"""WP-19: WebSocket con autenticación en el primer mensaje, canales, latido y fuente de precios por sondeo."""
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import realtime
from app.realtime import Hub, PollingPriceFeed
from tests.test_api import H, KEY, api  # noqa: F401  (fixture)


def _closed_code(ws):
    with pytest.raises(WebSocketDisconnect) as e:
        ws.receive_json()
    return e.value.code


def test_ws_rejects_missing_or_wrong_key(api):
    c, _, db = api
    with c.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "key": "incorrecta"})
        assert _closed_code(ws) == 4401
    with c.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hola"})                       # sin mensaje de autenticación
        assert _closed_code(ws) == 4401
    with c.websocket_connect(f"/ws?key={KEY}") as ws:        # la clave en la URL NO autentica
        ws.send_json({"type": "subscribe"})
        assert _closed_code(ws) == 4401
    kinds = [e["kind"] for e in db.events(50)]
    assert kinds.count("ws_auth_failed") >= 3
    assert all(KEY not in (e["message"] or "") for e in db.events(100))


def test_ws_auth_timeout_closes(api, monkeypatch):
    monkeypatch.setattr(realtime, "AUTH_TIMEOUT_S", 0.2)
    c, _, _ = api
    with c.websocket_connect("/ws") as ws:
        assert _closed_code(ws) == 4401


def test_ws_delivers_channels_after_auth(api):
    c, agent, _ = api
    with c.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "key": KEY})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and set(hello["data"]["channels"]) == set(realtime.CHANNELS)
        assert ws.receive_json()["type"] == "status"
        agent.start(); agent._stop_evt.set()                # set_status → canal status
        agent.run_live_cycle()                               # decisiones, órdenes y eventos
        seen = set()
        for _ in range(60):
            m = ws.receive_json()
            seen.add(m["type"])
            if {"status", "decision", "order"} <= seen:
                break
        assert {"status", "decision", "order"} <= seen
        c.app.state.hub.publish("price", {"BTCUSDT": 1.0})
        for _ in range(100):
            m = ws.receive_json()
            if m["type"] == "price":
                assert m["data"] == {"BTCUSDT": 1.0}
                break
        else:
            pytest.fail("no llegó el canal price")


def test_ws_heartbeat(api, monkeypatch):
    monkeypatch.setattr(realtime, "HEARTBEAT_S", 0.1)
    c, _, _ = api
    with c.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "key": KEY})
        ws.receive_json(); ws.receive_json()
        assert ws.receive_json()["type"] == "ping"


def test_ws_shares_the_failed_auth_limit(make_agent, tmp_path):
    import shutil
    from app.config import ROOT, Settings
    from app.main import create_app
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    st = Settings(KEY, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path,
                  risk_copy, auth_fail_limit=2)
    with TestClient(create_app(st, make_agent())) as c:
        for _ in range(2):
            assert c.get("/api/status", headers={"X-API-Key": "mala"}).status_code == 401
        with c.websocket_connect("/ws") as ws:
            assert _closed_code(ws) == 4429


def test_hub_is_thread_safe_and_bounded():
    import asyncio
    import threading
    hub = Hub()
    loop = asyncio.new_event_loop()
    hub.attach(loop)
    q = hub.subscribe()
    threads = [threading.Thread(target=lambda: [hub.publish("event", {"i": i}) for i in range(150)]) for _ in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    loop.run_until_complete(asyncio.sleep(0.05))
    assert q.qsize() == realtime.QUEUE_MAX                  # 300 mensajes, cola acotada a 200
    with pytest.raises(ValueError):
        hub.publish("ordenes_reales", {})
    loop.close()
    hub.publish("event", {})                                 # loop cerrado: no lanza


def test_polling_price_feed_publishes_and_survives_errors():
    from app.errors import MexcUnavailable
    out, errs = [], []

    class M:
        def price(self, s):
            if s == "ETHUSDT":
                raise MexcUnavailable("caído")
            return 100.0

    feed = PollingPriceFeed(M(), ["BTCUSDT", "ETHUSDT"], lambda ch, d: out.append((ch, d)), 10, on_error=errs.append)
    assert feed.poll_once() == {"BTCUSDT": 100.0}
    assert out == [("price", {"BTCUSDT": 100.0})] and errs
    PollingPriceFeed(M(), [], lambda *a: None, 0).start()   # intervalo 0: apagado, sin hilo
