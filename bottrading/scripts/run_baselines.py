"""WP-11A: modelo vs comprar y mantener vs azar vs cruce SMA10/30, por perfil de costos y por régimen.

    cd backend
    ..\\.venv\\Scripts\\python ../scripts/run_baselines.py              # VA + 4 pliegues de TR, 1000 corridas de azar
    ..\\.venv\\Scripts\\python ../scripts/run_baselines.py --periodos VA --corridas 200

Las definiciones están pre-registradas en docs/MODELO.md (commit anterior a esta corrida). Todo corre sobre las
velas limpias (`CsvMexc`) con el MISMO `Agent` del bot, sin LLM. TE está prohibido aquí (WP-11B, una sola vez).
Escribe docs/evidencia/lineas_base.json y las tablas entre los marcadores LINEAS_BASE de docs/MODELO.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent import MIN_HISTORY                                   # noqa: E402
from app.backtest import (CsvMexc, _buy_hold_metrics, iso_to_ms, partition_bounds,   # noqa: E402
                          run_agent_variant)
from app.baselines import (FoldLinearModel, SmaCrossModel, empirical_p, random_baseline,   # noqa: E402
                           regime_table)
from app.config import load_risk, load_strategy                     # noqa: E402
from app.costs import COST_PROFILES                                 # noqa: E402
from app.mexc import DAY_MS                                         # noqa: E402
from app.model import load_models                                   # noqa: E402

PROC, OUT = ROOT / "data" / "processed", ROOT / "outputs"
KEYS = ["rendimiento_neto_pct", "sharpe", "max_drawdown_pct", "operaciones_cerradas", "win_rate_pct",
        "win_rate_ic95_pct", "profit_factor", "costos_totales"]


def periods(risk, wanted):
    sym = risk.symbols[0]
    b = partition_bounds(OUT, sym)
    out = {"VA": (b["VA"][0], b["VA"][1], None)}
    with (OUT / "pliegues.csv").open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["simbolo"] == sym:          # BTC, ETH y ADA comparten fechas; SOL difiere por su calentamiento
                out[r["pliegue"]] = (r["prueba_inicio"], r["prueba_fin"], r["entrenamiento_fin"])
    if "TE" in wanted:
        raise SystemExit("TE no se usa aquí (regla 4). La evaluación única de TE es el script del WP-11B.")
    return {k: v for k, v in out.items() if k in wanted}, b["TR"][0]


def exposure(trades, initial, steps):
    return round(sum(t["monto"] * t["dias"] for t in trades) / (initial * steps) * 100, 2) if steps else 0.0


def slim(m, trades, initial, steps):
    d = {k: m.get(k) for k in KEYS}
    d["exposicion_media_pct"] = exposure(trades, initial, steps) if trades is not None else 100.0
    return d


def run_period(name, start, end, train_end, tr_start, risk, strat, n_runs):
    csvm = CsvMexc(risk.symbols, PROC, until_ms=iso_to_ms(end) + DAY_MS)
    steps = sum(1 for c in csvm.data[risk.symbols[0]] if c.open_time >= iso_to_ms(start))
    candles = {s: csvm.data[s][-(steps + MIN_HISTORY):] for s in risk.symbols}
    if train_end is None:
        models, origen = load_models(ROOT / "models", risk.symbols), "models/ (regresión lineal del protocolo, entrenada con TR)"
    else:
        lo, hi = iso_to_ms(tr_start) - 21 * DAY_MS, iso_to_ms(train_end) + DAY_MS
        models = {s: FoldLinearModel(s, [c.close for c in csvm.data[s] if lo <= c.open_time <= hi]) for s in risk.symbols}
        origen = f"regresión lineal reentrenada con el entrenamiento del pliegue (hasta {train_end})"
    cross = {s: SmaCrossModel(s) for s in risk.symbols}
    strat_cross = replace(strat, entry_filters={**strat.entry_filters, "enabled": False})
    res = {"periodo": name, "desde": start, "hasta": end, "pasos": steps, "modelo_origen": origen, "perfiles": {}}
    for profile in COST_PROFILES:
        r = risk.with_profile(profile)
        t0 = time.time()
        m = run_agent_variant(candles, models, r, None, steps, False, strategy=strat, keep_trades=True)
        x = run_agent_variant(candles, cross, r, None, steps, False, strategy=strat_cross, keep_trades=True)
        bh = _buy_hold_metrics(candles, r, steps)
        rnd = random_baseline(m["trades"], candles, steps, r, n_runs=n_runs)
        model_pnl = m["patrimonio_final"] - r.initial_capital
        p = empirical_p(model_pnl, rnd["pnl_usdt"])
        res["perfiles"][profile] = {
            "modelo": slim(m, m["trades"], r.initial_capital, steps),
            "comprar_y_mantener": slim(bh, None, r.initial_capital, steps),
            "cruce_sma10_30": slim(x, x["trades"], r.initial_capital, steps),
            "azar": {"pnl_modelo_usdt": round(model_pnl, 2), **p, "corridas": n_runs,
                     "rend_mediana_pct": round(p["mediana"] / r.initial_capital * 100, 3)},
        }
        if profile == risk.cost_profile:
            res["regimen"] = regime_table({"modelo": m["trades"], "cruce": x["trades"]}, candles, steps)
        print(f"  {name} · {profile}: modelo {m['rendimiento_neto_pct']:+.2f} % ({m['operaciones_cerradas']} op.) | "
              f"B&H {bh['rendimiento_neto_pct']:+.2f} % | cruce {x['rendimiento_neto_pct']:+.2f} % | "
              f"azar p={p['p_valor']} ({time.time() - t0:.0f} s)", flush=True)
    return res


def fmt(v, suf=""):
    if v is None:
        return "—"
    if isinstance(v, list):
        return f"[{v[0]:g}, {v[1]:g}]"
    return f"{v:.2f}{suf}" if isinstance(v, float) else f"{v}{suf}"


def render(results, meta):
    acad = meta["perfil_principal"]
    L = [f"Generado por `scripts/run_baselines.py` el {meta['generado']} (commit `{meta['commit']}`), sin LLM, "
         f"{meta['corridas']} corridas de azar. Capital inicial {meta['capital']:g} USDT en {len(meta['simbolos'])} bolsas.",
         "", f"### Resumen (perfil `{acad}`)", "",
         "| Periodo | Días | Modelo | Comprar y mantener | Cruce SMA10/30 | Azar: mediana | Percentil del modelo | p-valor (azar) | Operaciones del modelo | Exposición media del modelo |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        p = r["perfiles"][acad]
        L.append(f"| {r['periodo']} ({r['desde']} a {r['hasta']}) | {r['pasos']} | {fmt(p['modelo']['rendimiento_neto_pct'], ' %')} | "
                 f"{fmt(p['comprar_y_mantener']['rendimiento_neto_pct'], ' %')} | {fmt(p['cruce_sma10_30']['rendimiento_neto_pct'], ' %')} | "
                 f"{fmt(p['azar']['rend_mediana_pct'], ' %')} | {p['azar']['percentil']} | {p['azar']['p_valor']} | "
                 f"{p['modelo']['operaciones_cerradas']} | {fmt(p['modelo']['exposicion_media_pct'], ' %')} |")
    L += ["", "### Criterio pre-registrado, verificación preliminar (perfil principal)", "",
          "Condiciones (a) a (c) del pre-registro. El *block bootstrap* de (a) se agrega en el WP-11B; aquí (a) solo "
          "compara los valores puntuales.", "",
          "| Periodo | (a) Rend. > comprar y mantener | (a) Sharpe > comprar y mantener | (b) Percentil ≥ 95 frente al azar | (c) Rend. > 0 | ¿Cumple? |",
          "|---|---|---|---|---|---|"]
    yn = lambda v: "sí" if v else "no"
    for r in results:
        p = r["perfiles"][acad]
        m, bh = p["modelo"], p["comprar_y_mantener"]
        ca = m["rendimiento_neto_pct"] > bh["rendimiento_neto_pct"]
        cs = (m["sharpe"] or float("-inf")) > (bh["sharpe"] or float("-inf"))
        cb, cc = p["azar"]["percentil"] >= 95, m["rendimiento_neto_pct"] > 0
        L.append(f"| {r['periodo']} | {yn(ca)} | {yn(cs)} | {yn(cb)} | {yn(cc)} | **{yn(ca and cs and cb and cc)}** |")
    L += ["", "### Detalle por estrategia (perfil principal)", "",
          "| Periodo | Estrategia | Rend. neto | Sharpe | Drawdown máx. | Operaciones | Acierto (IC 95 %) | Profit factor | Costos USDT |",
          "|---|---|---|---|---|---|---|---|---|"]
    names = {"modelo": "Modelo", "comprar_y_mantener": "Comprar y mantener", "cruce_sma10_30": "Cruce SMA10/30"}
    for r in results:
        for k, label in names.items():
            m = r["perfiles"][acad][k]
            L.append(f"| {r['periodo']} | {label} | {fmt(m['rendimiento_neto_pct'], ' %')} | {fmt(m['sharpe'])} | "
                     f"{fmt(m['max_drawdown_pct'], ' %')} | {m['operaciones_cerradas']} | {fmt(m['win_rate_pct'], ' %')} "
                     f"{fmt(m['win_rate_ic95_pct'])} | {fmt(m['profit_factor'])} | {fmt(m['costos_totales'])} |")
    L += ["", "### Por perfil de costos (rendimiento neto)", "",
          "| Periodo | Perfil | Modelo | Comprar y mantener | Cruce SMA10/30 | p-valor modelo vs azar |", "|---|---|---|---|---|---|"]
    for r in results:
        for prof, p in r["perfiles"].items():
            L.append(f"| {r['periodo']} | `{prof}` | {fmt(p['modelo']['rendimiento_neto_pct'], ' %')} | "
                     f"{fmt(p['comprar_y_mantener']['rendimiento_neto_pct'], ' %')} | {fmt(p['cruce_sma10_30']['rendimiento_neto_pct'], ' %')} | "
                     f"{p['azar']['p_valor']} |")
    L += ["", "### Por régimen (perfil principal; régimen del día de decisión, los 4 pares juntos)", "",
          "| Periodo | Régimen | Días·par | Rend. diario medio del activo | Modelo: operaciones / acierto / rend. medio | Cruce: operaciones / acierto / rend. medio |",
          "|---|---|---|---|---|---|"]
    for r in results:
        for g in r["regimen"]:
            L.append(f"| {r['periodo']} | {g['regimen']} | {g['dias_par']} | {fmt(g['ret_diario_activo_pct'], ' %')} | "
                     f"{g['modelo_operaciones']} / {fmt(g['modelo_acierto_pct'], ' %')} / {fmt(g['modelo_ret_medio_pct'], ' %')} | "
                     f"{g['cruce_operaciones']} / {fmt(g['cruce_acierto_pct'], ' %')} / {fmt(g['cruce_ret_medio_pct'], ' %')} |")
    return "\n".join(L)


def write_doc(table):
    doc = ROOT / "docs" / "MODELO.md"
    text = doc.read_text(encoding="utf-8")
    start, end = "<!-- LINEAS_BASE:INICIO -->", "<!-- LINEAS_BASE:FIN -->"
    doc.write_text(re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _: f"{start}\n{table}\n{end}", text,
                          flags=re.S), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--periodos", nargs="+", default=["VA", "F1", "F2", "F3", "F4"])
    ap.add_argument("--corridas", type=int, default=1000)
    a = ap.parse_args()
    risk, strat = load_risk(), load_strategy()
    ps, tr_start = periods(risk, a.periodos)
    results = []
    for name, (start, end, train_end) in ps.items():
        print(f"{name}: {start} a {end}", flush=True)
        results.append(run_period(name, start, end, train_end, tr_start, risk, strat, a.corridas))
    import subprocess
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "backend", "scripts", "config", "models"],
                           capture_output=True, text=True, cwd=ROOT).stdout.strip()
    commit += " + cambios locales sin commitear" if dirty else ""
    meta = {"generado": datetime.now(timezone.utc).date().isoformat(), "commit": commit, "corridas": a.corridas,
            "capital": risk.initial_capital, "simbolos": risk.symbols, "perfil_principal": risk.cost_profile}
    out = ROOT / "docs" / "evidencia" / "lineas_base.json"
    out.write_text(json.dumps({"meta": meta, "resultados": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    table = render(results, meta)
    write_doc(table)
    print(f"\nGuardado en {out} y en docs/MODELO.md")


if __name__ == "__main__":
    main()
