"""WP-22: deslizamiento real medido con el libro público de MEXC para los montos que usa el bot.

    .venv\\Scripts\\python scripts/measure_slippage.py --muestras 12 --espera 5

Para cada par y monto (entrada típica con riesgo fijo del 1 %, y la bolsa completa) consulta `/api/v3/depth` varias
veces y calcula el VWAP de una compra y de una venta a mercado frente al precio medio. Compara con el supuesto del
modelo de costos (medio spread + deslizamiento fijo de config/risk.yaml) y propone el deslizamiento fijo del
backtest con la regla documentada: p75 medido, con piso en el supuesto actual (nunca más optimista).

Solo lectura de datos públicos: no crea órdenes. Escribe docs/evidencia/deslizamiento_libro.json y la tabla entre
los marcadores DESLIZAMIENTO de README.md.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import load_risk                      # noqa: E402
from app.mexc import MexcClient                       # noqa: E402
from app.slippage import book_fill, summary           # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--muestras", type=int, default=12)
    ap.add_argument("--espera", type=float, default=5.0)
    a = ap.parse_args()
    risk = load_risk()
    mexc = MexcClient("https://api.mexc.com")
    assumed = risk.spread_bps + risk.slippage_bps
    sizes = {"entrada_tipica": 0.01 / 0.05 * risk.sleeve_capital,     # riesgo 1 % con SL ≈ 5 % → ~20 % de la bolsa
             "bolsa_completa": risk.sleeve_capital}
    samples = {s: {k: {"buy": [], "sell": [], "completo": True} for k in sizes} for s in risk.symbols}
    for i in range(a.muestras):
        for s in risk.symbols:
            book = mexc.depth(s, limit=500)
            mid = (float(book["bids"][0][0]) + float(book["asks"][0][0])) / 2
            for k, notional in sizes.items():
                b = book_fill(book, "buy", assumed, notional=notional)
                sl = book_fill(book, "sell", assumed, qty=notional / mid)
                samples[s][k]["buy"].append(b.slip_real_bps)
                samples[s][k]["sell"].append(sl.slip_real_bps)
                samples[s][k]["completo"] &= b.complete and sl.complete
        if i < a.muestras - 1:
            time.sleep(a.espera)
    res, all_typical = {}, []
    for s, ks in samples.items():
        res[s] = {}
        for k, v in ks.items():
            both = v["buy"] + v["sell"]
            res[s][k] = {"monto_usdt": round(sizes[k], 2), "compra": summary(v["buy"]), "venta": summary(v["sell"]),
                         "ambos": summary(both), "libro_suficiente": v["completo"]}
            if k == "entrada_tipica":
                all_typical += both
    p75 = summary(all_typical)["p75"]
    proposal = max(risk.slippage_bps, (p75 or 0.0) - risk.spread_bps)
    out = {"generado": datetime.now(timezone.utc).isoformat(timespec="seconds"), "muestras": a.muestras,
           "espera_s": a.espera, "supuesto_bps_por_lado": assumed,
           "supuesto": {"spread_bps_medio": risk.spread_bps, "slippage_bps": risk.slippage_bps},
           "por_par": res, "p75_entrada_tipica_bps": p75,
           "regla_calibracion": "slippage_bps del backtest = max(supuesto actual, p75 medido − medio spread)",
           "slippage_bps_propuesto": round(proposal, 3),
           "cambia_config": bool(proposal > risk.slippage_bps + 1e-9)}
    ev = ROOT / "docs" / "evidencia" / "deslizamiento_libro.json"
    ev.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [f"Medido el {out['generado'][:10]} con `scripts/measure_slippage.py` ({a.muestras} muestras del libro "
             f"público por par, cada {a.espera:g} s). Deslizamiento sobre el precio medio, en puntos básicos por lado.", "",
             f"| Par | Monto | Supuesto (medio spread + deslizamiento) | Medido: media | p50 | p95 |", "|---|---|---|---|---|---|"]
    for s, ks in res.items():
        for k, v in ks.items():
            m = v["ambos"]
            lines.append(f"| {s} | {v['monto_usdt']:,.0f} USDT | {assumed:g} | {m['media']} | {m['p50']} | {m['p95']} |")
    lines += ["", f"p75 de la entrada típica (todos los pares) = **{p75} pb**. Regla: el deslizamiento fijo del backtest "
              f"es el máximo entre el supuesto ({risk.slippage_bps:g} pb) y el p75 medido menos el medio spread → "
              f"**{proposal:.2f} pb**" + (" (se actualiza `config/risk.yaml`)." if out["cambia_config"] else
                                          ": el supuesto actual ya es más conservador que lo medido, se conserva.")]
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    s0, s1 = "<!-- DESLIZAMIENTO:INICIO -->", "<!-- DESLIZAMIENTO:FIN -->"
    if s0 in text:
        text = re.sub(re.escape(s0) + r".*?" + re.escape(s1), lambda _: f"{s0}\n" + "\n".join(lines) + f"\n{s1}", text, flags=re.S)
        readme.write_text(text, encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
