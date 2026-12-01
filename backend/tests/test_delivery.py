"""WP-23: `.env.example` completo y sin secretos, y modo demo sin claves que sigue exigiendo la API key."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def _env_vars_read_by_code() -> set[str]:
    names = set()
    for f in (ROOT / "backend" / "app").rglob("*.py"):
        names |= set(re.findall(r'os\.environ\.get\(\s*"([A-Z_][A-Z0-9_]*)"', f.read_text(encoding="utf-8")))
    return names


def test_env_example_lists_every_variable_and_has_no_secrets():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    declared = dict(re.findall(r"^([A-Z_][A-Z0-9_]*)=(.*)$", text, re.M))
    missing = _env_vars_read_by_code() - set(declared)
    assert not missing, f"faltan en .env.example: {sorted(missing)}"
    assert declared["API_KEY"] == ""                              # la clave nunca trae valor
    for name, value in declared.items():
        assert not re.search(r"[A-Za-z0-9_\-]{24,}", value), f"{name} parece contener una clave"
        assert not re.search(r"(?i)secret|password|mx0", value), name
    assert declared["TRADING_MODE"] == "paper"


@pytest.fixture
def demo_app(monkeypatch, tmp_path, capsys):
    from app import config
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)      # no leer el .env real
    for k in ("API_KEY", "DB_PATH", "MEXC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("DEMO_DB_PATH", str(tmp_path / "demo.db"))
    monkeypatch.setenv("PRICE_POLL_SECONDS", "0")

    import requests

    def no_network(*a, **k):
        raise AssertionError("el modo demo no debe usar la red")
    monkeypatch.setattr(requests.Session, "request", no_network)
    monkeypatch.setattr(requests, "get", no_network)
    st = config.load_settings()
    printed = capsys.readouterr().out
    from app.main import create_app
    with TestClient(create_app(st)) as c:
        yield c, st, printed


def test_demo_mode_runs_without_keys_mexc_or_ollama(demo_app):
    c, st, printed = demo_app
    assert st.demo_mode and len(st.api_key) >= 16 and st.api_key in printed      # clave aleatoria mostrada una vez
    assert st.db_path.name == "demo.db"
    assert c.get("/api/status").status_code == 401                                # sigue exigiendo la clave
    H = {"X-API-Key": st.api_key}
    s = c.get("/api/status", headers=H).json()
    assert s["demo_mode"] and s["trading_mode"] == "paper" and "demo" in s["llm"]["model"]
    r = c.post("/api/replay/run", json={"steps": 20, "use_llm": True}, headers=H)
    assert r.status_code == 200 and r.json()["error"] is None and r.json()["steps_done"] == 80
    assert c.get("/api/candles?symbol=BTCUSDT", headers=H).json()["n"] == 200
    assert c.get("/api/llm/health", headers=H).json()["disponible"] is True
    assert c.get("/api/audit/verify", headers=H).json()["ok"]


def test_demo_candles_are_pre_te_and_end_yesterday():
    from app.backtest import iso_to_ms, partition_bounds
    from app.demo import DemoMexc
    from app.mexc import DAY_MS
    te0 = iso_to_ms(partition_bounds(ROOT / "outputs", "BTCUSDT")["TE"][0])
    m = DemoMexc(["BTCUSDT"], ROOT / "data" / "demo", clock=lambda: 1_800_000_000)
    assert m.raw["BTCUSDT"][-1].open_time < te0                                   # muestras anteriores a TE
    last = m.closed_candles("BTCUSDT", 5)[-1]
    today = 1_800_000_000_000 // DAY_MS * DAY_MS
    assert last.open_time == today - DAY_MS and last.close_time < 1_800_000_000_000


def test_empty_optional_paths_fall_back_to_defaults(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("API_KEY", "x" * 24)
    for k in ("MODELS_DIR", "RISK_PATH"):
        monkeypatch.setenv(k, "")                          # como en .env.example
    st = config.load_settings()
    assert st.models_dir == config.ROOT / "models" and st.risk_path == config.ROOT / "config" / "risk.yaml"
