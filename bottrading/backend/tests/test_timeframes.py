"""WP-24: temporalidades. Velas de 4 h (cierre, hueco, duplicado, vela abierta), idempotencia con intervalo y
gráfico que cambia de temporalidad sin afectar a las decisiones (siempre diarias)."""
from dataclasses import replace

import pytest

from app.config import load_strategy
from app.db import Database
from app.errors import ConfigError, InvalidCandleData
from app.mexc import INTERVAL_MS, MexcClient
from tests.conftest import make_candles
from tests.test_api import H, api  # noqa: F401

H4 = INTERVAL_MS["4h"]
NOW = 1_796_000_000_000


class Resp:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Session:
    def __init__(self, rows):
        self.rows = rows

    def get(self, url, params=None, timeout=None):
        return Resp(self.rows)

    def request(self, method, url, params=None, timeout=None, **kw):
        return Resp(self.rows)


def rows_4h(n, start, skip=None, dup=None):
    out, t = [], start
    for i in range(n):
        if skip is not None and i == skip:
            t += H4
        out.append([t, "100", "101", "99", "100.5", "10", t + H4, "1000"])
        if dup is not None and i == dup:
            out.append(list(out[-1]))
        t += H4
    return out


def client(rows):
    return MexcClient(session=Session(rows), clock=lambda: NOW / 1000, sleep=lambda s: None)


def test_4h_closed_candles_exclude_the_open_one():
    start = NOW - 10 * H4 + H4 // 2              # la última vela abrió hace 2 h: sigue abierta
    cs = client(rows_4h(10, start)).closed_candles("BTCUSDT", limit=20, interval="4h")
    assert len(cs) == 9 and all(c.open_time + H4 <= NOW for c in cs)
    assert cs[-1].close_time == cs[-1].open_time + H4


def test_4h_gap_and_duplicate_are_rejected_not_filled():
    start = NOW - 12 * H4
    with pytest.raises(InvalidCandleData, match="hueco"):
        client(rows_4h(10, start, skip=4)).closed_candles("BTCUSDT", limit=20, interval="4h")
    with pytest.raises(InvalidCandleData, match="duplicadas"):
        client(rows_4h(10, start, dup=3)).closed_candles("BTCUSDT", limit=20, interval="4h")


def test_unsupported_interval_is_rejected():
    with pytest.raises(InvalidCandleData, match="no soportado"):
        client([]).closed_candles("BTCUSDT", interval="1h")       # MEXC no tiene «1h» (usa 60m)


def test_idempotency_key_includes_the_interval(tmp_path):
    db = Database(tmp_path / "x.db")
    row = dict(cash=1.0, qty=0.0, entry_cost=0.0, last_equity=1.0, last_price=1.0)
    eq = dict(cash=1.0, qty=0.0, price=1.0, equity=1.0)
    d = {"candle_date": "x", "final_action": "mantener"}
    assert db.record_step("live", "BTCUSDT", 0, d, None, eq, row, interval="1d")
    assert db.record_step("live", "BTCUSDT", 0, d, None, eq, row, interval="4h")       # otra temporalidad
    assert not db.record_step("live", "BTCUSDT", 0, d, None, eq, row, interval="1d")   # duplicado
    assert db.is_processed("live", "BTCUSDT", 0, "1d") and db.is_processed("live", "BTCUSDT", 0, "4h")


def test_migration_12_keeps_existing_daily_marks(tmp_path):
    path = tmp_path / "old.db"
    db = Database(path)
    with db.conn:
        db.conn.execute("DROP TABLE processed_v2")                 # simula una base anterior a la migración 12
        db.conn.execute("INSERT INTO processed(mode,symbol,open_time,ts) VALUES('live','BTCUSDT',123,'t')")
        db.conn.execute("PRAGMA user_version = 11")
    db.close()
    db2 = Database(path)
    assert db2.schema_version >= 12 and db2.is_processed("live", "BTCUSDT", 123, "1d")


def test_decisions_are_daily_only():
    s = load_strategy()
    assert s.decision_interval == "1d" and set(s.display_intervals) <= set(INTERVAL_MS)
    with pytest.raises(ConfigError, match="diarias"):
        replace(s, decision_interval="4h").validate()
    with pytest.raises(ConfigError):
        replace(s, display_intervals=["1h"]).validate()


def test_chart_interval_changes_without_affecting_decisions(api):
    c, agent, db = api
    base_cls = type(agent.mexc)

    class IntradayMexc(base_cls):
        def closed_candles(self, symbol, limit=60, interval="1d"):
            if interval == "1d":
                return super().closed_candles(symbol, limit)
            return make_candles(limit, last_open=(NOW // H4 - 1) * H4)

    agent.mexc.__class__ = IntradayMexc
    agent.start(); agent._stop_evt.set()
    agent.run_live_cycle()
    before = [(d["id"], d["candle_time"], d["final_action"]) for d in db.decisions("live", None, 100)]
    r4 = c.get("/api/candles?symbol=BTCUSDT&interval=4h&limit=120", headers=H)
    assert r4.status_code == 200 and r4.json()["interval"] == "4h" and len(r4.json()["indicadores"]["vwap"]) == 120
    r1 = c.get("/api/candles?symbol=BTCUSDT&interval=1d", headers=H).json()
    assert r1["indicadores"]["vwap"] == []                          # el VWAP intradía no aplica al diario
    assert c.get("/api/candles?symbol=BTCUSDT&interval=1h", headers=H).status_code == 422
    after = [(d["id"], d["candle_time"], d["final_action"]) for d in db.decisions("live", None, 100)]
    assert before == after                                         # el gráfico no decide ni toca la base


def test_intraday_is_unavailable_in_daily_only_sources(api):
    c, _, _ = api                                                  # FakeMexc solo tiene velas diarias
    r = c.get("/api/candles?symbol=BTCUSDT&interval=4h", headers=H)
    assert r.status_code == 503 and "solo tiene velas diarias" in r.json()["detail"]
