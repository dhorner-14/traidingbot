"""Persistencia SQLite: velas procesadas, decisiones, órdenes Paper, patrimonio, estado y eventos/errores.

La idempotencia se garantiza con la clave primaria (mode, symbol, interval, open_time) de `processed_v2` (WP-24; la
tabla original `processed` se conserva sin uso):
la decisión, la orden, el patrimonio y el estado del símbolo se guardan en UNA transacción junto con esa marca.

Esquema versionado: `MIGRATIONS` es una lista ordenada (versión, sentencias). Al abrir la base se aplican, en una
transacción, las que tengan versión mayor que `PRAGMA user_version`. Solo se permiten `CREATE TABLE/INDEX/TRIGGER`
y `ALTER TABLE ... ADD COLUMN`: nunca se borra información existente.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

# Tablas que pertenecen a un modo (live/replay) y que `reset_mode` puede limpiar. La bitácora NO está aquí.
MODE_TABLES = ["sleeves", "processed", "processed_v2", "decisions", "orders", "equity", "paper_orders", "agent_outcomes",
               "agent_weights"]
SLEEVE_FIELDS = ["cash", "qty", "entry_cost", "last_equity", "last_price", "sl_price", "tp_price", "entry_time",
                 "entry_atr", "oco_id", "invalidation_price", "entry_price"]
PAPER_ORDER_FIELDS = ["order_id", "mode", "symbol", "kind", "type", "side", "status", "qty", "filled_qty",
                      "limit_price", "stop_price", "avg_fill_price", "oco_id", "parent_id", "created_at", "updated_at",
                      "expires_at", "invalidation_price", "invalidation_rule", "sl_price", "tp_price", "atr", "reason",
                      "decision_id"]

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sleeves (
  mode TEXT, symbol TEXT, cash REAL NOT NULL, qty REAL NOT NULL, entry_cost REAL NOT NULL,
  last_equity REAL NOT NULL, last_price REAL NOT NULL, PRIMARY KEY (mode, symbol));
CREATE TABLE IF NOT EXISTS processed (
  mode TEXT, symbol TEXT, open_time INTEGER, ts TEXT NOT NULL, PRIMARY KEY (mode, symbol, open_time));
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, mode TEXT, symbol TEXT, candle_time INTEGER, candle_date TEXT,
  price REAL, forecast REAL, delta REAL, signal TEXT, strategy TEXT, llm_action TEXT, llm_reason TEXT,
  final_action TEXT, risk_status TEXT, risk_reason TEXT, latency_ms REAL, exec_price REAL,
  dist_sma20 REAL, vol20 REAL);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, mode TEXT, symbol TEXT, candle_time INTEGER, side TEXT,
  status TEXT, reason TEXT, qty REAL, price REAL, notional REAL, fee REAL, pnl REAL, cash_after REAL, qty_after REAL);
CREATE TABLE IF NOT EXISTS equity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, mode TEXT, symbol TEXT, candle_time INTEGER,
  cash REAL, qty REAL, price REAL, equity REAL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, component TEXT, kind TEXT, message TEXT, symbol TEXT);
CREATE INDEX IF NOT EXISTS ix_dec ON decisions(mode, symbol, id);
CREATE INDEX IF NOT EXISTS ix_eq ON equity(mode, symbol, id);
"""


def _statements(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]


