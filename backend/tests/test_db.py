"""WP-0: migraciones del esquema y transacción generalizada de record_step."""
import sqlite3

import pytest

from app import db as dbmod
from app.db import MIGRATIONS, SCHEMA_V1, Database


def _old_database(path):
    """Base creada como lo hacía el código original: esquema v1 sin user_version, con datos."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA_V1)
    conn.execute("INSERT INTO sleeves VALUES('live','BTCUSDT',100.0,0.5,50.0,150.0,100.0)")
    conn.execute("INSERT INTO processed VALUES('live','BTCUSDT',1,'2026-11-01T00:00:00+00:00')")
    conn.execute("INSERT INTO events(ts,level,component,kind,message,symbol) VALUES('t','info','x','y','z',NULL)")
    conn.commit()
    conn.close()


def test_migrates_existing_database_and_keeps_data(tmp_path):
    path = tmp_path / "old.db"
    _old_database(path)
    d = Database(path)
    assert d.schema_version == MIGRATIONS[-1][0]
    assert d.get_sleeve("live", "BTCUSDT")["qty"] == 0.5
    assert d.is_processed("live", "BTCUSDT", 1)
    assert len(d.events()) == 1
    d.close()
    again = Database(path)                       # reabrir no vuelve a aplicar nada
    assert again.schema_version == MIGRATIONS[-1][0] and len(again.events()) == 1
    again.close()


def test_failed_migration_rolls_back_completely(tmp_path, monkeypatch):
    path = tmp_path / "m.db"
    Database(path).close()
    v = MIGRATIONS[-1][0]
    bad = MIGRATIONS + [(v + 1, ["CREATE TABLE nueva(x INTEGER)", "ESTO NO ES SQL"])]
    monkeypatch.setattr(dbmod, "MIGRATIONS", bad)
    with pytest.raises(sqlite3.Error):
        Database(path)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == v
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='nueva'").fetchone() is None
    conn.close()


def _step(d, open_time, **kw):
    decision = dict(candle_date="2026-11-01", price=1.0, forecast=0.0, delta=0.0, signal="x", strategy="model",
                    final_action="mantener", risk_status="ok", risk_reason="")
    eq = dict(cash=1.0, qty=0.0, price=1.0, equity=1.0)
    sl = dict(cash=1.0, qty=0.0, entry_cost=0.0, last_equity=1.0, last_price=1.0)
    return d.record_step("live", "BTCUSDT", open_time, decision, None, eq, sl, **kw)


def test_record_step_accepts_several_orders_and_extra_ops(tmp_path):
    d = Database(tmp_path / "s.db")
    fill = dict(side="buy", status="executed", reason="ok", qty=1.0, price=1.0, notional=1.0, fee=0.0)
    seen = {}
    assert _step(d, 10, orders=[fill, {**fill, "side": "sell"}], extra=lambda conn, did: seen.setdefault("id", did))
    assert len(d.orders("live")) == 2 and seen["id"] == d.decisions("live")[0]["id"]
    assert _step(d, 10) is False                 # idempotente
    d.close()


def test_record_step_extra_failure_rolls_back_everything(tmp_path):
    d = Database(tmp_path / "r.db")

    def boom(conn, did):
        raise RuntimeError("falla dentro de la transacción")

    with pytest.raises(RuntimeError):
        _step(d, 20, extra=boom)
    assert not d.is_processed("live", "BTCUSDT", 20) and d.decisions("live") == []
    d.close()


def test_reset_mode_logs_event_and_keeps_other_mode(tmp_path):
    d = Database(tmp_path / "x.db")
    _step(d, 30)
    d.reset_mode("replay")
    assert d.decisions("live") and any(e["kind"] == "reset_mode" for e in d.events())
    d.close()
