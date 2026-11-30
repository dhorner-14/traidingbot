"""WP-17: auditoría de los pesos del consejo contra el PnL real y en sombra.

    .venv\\Scripts\\python scripts/audit_weights.py                       # data/bot.db, modo live
    .venv\\Scripts\\python scripts/audit_weights.py --db ruta.db --modo replay

Abre la base en SOLO LECTURA (no aplica migraciones ni modifica nada). Por agente: votos, acierto (confirmó y ganó o
vetó y habría perdido), recompensa media y rendimiento medio de las entradas que confirmó frente a las que vetó.
Escribe docs/evidencia/auditoria_pesos_<modo>.json y la gráfica de evolución de pesos
docs/evidencia/pesos_<modo>.png.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVID = ROOT / "docs" / "evidencia"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]        # paleta categórica validada, en orden fijo


def load(db_path: Path, mode: str):
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"agent_outcomes", "agent_weights"} <= tables:
        return [], []
    outs = [dict(r) for r in conn.execute("SELECT * FROM agent_outcomes WHERE mode=? AND resolved=1 ORDER BY id", (mode,))]
    hist = [dict(r) for r in conn.execute("SELECT * FROM agent_weights WHERE mode=? ORDER BY id", (mode,))]
    conn.close()
    return outs, hist


def audit(outs):
    per = defaultdict(lambda: {"votos": 0, "aciertos": 0, "recompensa": 0.0, "ret_confirmadas": [], "ret_vetadas": []})
    for o in outs:
        won = (o["ret"] or 0) > 0
        for v in json.loads(o["votes"]):
            a = per[v["agente"]]
            if v["voto"] == "abstener":
                continue
            a["votos"] += 1
            right = (v["voto"] == "confirmar") == won
            a["aciertos"] += int(right)
            a["recompensa"] += v["confianza"] if right else -v["confianza"]
            (a["ret_confirmadas"] if v["voto"] == "confirmar" else a["ret_vetadas"]).append(o["ret"] or 0.0)
    mean = lambda xs: round(sum(xs) / len(xs) * 100, 3) if xs else None
    return {k: {"votos": v["votos"], "acierto_pct": round(v["aciertos"] / v["votos"] * 100, 1) if v["votos"] else None,
                "recompensa_media": round(v["recompensa"] / v["votos"], 4) if v["votos"] else None,
                "ret_medio_confirmadas_pct": mean(v["ret_confirmadas"]), "ret_medio_vetadas_pct": mean(v["ret_vetadas"])}
            for k, v in sorted(per.items())}


def plot(hist, mode, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ws = [json.loads(h["weights"]) for h in hist]
    agents = list(ws[0])
    fig, ax = plt.subplots(figsize=(7, 4), dpi=150)
    for i, a in enumerate(agents):
        ys = [w[a] for w in ws]
        ax.plot(range(1, len(ys) + 1), ys, color=SERIES[i % len(SERIES)], lw=2, label=a)
        ax.text(len(ys) + 0.3, ys[-1], a, color="#1f1f1f", fontsize=8, va="center")
    for y in (0.10, 0.60):
        ax.axhline(y, color="#9c9c9c", lw=1, ls=":")
    ax.set_ylim(0, 0.7)
    ax.set_xlabel("Actualización (una por resultado resuelto)")
    ax.set_ylabel("Peso")
    ax.set_title(f"Evolución de los pesos del consejo · modo {mode} · piso 0.10, techo 0.60", loc="left", fontsize=10)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(color="#e6e6e6", lw=0.6)
    ax.legend(frameon=False, fontsize=8, ncol=4, loc="upper left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "bot.db")
    ap.add_argument("--modo", default="live")
    a = ap.parse_args()
    if not a.db.exists():
        raise SystemExit(f"No existe {a.db}.")
    outs, hist = load(a.db, a.modo)
    res = {"generado": datetime.now(timezone.utc).isoformat(timespec="seconds"), "modo": a.modo,
           "resultados_resueltos": len(outs), "actualizaciones": len(hist),
           "nota": "No se actualizan pesos hasta tener 20 resultados resueltos (docs/AGENTES.md)." if len(outs) < 20 else "",
           "por_agente": audit(outs), "pesos_finales": json.loads(hist[-1]["weights"]) if hist else None}
    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / f"auditoria_pesos_{a.modo}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    if hist:
        plot(hist, a.modo, EVID / f"pesos_{a.modo}.png")
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