# (versión, [sentencias]). Agregar siempre al final con una versión nueva; nunca editar una ya publicada.
MIGRATIONS: list[tuple[int, list[str]]] = [
    (1, _statements(SCHEMA_V1)),       # esquema original (IF NOT EXISTS: compatible con bases ya creadas)
    (2, [                              # WP-1: desglose de costos de cada ejecución
        "ALTER TABLE orders ADD COLUMN order_type TEXT",
        "ALTER TABLE orders ADD COLUMN fee_type TEXT",
        "ALTER TABLE orders ADD COLUMN spread_cost REAL",
        "ALTER TABLE orders ADD COLUMN slippage_cost REAL",
    ]),
    (3, [                              # WP-4: órdenes de trabajo, estado de la posición y plan previo a la entrada
        """CREATE TABLE IF NOT EXISTS paper_orders (
             order_id TEXT PRIMARY KEY, mode TEXT NOT NULL, symbol TEXT NOT NULL, kind TEXT NOT NULL,
             type TEXT NOT NULL, side TEXT NOT NULL, status TEXT NOT NULL, qty REAL NOT NULL, filled_qty REAL NOT NULL,
             limit_price REAL, stop_price REAL, avg_fill_price REAL, oco_id TEXT, parent_id TEXT,
             created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, expires_at INTEGER,
             invalidation_price REAL, invalidation_rule TEXT, sl_price REAL, tp_price REAL, atr REAL, reason TEXT,
             decision_id INTEGER)""",
        "CREATE INDEX IF NOT EXISTS ix_po_open ON paper_orders(mode, symbol, status)",
        "ALTER TABLE sleeves ADD COLUMN sl_price REAL",
        "ALTER TABLE sleeves ADD COLUMN tp_price REAL",
        "ALTER TABLE sleeves ADD COLUMN entry_time INTEGER",
        "ALTER TABLE sleeves ADD COLUMN entry_atr REAL",
        "ALTER TABLE sleeves ADD COLUMN oco_id TEXT",
        "ALTER TABLE sleeves ADD COLUMN invalidation_price REAL",
        "ALTER TABLE sleeves ADD COLUMN entry_price REAL",
        "ALTER TABLE decisions ADD COLUMN sl_price REAL",
        "ALTER TABLE decisions ADD COLUMN tp_price REAL",
        "ALTER TABLE decisions ADD COLUMN size_notional REAL",
        "ALTER TABLE decisions ADD COLUMN risk_amount REAL",
        "ALTER TABLE decisions ADD COLUMN rr_net REAL",
        "ALTER TABLE decisions ADD COLUMN invalidation_rule TEXT",
        "ALTER TABLE decisions ADD COLUMN entry_order_type TEXT",
        "ALTER TABLE decisions ADD COLUMN exit_reason TEXT",
        "ALTER TABLE orders ADD COLUMN paper_order_id TEXT",
    ]),
    (4, [                              # WP-5: método y detalle del tamaño de cada entrada
        "ALTER TABLE decisions ADD COLUMN sizing_method TEXT",
        "ALTER TABLE decisions ADD COLUMN sizing_detail TEXT",
    ]),
    (5, [                              # WP-7: condiciones de entrada y régimen de cada decisión
        "ALTER TABLE decisions ADD COLUMN entry_conditions TEXT",
        "ALTER TABLE decisions ADD COLUMN regime TEXT",
    ]),
    (6, [                              # WP-12: prompts usados en cada decisión (nombre, versión, sha256)
        "ALTER TABLE decisions ADD COLUMN prompt_versions TEXT",
    ]),
    (7, [                              # WP-15: origen de la decisión (reglas | consejo | fallback | abstencion)
        "ALTER TABLE decisions ADD COLUMN decision_source TEXT",
    ]),
    (8, [                              # WP-16: traza completa por agente y recorrido del pipeline
        "ALTER TABLE decisions ADD COLUMN agent_trace TEXT",
    ]),
    (10, [                             # WP-20: bitácora inmutable con hash encadenado
        """CREATE TABLE IF NOT EXISTS audit_log (
             id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, kind TEXT NOT NULL,
             payload_json TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL)""",
        """CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
             BEGIN SELECT RAISE(ABORT, 'audit_log es inmutable: no se permite UPDATE'); END""",
        """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
             BEGIN SELECT RAISE(ABORT, 'audit_log es inmutable: no se permite DELETE'); END""",
    ]),
    (11, [                             # WP-22: deslizamiento medido con el libro (solo Paper en vivo)
        "ALTER TABLE orders ADD COLUMN ref_mid REAL",
        "ALTER TABLE orders ADD COLUMN vwap_fill REAL",
        "ALTER TABLE orders ADD COLUMN slip_real_bps REAL",
        "ALTER TABLE orders ADD COLUMN slip_assumed_bps REAL",
    ]),
    (12, [                             # WP-24: la clave de idempotencia incluye el intervalo
        """CREATE TABLE IF NOT EXISTS processed_v2 (
             mode TEXT, symbol TEXT, interval TEXT NOT NULL DEFAULT '1d', open_time INTEGER, ts TEXT NOT NULL,
             PRIMARY KEY (mode, symbol, interval, open_time))""",
        "INSERT OR IGNORE INTO processed_v2(mode, symbol, interval, open_time, ts) "
        "SELECT mode, symbol, '1d', open_time, ts FROM processed",
    ]),
    (9, [                              # WP-17: resultados del consejo (reales y en sombra) e historial de pesos
        """CREATE TABLE IF NOT EXISTS agent_outcomes (
             id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, mode TEXT NOT NULL, symbol TEXT NOT NULL,
             decision_id INTEGER, candle_time INTEGER, created_ms INTEGER, votes TEXT, shadow INTEGER,
             entry REAL, sl REAL, tp REAL, notional REAL, resolved INTEGER DEFAULT 0, ret REAL, motivo TEXT,
             rewards TEXT, resolved_ts TEXT, applied INTEGER DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS agent_weights (
             id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, mode TEXT NOT NULL, weights TEXT NOT NULL,
             reason TEXT, n_resultados INTEGER, outcome_id INTEGER)""",
        "CREATE INDEX IF NOT EXISTS ix_outcomes ON agent_outcomes(mode, symbol, resolved)",
    ]),
]
MIGRATIONS.sort(key=lambda m: m[0])


