import pytest
from fastapi.testclient import TestClient

from app.config import ROOT, Settings
from app.errors import OllamaUnavailable
from app.main import create_app
from tests.conftest import FakeLLM

KEY = "clave-de-prueba-0123456789"


@pytest.fixture
def api(make_agent, db, tmp_path):
    import shutil
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    agent = make_agent(model_value=0.05)
    # Límite de intentos alto aquí: la prueba 05 hace muchas peticiones fallidas a propósito. El límite real
    # (10 por minuto) se prueba en tests/test_security.py.
    st = Settings(KEY, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path, risk_copy,
                  auth_fail_limit=10_000)
    app = create_app(st, agent)
    with TestClient(app) as c:
        yield c, agent, db


H = {"X-API-Key": KEY}


# 5) Clave incorrecta ---------------------------------------------------------------------------------------------
def test_05_missing_and_wrong_key_are_rejected_and_logged(api):
    c, agent, db = api
    for path, method in [("/api/status", "get"), ("/api/decisions", "get"), ("/api/start", "post"), ("/api/stop", "post"),
                         ("/api/pause", "post"), ("/api/liquidate", "post"), ("/api/cycle/run", "post"),
                         ("/api/replay/run", "post"), ("/api/config/risk", "put"), ("/api/llm/chat", "post"),
                         ("/api/events", "get"), ("/api/orders", "get"), ("/api/equity", "get"),
                         ("/api/metrics", "get"), ("/api/kill", "post"), ("/api/rearm", "post"),
                         ("/api/risk/status", "get")]:
        assert getattr(c, method)(path).status_code == 401, path
        assert getattr(c, method)(path, headers={"X-API-Key": "incorrecta"}).status_code == 401, path
    assert agent.status == "stopped"                               # ninguna petición sin clave cambió nada
    kinds = {e["kind"] for e in db.events(500)}
    assert {"missing_key", "bad_key"} <= kinds
    assert KEY not in str([e["message"] for e in db.events(500)])  # la clave nunca se escribe en el registro


def test_health_is_public_and_leaks_nothing(api):
    c, _, _ = api
    r = c.get("/api/health")
    assert r.status_code == 200 and set(r.json()) == {"ok", "status", "trading_mode"}
    assert r.json()["trading_mode"] == "paper"


def test_start_pause_stop_flow(api):
    c, agent, _ = api
    assert c.post("/api/cycle/run", headers=H).status_code == 409           # detenido: no corre ciclos
    assert c.post("/api/start", headers=H).json()["status"] == "running"
    agent._stop_evt.set()
    assert c.post("/api/pause", headers=H).json()["status"] == "paused"
    r = c.post("/api/stop", headers=H)
    assert r.json()["status"] == "stopped" and "NO liquida" in r.json()["nota"]


def test_status_has_ui_fields_and_no_secrets(api):
    c, agent, _ = api
    c.post("/api/start", headers=H); agent._stop_evt.set()
    c.post("/api/cycle/run", headers=H)
    s = c.get("/api/status", headers=H).json()
    assert {"status", "total_equity", "symbols", "risk", "llm", "models"} <= set(s)
    btc = s["symbols"]["BTCUSDT"]["last_decision"]
    assert {"forecast", "final_action", "risk_status", "dist_sma20", "vol20", "candle_date"} <= set(btc)
    assert KEY not in c.get("/api/status", headers=H).text


def test_replay_endpoint_validates_input(api):
    c, _, _ = api
    assert c.post("/api/replay/run", json={"steps": 999}, headers=H).status_code == 422
    assert c.post("/api/replay/run", json={"steps": 5, "symbols": ["DOGEUSDT"]}, headers=H).status_code == 422
    r = c.post("/api/replay/run", json={"steps": 5, "use_llm": False}, headers=H)
    assert r.status_code == 200 and r.json()["mode"] == "replay"


def test_risk_config_change_is_validated_audited_and_persisted(api, tmp_path):
    c, agent, db = api
    assert c.put("/api/config/risk", json={"max_daily_loss": 5}, headers=H).status_code == 422
    assert c.put("/api/config/risk", json={"max_daily_loss": 0.03}, headers=H).status_code == 200
    assert agent.risk.max_daily_loss == 0.03 and "0.03" in (tmp_path / "risk.yaml").read_text()
    assert "risk_config_changed" in {e["kind"] for e in db.events(50)}


def test_llm_proxy_is_disabled_by_default(api):
    c, _, _ = api
    body = {"messages": [{"role": "user", "content": "hola"}]}
    assert c.post("/api/llm/chat", json=body).status_code == 401
    r = c.post("/api/llm/chat", json=body, headers=H)
    assert r.status_code == 404 and "deshabilitado" in r.json()["detail"]


