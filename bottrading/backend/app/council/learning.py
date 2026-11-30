"""Registro y resolución de los resultados del consejo, y actualización auditada de pesos (WP-17).

Tablas (migración 9):
- `agent_outcomes`: una fila por entrada candidata consultada al consejo, con sus votos. `shadow = 1` si fue vetada
  (o no se ejecutó): se resuelve simulando SL/TP con las velas siguientes. `shadow = 0`: se resuelve con el PnL real al
  cerrarse la posición. `applied` marca si sus recompensas ya se aplicaron a los pesos.
- `agent_weights`: historial de pesos por modo (el primero es el parejo de config/council.yaml).
"""
from __future__ import annotations

import json

from ..db import now_iso
from . import weights as W


class WeightLearner:
    def __init__(self, db, default_weights: dict, strategy, risk, min_results: int = W.MIN_RESULTS):
        self.db, self.default = db, W.project(default_weights)
        self.strategy, self.risk, self.min_results = strategy, risk, min_results

    # ---------------------------------------------------------------- pesos vigentes
    def current(self, mode: str) -> dict:
        rows = self.db._query("SELECT weights FROM agent_weights WHERE mode=? ORDER BY id DESC LIMIT 1", [mode])
        return json.loads(rows[0]["weights"]) if rows else dict(self.default)

    def history(self, mode: str) -> list[dict]:
        rows = self.db._query("SELECT * FROM agent_weights WHERE mode=? ORDER BY id", [mode])
        return [{**r, "weights": json.loads(r["weights"])} for r in rows]

    # ---------------------------------------------------------------- registro (dentro de la transacción de la vela)
    @staticmethod
    def record(conn, mode, symbol, decision_id, candle_open_ms, created_ms, votes, confirmed_and_opened, plan):
        conn.execute(
            "INSERT INTO agent_outcomes(ts, mode, symbol, decision_id, candle_time, created_ms, votes, shadow, entry, sl,"
            " tp, notional, resolved, applied) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,0)",
            (now_iso(), mode, symbol, decision_id, candle_open_ms, created_ms,
             json.dumps([{k: v[k] for k in ("agente", "voto", "confianza")} for v in votes], ensure_ascii=False),
             0 if confirmed_and_opened else 1, plan.entry_price, plan.sl_price, plan.tp_price, plan.size_notional))

    # ---------------------------------------------------------------- resolución
    def resolve(self, mode: str, symbol: str, candles: list, closed_pnls: list[float]) -> list[dict]:
        """Resuelve las filas pendientes del par: reales con el PnL de la posición cerrada en esta vela; en sombra con
        las velas posteriores a la decisión. Devuelve las filas resueltas."""
        pend = self.db._query("SELECT * FROM agent_outcomes WHERE mode=? AND symbol=? AND resolved=0 ORDER BY id",
                              [mode, symbol])
        done = []
        rule, costs = self.risk.symbol_rules[symbol], self.risk.costs()
        for o in pend:
            if o["shadow"]:
                bars = [c for c in candles if c.open_time > o["candle_time"]]
                ok, ret, why = W.shadow_outcome(o["entry"], o["sl"], o["tp"], bars, self.strategy.max_hold_days,
                                                self.strategy, costs, rule, o["created_ms"])
                if not ok:
                    continue
            else:
                if not closed_pnls:
                    continue
                ret, why = sum(closed_pnls) / o["notional"] if o["notional"] else 0.0, "real"
            won = ret is not None and ret > 0
            r = W.rewards(json.loads(o["votes"]), won)
            with self.db.lock, self.db.conn:
                self.db.conn.execute("UPDATE agent_outcomes SET resolved=1, ret=?, motivo=?, rewards=?, resolved_ts=? "
                                     "WHERE id=?", (ret, why, json.dumps(r), now_iso(), o["id"]))
            done.append({**o, "ret": ret, "motivo": why, "rewards": r})
        if done:
            self.apply(mode)
        return done

    def apply(self, mode: str) -> dict | None:
        """Con ≥ min_results resueltos, aplica en orden las recompensas pendientes. Devuelve los pesos nuevos."""
        n = self.db._query("SELECT COUNT(*) AS n FROM agent_outcomes WHERE mode=? AND resolved=1", [mode])[0]["n"]
        if n < self.min_results:
            return None
        rows = self.db._query("SELECT * FROM agent_outcomes WHERE mode=? AND resolved=1 AND applied=0 ORDER BY id",
                              [mode])
        w = self.current(mode)
        for o in rows:
            w = W.update(w, json.loads(o["rewards"]))
            with self.db.lock, self.db.conn:
                self.db.conn.execute("INSERT INTO agent_weights(ts, mode, weights, reason, n_resultados, outcome_id) "
                                     "VALUES(?,?,?,?,?,?)", (now_iso(), mode, json.dumps(w), "regla multiplicativa "
                                     f"η={W.ETA}, piso {W.W_MIN}, techo {W.W_MAX}", n, o["id"]))
                self.db.conn.execute("UPDATE agent_outcomes SET applied=1 WHERE id=?", (o["id"],))
            self.db.log_event("info", "council", "weights_updated",
                              "pesos: " + ", ".join(f"{k} {v:.3f}" for k, v in w.items()) + f" (resultado #{o['id']})")
        return w if rows else None