GENESIS_HASH = hashlib.sha256(b"bot-trading-paper:audit_log:genesis").hexdigest()


def canonical(obj) -> str:
    """JSON canónico: claves ordenadas, sin espacios, UTF-8. Determinista para el hash de la bitácora."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_jsonable)


def _jsonable(o):
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)


def chain_hash(prev_hash: str, ts: str, kind: str, payload) -> str:
    """hash = sha256(prev_hash ‖ json_canónico({ts, kind, payload}))."""
    return hashlib.sha256((prev_hash + canonical({"ts": ts, "kind": kind, "payload": payload})).encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.migrate()

    # ---- migraciones ----
    @property
    def schema_version(self) -> int:
        with self.lock:
            return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self):
        """Aplica las migraciones pendientes en una sola transacción (todo o nada)."""
        with self.lock:
            current = self.schema_version
            pending = [(v, sql) for v, sql in MIGRATIONS if v > current]
            if not pending:
                return
            if self.conn.in_transaction:
                self.conn.commit()
            # BEGIN explícito: en Python ≥ 3.6 las sentencias DDL no confirman solas, así que todo queda en una
            # transacción y un fallo a mitad deja la base exactamente en la versión anterior.
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for version, statements in pending:
                    for stmt in statements:
                        self.conn.execute(stmt)
                    self.conn.execute(f"PRAGMA user_version = {int(version)}")
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def close(self):
        with self.lock:
            self.conn.close()

    # ---- estado general ----
    def get_state(self, key, default=None):
        with self.lock:
            row = self.conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_state(self, key, value):
        with self.lock, self.conn:
            self.conn.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                              (key, str(value)))

    # ---- sleeves (efectivo y posición por símbolo) ----
    def get_sleeve(self, mode, symbol):
        with self.lock:
            row = self.conn.execute("SELECT * FROM sleeves WHERE mode=? AND symbol=?", (mode, symbol)).fetchone()
        return dict(row) if row else None

    def all_sleeves(self, mode):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM sleeves WHERE mode=?", (mode,)).fetchall()
        return {r["symbol"]: dict(r) for r in rows}

    def save_sleeve(self, mode, symbol, s: dict):
        with self.lock, self.conn:
            self._save_sleeve(mode, symbol, s)

    def _save_sleeve(self, mode, symbol, s):
        cols = SLEEVE_FIELDS
        upd = ", ".join(f"{c}=excluded.{c}" for c in cols)
        self.conn.execute(
            f"INSERT INTO sleeves(mode,symbol,{','.join(cols)}) VALUES(?,?,{','.join('?' * len(cols))}) "
            f"ON CONFLICT(mode,symbol) DO UPDATE SET {upd}",
            (mode, symbol, *[s.get(c) for c in cols]))

    # ---- órdenes de trabajo (WP-4) ----
    def open_paper_orders(self, mode, symbol=None):
        q, p = "SELECT * FROM paper_orders WHERE mode=? AND status IN ('pending','partial','active')", [mode]
        if symbol:
            q += " AND symbol=?"; p.append(symbol)
        return self._query(q + " ORDER BY created_at, order_id", p)

    def paper_orders(self, mode="live", symbol=None, limit=200):
        q, p = "SELECT * FROM paper_orders WHERE mode=?", [mode]
        if symbol:
            q += " AND symbol=?"; p.append(symbol)
        return self._query(q + " ORDER BY updated_at DESC, order_id LIMIT ?", p + [limit])

    @staticmethod
    def upsert_paper_order(conn, order: dict, decision_id: int | None = None):
        o = {c: order.get(c) for c in PAPER_ORDER_FIELDS}
        if decision_id is not None and o["decision_id"] is None:
            o["decision_id"] = decision_id
        cols = PAPER_ORDER_FIELDS
        upd = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in ("order_id", "created_at", "decision_id"))
        conn.execute(f"INSERT INTO paper_orders({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
                     f"ON CONFLICT(order_id) DO UPDATE SET {upd}", [o[c] for c in cols])

    def record_order_changes(self, mode, symbol, changed: list[dict], fills: list[dict], sleeve: dict,
                             equity_row: dict | None, candle_time: int):
        """Cambios fuera del ciclo de vela (revisión por ticker): órdenes + ejecuciones + estado, una transacción."""
        ts = now_iso()
        with self.lock, self.conn:
            for o in changed:
                self.upsert_paper_order(self.conn, o)
            base = {"ts": ts, "mode": mode, "symbol": symbol, "candle_time": candle_time}
            for f in fills:
                self._insert("orders", {**f, **base})
            if equity_row is not None:
                self._insert("equity", {**equity_row, **base})
            self._save_sleeve(mode, symbol, sleeve)
            self.append_audit(self.conn, "ordenes", {**base, "ordenes_trabajo": changed, "ejecuciones": fills})

    # ---- bitácora inmutable (WP-20) ----
    @staticmethod
    def append_audit(conn, kind: str, payload: dict) -> str:
        """Agrega un registro encadenado DENTRO de la transacción en curso. El payload nunca lleva secretos."""
        ts = now_iso()
        row = conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        prev = row[0] if row else GENESIS_HASH
        body = json.loads(canonical(payload))
        h = chain_hash(prev, ts, kind, body)
        conn.execute("INSERT INTO audit_log(ts, kind, payload_json, prev_hash, hash) VALUES(?,?,?,?,?)",
                     (ts, kind, canonical(body), prev, h))
        return h

    def audit_rows(self, from_id: int | None = None, to_id: int | None = None) -> list[dict]:
        q, p = "SELECT * FROM audit_log WHERE 1=1", []
        if from_id is not None:
            q += " AND id >= ?"; p.append(from_id)
        if to_id is not None:
            q += " AND id <= ?"; p.append(to_id)
        return self._query(q + " ORDER BY id", p)

    @staticmethod
    def verify_chain(rows: list[dict], start_prev: str = GENESIS_HASH) -> dict:
        """Recorre la cadena: cada prev_hash debe ser el hash anterior y cada hash debe recalcularse igual."""
        prev = start_prev
        for r in rows:
            payload = r["payload"] if "payload" in r else json.loads(r["payload_json"])
            if r["prev_hash"] != prev:
                return {"ok": False, "primer_id_roto": r["id"], "motivo": "prev_hash no coincide con el registro anterior",
                        "n": len(rows)}
            if chain_hash(prev, r["ts"], r["kind"], payload) != r["hash"]:
                return {"ok": False, "primer_id_roto": r["id"], "motivo": "el hash no coincide con el contenido",
                        "n": len(rows)}
            prev = r["hash"]
        return {"ok": True, "n": len(rows), "ultimo_hash": prev}

    def verify_audit(self) -> dict:
        return self.verify_chain(self.audit_rows())

    # ---- idempotencia ----
    def is_processed(self, mode, symbol, open_time, interval: str = "1d") -> bool:
        with self.lock:
            return self.conn.execute("SELECT 1 FROM processed_v2 WHERE mode=? AND symbol=? AND interval=? AND open_time=?",
                                     (mode, symbol, interval, open_time)).fetchone() is not None

    def _insert(self, table: str, row: dict) -> int:
        cols = list(row)
        cur = self.conn.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                                [row[c] for c in cols])
        return int(cur.lastrowid)

    def record_step(self, mode, symbol, open_time, decision: dict, order: dict | None, equity_row: dict, sleeve: dict,
                    *, orders: list[dict] | None = None,
                    extra: Callable[[sqlite3.Connection, int], None] | None = None,
                    audit: dict | None = None, interval: str = "1d") -> bool:
        """Guarda la vela procesada en UNA transacción. Devuelve False (sin escribir nada) si ya estaba procesada.

        - `order` (compatibilidad) y/o `orders`: ejecuciones a insertar en `orders`.
        - `extra(conn, decision_id)`: operaciones adicionales dentro de la misma transacción (órdenes de trabajo,
          bitácora, etc.). Si lanza una excepción, se revierte todo, incluida la marca de vela procesada.
        """
        ts = now_iso()
        fills = ([order] if order else []) + list(orders or [])
        with self.lock, self.conn:
            cur = self.conn.execute("INSERT OR IGNORE INTO processed_v2(mode,symbol,interval,open_time,ts) "
                                    "VALUES(?,?,?,?,?)", (mode, symbol, interval, open_time, ts))
            if cur.rowcount == 0:
                return False
            base = {"ts": ts, "mode": mode, "symbol": symbol, "candle_time": open_time}
            decision_id = self._insert("decisions", {**decision, **base})
            for f in fills:
                self._insert("orders", {**f, **base})
            self._insert("equity", {**equity_row, **base})
            self._save_sleeve(mode, symbol, sleeve)
            if extra is not None:
                extra(self.conn, decision_id)
            self.append_audit(self.conn, "decision", {"decision_id": decision_id, **base, "decision": decision,
                                                      "ejecuciones": fills, **(audit or {})})
        return True

    def record_manual_order(self, mode, symbol, order: dict, equity_row: dict, sleeve: dict, candle_time: int,
                            *, extra: Callable[[sqlite3.Connection], None] | None = None):
        """Orden fuera del ciclo de velas (liquidación manual explícita): orden + patrimonio + estado, una transacción."""
        ts = now_iso()
        with self.lock, self.conn:
            base = {"ts": ts, "mode": mode, "symbol": symbol, "candle_time": candle_time}
            self._insert("orders", {**order, **base})
            self._insert("equity", {**equity_row, **base})
            self._save_sleeve(mode, symbol, sleeve)
            if extra is not None:
                extra(self.conn)
            self.append_audit(self.conn, "orden_manual", {**base, "ejecucion": order})

    def reset_mode(self, mode):
        """Limpia los datos de un modo (p. ej. antes de un replay). Nunca toca la bitácora ni los eventos."""
        with self.lock, self.conn:
            for t in MODE_TABLES:
                self.conn.execute(f"DELETE FROM {t} WHERE mode=?", (mode,))
            self.conn.execute("INSERT INTO events(ts,level,component,kind,message,symbol) VALUES(?,?,?,?,?,?)",
                              (now_iso(), "info", "db", "reset_mode", f"Datos del modo '{mode}' reiniciados", None))

    # ---- eventos / errores ----
    on_event = None                     # WP-19: callback(evento) para publicarlo por WebSocket

    def log_event(self, level, component, kind, message, symbol=None):
        ts = now_iso()
        with self.lock, self.conn:
            self.conn.execute("INSERT INTO events(ts,level,component,kind,message,symbol) VALUES(?,?,?,?,?,?)",
                              (ts, level, component, kind, str(message)[:500], symbol))
            self.append_audit(self.conn, "evento", {"level": level, "component": component, "kind": kind,
                                                    "message": str(message)[:500], "symbol": symbol})
        if self.on_event is not None:
            try:
                self.on_event({"ts": ts, "level": level, "component": component, "kind": kind,
                               "message": str(message)[:500], "symbol": symbol})
            except Exception:                   # publicar nunca debe romper el registro
                pass

    # ---- consultas ----
    def _query(self, sql, params=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def decisions(self, mode="live", symbol=None, limit=100):
        q, p = "SELECT * FROM decisions WHERE mode=?", [mode]
        if symbol:
            q += " AND symbol=?"; p.append(symbol)
        return self._query(q + " ORDER BY id DESC LIMIT ?", p + [limit])

    def decision(self, decision_id: int) -> dict | None:
        rows = self._query("SELECT * FROM decisions WHERE id=?", [decision_id])
        return rows[0] if rows else None

    def paper_orders_for_decision(self, decision_id: int) -> list[dict]:
        return self._query("SELECT * FROM paper_orders WHERE decision_id=? ORDER BY created_at", [decision_id])

    def orders(self, mode="live", symbol=None, limit=100):
        q, p = "SELECT * FROM orders WHERE mode=?", [mode]
        if symbol:
            q += " AND symbol=?"; p.append(symbol)
        return self._query(q + " ORDER BY id DESC LIMIT ?", p + [limit])

    def equity_series(self, mode="live", symbol=None, limit=500):
        q, p = "SELECT * FROM equity WHERE mode=?", [mode]
        if symbol:
            q += " AND symbol=?"; p.append(symbol)
        rows = self._query(q + " ORDER BY id DESC LIMIT ?", p + [limit])
        return list(reversed(rows))

    def events(self, limit=100):
        return self._query("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
