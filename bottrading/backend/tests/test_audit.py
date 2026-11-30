"""WP-20: bitácora inmutable con hash encadenado, verificable, exportable y suficiente para reconstruir decisiones."""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from app.council import Council, CouncilConfig
from app.db import GENESIS_HASH, Database, chain_hash
from tests.conftest import FakeLLM
from tests.test_api import H, api  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location("reconstruct_decision", ROOT / "scripts" / "reconstruct_decision.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(agent, llm=None):
    if llm is not None:
        agent.llm, agent.council, agent.use_llm = llm, Council(llm, CouncilConfig()), True
    agent.start(); agent._stop_evt.set()
    agent.run_live_cycle()


def test_chain_links_every_record(make_agent, db):
    run(make_agent(model_value=0.05))
    rows = db.audit_rows()
    kinds = {r["kind"] for r in rows}
    assert {"decision", "evento"} <= kinds
    assert rows[0]["prev_hash"] == GENESIS_HASH
    for prev, cur in zip(rows, rows[1:]):
        assert cur["prev_hash"] == prev["hash"]
    for r in rows:
        assert chain_hash(r["prev_hash"], r["ts"], r["kind"], json.loads(r["payload_json"])) == r["hash"]
    assert db.verify_audit()["ok"]


def test_sql_update_and_delete_are_blocked_by_triggers(make_agent, db):
    run(make_agent(model_value=0.05))
    with pytest.raises(sqlite3.DatabaseError, match="inmutable"):
        with db.conn:
            db.conn.execute("UPDATE audit_log SET payload_json='{}' WHERE id=1")
    with pytest.raises(sqlite3.DatabaseError, match="inmutable"):
        with db.conn:
            db.conn.execute("DELETE FROM audit_log WHERE id=1")
    db.reset_mode("live")                                       # la limpieza por modo no toca la bitácora
    assert db.verify_audit()["ok"] and db.audit_rows()


def test_verify_detects_first_tampered_record(make_agent, db):
    run(make_agent(model_value=0.05))
    rows = db.audit_rows()
    target = rows[len(rows) // 2]["id"]
    with db.conn:
        db.conn.execute("DROP TRIGGER audit_log_no_update")
        db.conn.execute("UPDATE audit_log SET payload_json=? WHERE id=?", ('{"alterado":true}', target))
    v = db.verify_audit()
    assert not v["ok"] and v["primer_id_roto"] == target


def test_no_secrets_in_audit(api):
    c, agent, db = api
    from tests.test_api import KEY
    c.get("/api/status", headers={"X-API-Key": "mala"})
    run(agent)
    blob = "\n".join(r["payload_json"] for r in db.audit_rows())
    assert KEY not in blob and "mala" not in blob


def test_api_verify_and_export_rebuild_the_same_hash(api):
    c, agent, db = api
    run(agent)
    assert c.get("/api/audit/verify").status_code == 401
    v = c.get("/api/audit/verify", headers=H).json()
    assert v["ok"] and v["n"] > 0
    lines = c.get("/api/audit/export?format=jsonl", headers=H).text.strip().splitlines()
    recs, footer = [json.loads(x) for x in lines[:-1]], json.loads(lines[-1])
    rebuilt = Database.verify_chain(recs)                       # se verifica la COPIA exportada
    assert rebuilt["ok"] and rebuilt["ultimo_hash"] == footer["hash_final"] == v["ultimo_hash"]
    csv_text = c.get("/api/audit/export?format=csv", headers=H).text
    assert csv_text.startswith("id,ts,kind,payload_json,prev_hash,hash") and footer["hash_final"] in csv_text
    part = [json.loads(x) for x in c.get("/api/audit/export?from=3&to=6", headers=H).text.strip().splitlines()[:-1]]
    assert [r["id"] for r in part] == [3, 4, 5, 6]
    assert Database.verify_chain(part, start_prev=part[0]["prev_hash"])["ok"]


def test_reconstruct_decision_uses_only_the_audit_log(api, tmp_path):
    """Una decisión con conflicto entre agentes se reconstruye de punta a punta con la bitácora sola."""
    c, agent, db = api
    llm = FakeLLM(votes={"tecnico": ("confirmar", 0.9), "riesgo": ("vetar", 0.4), "regimen": ("confirmar", 0.5)})
    run(agent, llm)
    did = db.decisions("live", "BTCUSDT", 1)[0]["id"]
    copy = tmp_path / "solo_bitacora.db"
    src = sqlite3.connect(copy)
    src.execute("CREATE TABLE audit_log (id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, payload_json TEXT, prev_hash TEXT, hash TEXT)")
    src.executemany("INSERT INTO audit_log VALUES (?,?,?,?,?,?)",
                    [(r["id"], r["ts"], r["kind"], r["payload_json"], r["prev_hash"], r["hash"]) for r in db.audit_rows()])
    src.commit(); src.close()                                   # la copia NO tiene decisions, orders ni paper_orders
    mod = load_script()
    lines, checks = mod.reconstruct(mod.load_audit(copy), did)
    text = "\n".join(lines)
    for frag in ("Velas cerradas", "sha256", "Condiciones", "Riesgo", "Plan: entrada", "Invalidación", "Consejo", "tecnico: confirmar",
                 "riesgo: vetar", "acción final comprar"):
        assert frag in text, frag
    assert checks and all(ok for ok, _ in checks), checks


def test_reconstruction_flags_an_incoherent_record(make_agent, db):
    run(make_agent(model_value=0.05))
    did = db.decisions("live", "BTCUSDT", 1)[0]["id"]
    rows = db.audit_rows()
    rec = next(r for r in rows if r["kind"] == "decision" and json.loads(r["payload_json"])["decision_id"] == did)
    p = json.loads(rec["payload_json"])
    p["decision"]["sl_price"] = p["decision"]["tp_price"] * 2             # SL por encima del TP
    forged = [dict(r) for r in rows]
    for r in forged:
        if r["id"] == rec["id"]:
            r["payload_json"] = json.dumps(p)
    _, checks = load_script().reconstruct(forged, did)
    bad = [t for ok, t in checks if not ok]
    assert any("cadena" in t for t in bad) and any("SL < entrada < TP" in t for t in bad)