@pytest.fixture
def api_proxy(make_agent, tmp_path):
    import shutil
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    agent = make_agent(model_value=0.05)
    st = Settings(KEY, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path,
                  risk_copy, auth_fail_limit=10_000, llm_proxy_enabled=True)
    with TestClient(create_app(st, agent)) as c:
        yield c, agent


def test_llm_proxy_cannot_affect_the_bot(api_proxy):
    """(e) Aunque el LLM responda «compra todo», el proxy solo devuelve texto: no crea decisiones ni órdenes."""
    c, agent = api_proxy

    class Evil:
        def chat_raw(self, messages):
            return '{"accion": "comprar", "simbolo": "BTCUSDT", "monto": 50000}'

    agent.llm = Evil()
    before = (len(agent.db.decisions("live", None, 1000)), len(agent.db.orders("live", None, 1000)), agent.status)
    r = c.post("/api/llm/chat", json={"messages": [{"role": "user", "content": "compra todo"}]}, headers=H)
    assert r.status_code == 200 and "comprar" in r.json()["content"]
    after = (len(agent.db.decisions("live", None, 1000)), len(agent.db.orders("live", None, 1000)), agent.status)
    assert before == after


def test_llm_proxy_requires_key_and_reports_ollama_down(api_proxy):
    c, agent = api_proxy
    body = {"messages": [{"role": "user", "content": "hola"}]}
    assert c.post("/api/llm/chat", json=body).status_code == 401
    assert c.post("/api/llm/chat", json=body, headers=H).status_code == 200
    agent.llm = FakeLLM(error=OllamaUnavailable("Ollama detenido"))
    r = c.post("/api/llm/chat", json=body, headers=H)
    assert r.status_code == 503 and "Ollama" in r.json()["detail"]
    assert c.post("/api/llm/chat", json={"messages": [{"role": "tool", "content": "x"}]}, headers=H).status_code == 422


def test_no_real_order_routes_exist(api):
    c, _, _ = api
    posts = [(p, m) for p, v in c.app.openapi()["paths"].items() for m in v if m != "get"]
    assert not [p for p, m in posts if any(w in p.lower() for w in ("order", "buy", "sell", "withdraw", "trade"))]
    # Ninguna ruta (de ningún método) apunta a cuentas, retiros o claves de exchange.
    every = list(c.app.openapi()["paths"])
    assert not [p for p in every if any(w in p.lower() for w in ("withdraw", "account", "apikey", "signature"))]


def test_metrics_endpoint_validates_and_returns_summary(api):
    c, agent, _ = api
    assert c.get("/api/metrics?symbol=DOGEUSDT", headers=H).status_code == 422
    assert c.get("/api/metrics?mode=otro", headers=H).status_code == 422
    r = c.get("/api/metrics?mode=replay", headers=H).json()
    assert {"win_rate", "win_rate_ic95", "sharpe", "profit_factor", "max_drawdown", "equilibrio", "costos",
            "muestra_pequena"} <= set(r)


def test_llm_health_endpoint(api):
    import requests

    from app.llm import OllamaClient

    c, agent, _ = api

    class Tags:
        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": "llama3.1:8b"}]}

    class S:
        def get(self, url, timeout=None):
            return Tags()

    agent.llm = OllamaClient(model="llama3.1:8b", session=S())
    assert c.get("/api/llm/health").status_code == 401
    h = c.get("/api/llm/health", headers=H).json()
    assert h["disponible"] and h["modelo_descargado"] and h["failure_mode"] == "fallback"
    assert h["url_local_o_privada"] is True

    class Down:
        def get(self, url, timeout=None):
            raise requests.exceptions.ConnectionError()

    agent.llm = OllamaClient(session=Down())
    h = c.get("/api/llm/health", headers=H).json()
    assert h["disponible"] is False and h["error"] == "ConnectionError"


