"""WP-0B: bloqueo verificado del endpoint real y endurecimiento de la API."""
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

from app.config import ROOT, Settings, assert_paper_only
from app.errors import ConfigError, RealTradingBlocked
from app.main import create_app
from app.mexc import MexcClient

sys.path.insert(0, str(ROOT / "scripts"))
import scan_secrets  # noqa: E402

KEY = "clave-de-prueba-0123456789"
H = {"X-API-Key": KEY}


class NoNetwork:
    """Sesión que falla si alguien intenta salir a la red: el bloqueo debe ocurrir ANTES."""
    def __init__(self):
        self.calls = 0

    def get(self, *a, **k):
        self.calls += 1
        raise AssertionError("no debió hacerse ninguna solicitud")

    post = put = delete = get


# ------------------------------------------------------------------ cliente de MEXC: lista blanca
@pytest.mark.parametrize("method,path,params", [
    ("POST", "/api/v3/klines", {}),                                  # método distinto de GET
    ("DELETE", "/api/v3/ticker/price", {}),
    ("GET", "/api/v3/order", {"symbol": "BTCUSDT"}),                 # ruta de órdenes
    ("POST", "/api/v3/order", {"symbol": "BTCUSDT", "side": "BUY"}),
    ("GET", "/api/v3/account", {}),                                  # ruta privada
    ("GET", "/api/v1/capital/withdraw/apply", {}),
    ("GET", "/api/v3/klines", {"symbol": "BTCUSDT", "signature": "abc"}),   # ruta pública pero firmada
    ("GET", "/api/v3/ticker/price", {"recvWindow": 5000}),
])
def test_client_blocks_real_trading_before_any_request(method, path, params):
    session, seen = NoNetwork(), []
    c = MexcClient(session=session, on_blocked=seen.append)
    with pytest.raises(RealTradingBlocked):
        c.request(method, path, params)
    assert session.calls == 0 and len(seen) == 1 and "Paper" in seen[0]


def test_client_allows_only_public_reads():
    c = MexcClient(session=NoNetwork())
    for path in ("/api/v3/klines", "/api/v3/ticker/price", "/api/v3/depth", "/api/v3/exchangeInfo"):
        c.guard("GET", path, {"symbol": "BTCUSDT"})                  # no lanza


def test_blocked_attempt_is_logged_as_event(make_agent, db, tmp_path):
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    agent = make_agent()
    agent.mexc = MexcClient(session=NoNetwork())                     # on_blocked lo conecta create_app
    st = Settings(KEY, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path, risk_copy)
    create_app(st, agent)
    with pytest.raises(RealTradingBlocked):
        agent.mexc.request("POST", "/api/v3/order", {"side": "BUY"})
    assert "real_trading_blocked" in {e["kind"] for e in db.events(20)}


# ------------------------------------------------------------------ guardia de arranque
def test_startup_guard_accepts_clean_paper_environment():
    assert_paper_only({"API_KEY": "x" * 20}, "https://api.mexc.com")
    assert_paper_only({"TRADING_MODE": "paper"}, "https://api.mexc.com")


@pytest.mark.parametrize("env,url,fragment", [
    ({"TRADING_MODE": "live"}, "https://api.mexc.com", "TRADING_MODE"),
    ({"MEXC_API_KEY": "k"}, "https://api.mexc.com", "MEXC_API_KEY"),
    ({"MEXC_SECRET_KEY": "s"}, "https://api.mexc.com", "MEXC_SECRET_KEY"),
    ({"MEXC_APISECRET": "s"}, "https://api.mexc.com", "MEXC_APISECRET"),
    ({}, "http://api.mexc.com", "MEXC_BASE_URL"),                     # sin HTTPS
    ({}, "https://contract.mexc.com", "MEXC_BASE_URL"),               # otro host
])
def test_startup_guard_refuses_real_trading_signals(env, url, fragment):
    with pytest.raises(ConfigError) as e:
        assert_paper_only(env, url)
    assert fragment in str(e.value)


# ------------------------------------------------------------------ API: CORS, límite de intentos, cabeceras
@pytest.fixture
def strict_api(make_agent, tmp_path):
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    st = Settings(KEY, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path, risk_copy,
                  auth_fail_limit=3)
    with TestClient(create_app(st, make_agent())) as c:
        yield c


def test_cors_allows_frontend_and_rejects_unknown_origin(strict_api):
    pre = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "X-API-Key"}
    ok = strict_api.options("/api/status", headers={"Origin": "http://localhost:5173", **pre})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = strict_api.options("/api/status", headers={"Origin": "https://malicioso.example", **pre})
    assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers


def test_failed_auth_attempts_are_rate_limited_without_logging_the_key(strict_api, db):
    for _ in range(3):
        assert strict_api.get("/api/status", headers={"X-API-Key": "mala-clave-adivinada"}).status_code == 401
    assert strict_api.get("/api/status", headers={"X-API-Key": "otra-mala"}).status_code == 429
    assert strict_api.get("/api/status", headers=H).status_code == 429          # bloqueo por IP durante la ventana
    logs = str([e["message"] for e in db.events(100)])
    assert "rate_limited" in {e["kind"] for e in db.events(100)}
    assert "mala-clave-adivinada" not in logs and KEY not in logs


def test_security_headers_and_paper_mode_exposed(strict_api):
    r = strict_api.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert strict_api.get("/api/status", headers=H).json()["trading_mode"] == "paper"


# ------------------------------------------------------------------ repositorio y bundle
def test_backend_code_has_no_real_trading_strings():
    files = [p for p in (ROOT / "backend" / "app").rglob("*.py")]
    found = scan_secrets.scan(ROOT, api_key="", files=files)
    assert found == []


def test_secret_scanner_detects_planted_key_and_env_file(tmp_path):
    key = "SECRETO-plantado-0123456789"
    (tmp_path / "frontend" / "dist").mkdir(parents=True)
    (tmp_path / "frontend" / "dist" / "app.js").write_text(f"const k='{key}'", encoding="utf-8")
    (tmp_path / ".env").write_text(f"API_KEY={key}\n", encoding="utf-8")
    (tmp_path / "frontend" / "x.ts").write_text("import.meta.env.VITE_API_KEY", encoding="utf-8")
    found = scan_secrets.scan(tmp_path, files=[tmp_path / ".env", tmp_path / "frontend" / "x.ts"])
    text = " ".join(found)
    assert "archivo sensible" in text and "API_KEY aparece" in text and "VITE_" in text


def test_repository_and_bundle_are_clean():
    assert scan_secrets.scan(ROOT) == []
