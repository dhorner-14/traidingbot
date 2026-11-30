"""WP-20: reconstruye una decisión de punta a punta usando SOLO la bitácora encadenada (`audit_log`).

    .venv\\Scripts\\python scripts/reconstruct_decision.py <decision_id> [--db data/bot.db]

Abre la base en solo lectura y no consulta ninguna otra tabla. Verifica la cadena de hashes hasta el registro,
imprime el recorrido (velas con su hash → variables → probabilidad → condiciones → riesgo → plan → consejo → orden)
y comprueba que cada paso es coherente con el siguiente. Sale con código 1 si algo no cuadra.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.db import Database  # noqa: E402  (solo funciones puras de verificación)


def load_audit(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY id")]
    conn.close()
    return rows


def _j(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def reconstruct(rows: list[dict], decision_id: int) -> tuple[list[str], list[tuple[bool, str]]]:
    rec = next((r for r in rows if r["kind"] == "decision" and json.loads(r["payload_json"]).get("decision_id") == decision_id),
               None)
    if rec is None:
        raise SystemExit(f"La decisión {decision_id} no está en la bitácora (¿anterior a la migración 10?).")
    upto = [r for r in rows if r["id"] <= rec["id"]]
    chain = Database.verify_chain(upto)
    p = json.loads(rec["payload_json"])
    d = p["decision"]
    trace = _j(d.get("agent_trace")) or {}
    cond = _j(d.get("entry_conditions")) or {}
    steps = {s["paso"]: s for s in trace.get("pipeline", [])}
    out, checks = [], []
    add = out.append
    add(f"Decisión {decision_id} · {p['symbol']} · modo {p['mode']} · vela {d.get('candle_date')} · registro #{rec['id']} "
        f"(hash {rec['hash'][:16]}…)")
    v = p.get("velas") or {}
    add(f"1. Velas cerradas usadas: {v.get('n')} (open_time {v.get('desde')} → {v.get('hasta')}), sha256 {str(v.get('sha256'))[:16]}…; "
        f"última [t, o, h, l, c, v] = {v.get('ultima')}")
    m = p.get("modelo") or {}
    add(f"2. Modelo {m.get('type')} {m.get('version')}: salida {d.get('forecast')} vs umbral {d.get('delta')} → señal {d.get('signal')}")
    if p.get("variables"):
        add("   Variables: " + ", ".join(f"{k}={val:.5g}" for k, val in p["variables"].items()))
    add(f"3. Condiciones: cumplidas {cond.get('cumplidas')}; incumplidas {cond.get('incumplidas')}; régimen {d.get('regime')}")
    r = steps.get("riesgo", {})
    add(f"4. Riesgo (veto vinculante): {r.get('estado')} · {r.get('motivo')}")
    if d.get("sl_price") is not None:
        add(f"5. Plan: entrada {d.get('exec_price')} · SL {d.get('sl_price')} · TP {d.get('tp_price')} · monto {d.get('size_notional')} · "
            f"riesgo {d.get('risk_amount')} USDT · RR neto {d.get('rr_net')} · tamaño {d.get('sizing_method')}")
        add(f"   Invalidación: {d.get('invalidation_rule')}")
    else:
        add("5. Plan: no se calculó (no hubo entrada candidata aprobada por el riesgo)")
    co = trace.get("coordinacion")
    if co:
        add(f"6. Consejo ({co.get('acuerdo')}): score {co['score']:.3f}, p_modelo {co.get('p_modelo')}, p_final {co.get('p_final')} → "
            f"{'confirma' if co['confirma'] else 'veta'} ({co['motivo']})")
        for a in trace.get("agentes", []):
            pr = a.get("prompt") or {}
            add(f"   - {a['agente']}: {a['voto']} ({a['confianza']:.2f}, peso {a['peso']:.2f}) prompt v{pr.get('version', '—')} · {a['razon']}")
    else:
        add(f"6. Consejo: no consultado (origen {d.get('decision_source')})")
    fills = p.get("ejecuciones") or []
    work = p.get("ordenes_trabajo") or []
    add(f"7. Resultado: acción final {d.get('final_action')} ({d.get('risk_status')}: {d.get('risk_reason')}); "
        f"ejecuciones {[(f['side'], f['status'], f.get('price')) for f in fills]}; órdenes de trabajo "
        f"{[(o['kind'], o['status']) for o in work]}")

    checks.append((chain["ok"], f"cadena de hashes íntegra hasta el registro #{rec['id']}" if chain["ok"]
                   else f"cadena rota en el registro #{chain.get('primer_id_roto')}: {chain.get('motivo')}"))
    fc, delta, sig = d.get("forecast"), d.get("delta"), d.get("signal")
    if sig != "abstencion" and fc is not None and delta is not None:
        is_prob = (m.get("type") == "probabilidad")
        above = fc >= delta if is_prob else fc > delta
        checks.append((above == (sig == "comprar"), f"señal «{sig}» coherente con salida {fc:.4g} vs umbral {delta:.4g}"))
    buy_fill = any(f["side"] == "buy" and f["status"] == "executed" for f in fills)
    entry_order = any(o["kind"] == "entry" for o in work)
    if d.get("final_action") == "comprar":
        checks.append((r.get("estado") == "ok", "una compra exige que el riesgo la haya aprobado"))
        sl, tp, e = d.get("sl_price"), d.get("tp_price"), d.get("exec_price")
        checks.append((sl is not None and tp is not None and e is not None and sl < e < tp,
                       "plan completo antes de la orden: SL < entrada < TP"))
        checks.append(((d.get("rr_net") or 0) >= 1.0, "RR neto ≥ 1"))
        checks.append((not cond.get("incumplidas"), "todas las condiciones de entrada se cumplieron"))
        if co:
            checks.append((co["confirma"], "el consejo confirmó la entrada"))
        checks.append((buy_fill or entry_order, "existe la orden de entrada resultante"))
    if co and not co["confirma"]:
        checks.append((not buy_fill, "un veto del consejo no deja ninguna compra"))
    return out, checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("decision_id", type=int)
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "bot.db")
    a = ap.parse_args()
    lines, checks = reconstruct(load_audit(a.db), a.decision_id)
    print("\n".join(lines))
    print("\nComprobaciones:")
    for ok, text in checks:
        print(f"  [{'ok' if ok else 'FALLA'}] {text}")
    sys.exit(0 if all(ok for ok, _ in checks) else 1)


if __name__ == "__main__":
    main()