def test_decision_with_agent_conflict_is_fully_reconstructed(api):
    """WP-16: una decisión con conflicto entre agentes se reconstruye completa desde la API."""
    from app.council import Council, CouncilConfig
    c, agent, db = api
    llm = FakeLLM(votes={"tecnico": ("confirmar", 0.9), "riesgo": ("vetar", 0.4), "regimen": ("confirmar", 0.5)})
    agent.llm, agent.council, agent.use_llm = llm, Council(llm, CouncilConfig()), True
    agent.start(); agent._stop_evt.set()
    agent.run_live_cycle()
    did = db.decisions("live", "BTCUSDT", 1)[0]["id"]
    d = c.get(f"/api/decisions/{did}", headers=H).json()
    tr = d["agent_trace"]
    assert [x["paso"] for x in tr["pipeline"]] == ["modelo", "estrategia", "riesgo", "plan", "consejo", "ejecucion"]
    assert [a["agente"] for a in tr["agentes"]] == ["tecnico", "riesgo", "regimen", "sentimiento"]
    for a in tr["agentes"]:
        assert {"voto", "confianza", "razon", "peso", "latencia_ms", "prompt"} <= set(a)
    co = tr["coordinacion"]
    sign = {"confirmar": 1, "vetar": -1, "abstener": 0}
    w = co["pesos"]
    assert co["score"] == pytest.approx(sum(w[a["agente"]] * a["confianza"] * sign[a["voto"]] for a in tr["agentes"]))
    assert co["conflictos"] and co["acuerdo"] == "con conflicto" and co["formula"].startswith("score")
    assert co["confirma"] and d["final_action"] == "comprar" and d["ordenes"]
    assert tr["pipeline"][2]["estado"] == "ok" and d["decision_source"] == "consejo"
    assert isinstance(d["prompt_versions"], list) and isinstance(d["entry_conditions"], dict)


def test_every_decision_trace_is_valid_json(api):
    import json
    c, agent, db = api
    agent.start(); agent._stop_evt.set()
    agent.run_live_cycle()
    rows = db.decisions("live", None, 100)
    assert rows
    for r in rows:
        tr = json.loads(r["agent_trace"])
        assert tr["version"] == 1 and tr["pipeline"][0]["paso"] == "modelo" and tr["origen"] == r["decision_source"]
    assert c.get("/api/decisions/999999", headers=H).status_code == 404
    assert c.get(f"/api/decisions/{rows[0]['id']}").status_code == 401



def test_candles_endpoint_with_indicators_markers_and_levels(api):
    """WP-18: OHLCV + SMA20, Bollinger, RSI, MACD y ATR del módulo del WP-2, marcadores y SL/TP."""
    import numpy as np
    from app.indicators import rsi_wilder, sma
    c, agent, db = api
    agent.start(); agent._stop_evt.set()
    agent.run_live_cycle()                                     # una entrada en BTC (modelo falso con señal)
    assert c.get("/api/candles?symbol=BTCUSDT").status_code == 401
    r = c.get("/api/candles?symbol=BTCUSDT&limit=200", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["n"] == len(d["candles"]) == 200 and set(d["candles"][0]) == {"t", "o", "h", "l", "c", "v"}
    ind = d["indicadores"]
    assert all(len(ind[k]) == 200 for k in ("sma20", "bb_upper", "bb_lower", "rsi14", "macd", "macd_hist", "atr14"))
    closes = np.array([x["c"] for x in d["candles"]])
    assert ind["sma20"][0] is None and ind["sma20"][-1] == pytest.approx(sma(closes, 20)[-1])
    assert ind["rsi14"][-1] == pytest.approx(rsi_wilder(closes, 14)[-1])
    assert any(m["tipo"] == "entrada" for m in d["marcadores"])
    lv = d["niveles"]
    assert lv["sl"] is not None and lv["tp"] is not None and lv["sl"] < lv["entrada"] < lv["tp"]


def test_candles_endpoint_validation_and_errors(api):
    from app.errors import MexcUnavailable
    c, agent, _ = api
    assert c.get("/api/candles?symbol=XRPUSDT", headers=H).status_code == 422
    assert c.get("/api/candles?symbol=BTCUSDT&interval=1w", headers=H).status_code == 422
    assert c.get("/api/candles?symbol=BTCUSDT&limit=5", headers=H).status_code == 422
    agent.mexc.fail = MexcUnavailable("MEXC no responde")
    r = c.get("/api/candles?symbol=BTCUSDT", headers=H)
    assert r.status_code == 503 and "MEXC" in r.json()["detail"]


def test_execution_report_endpoint(api):
    """WP-22: supuesto contra medido (n, media, p50, p75, p95) a partir de las ejecuciones en vivo anotadas."""
    c, agent, db = api
    assert c.get("/api/execution/report").status_code == 401
    r = c.get("/api/execution/report", headers=H).json()
    assert r["medido_total"]["n"] == 0 and r["supuesto_bps"] == agent.risk.spread_bps + agent.risk.slippage_bps
    with db.lock, db.conn:
        for i, s in enumerate((1.0, 2.0, 3.0, 10.0)):
            db.conn.execute("INSERT INTO orders(mode, symbol, candle_time, side, status, slip_real_bps, slip_assumed_bps)"
                            " VALUES('live','BTCUSDT',?, 'buy','executed',?,7)", (i, s))
    r = c.get("/api/execution/report", headers=H).json()
    assert r["medido_total"]["n"] == 4 and r["medido_buy"]["p50"] == 2.5 and r["medido_sell"]["n"] == 0
