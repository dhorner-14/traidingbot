"""WP-10: calibración, diagrama de confiabilidad, elección de p_min y de la estrategia, y contrato v2.

    cd backend
    ..\\.venv\\Scripts\\python ../scripts/calibrate.py

Reglas: enmienda 2 de docs/MODELO.md (commiteada antes de esta corrida). VA se usa para p_min y la estrategia, nunca
para ajustar el calibrador. TE no existe en estos datos.

Salidas: models/clasificador/{model.pkl, scaler.pkl, calibrator.pkl, features.json (contrato v2)},
docs/evidencia/calibracion.json, docs/evidencia/calibracion_va.png, tablas entre los marcadores CALIBRACION de
docs/MODELO.md y, si gana una alternativa, los valores congelados en config/strategy.yaml.
"""
from __future__ import annotations

import json
import pickle
import re
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_models as T                                           # noqa: E402
from app.agent import MIN_HISTORY                                  # noqa: E402
from app.backtest import CsvMexc, iso_to_ms, partition_bounds, run_agent_variant   # noqa: E402
from app.classifier import IsotonicCalibrator, PlattCalibrator, ProbLookupModel, reliability   # noqa: E402
from app.config import load_risk, load_strategy                    # noqa: E402
from app.dataset import LAGS, gap_days                                   # noqa: E402
from app.mexc import DAY_MS                                        # noqa: E402
from app.model import sha256_file                                  # noqa: E402

P_CANDIDATES = [0.20, 0.25, 0.30, 0.35, 0.40]
MIN_TRADES = 5
OUT, EVID, MDIR = ROOT / "outputs", ROOT / "docs" / "evidencia", ROOT / "models" / "clasificador"


def fit_calibrated(name, df, train_mask, gap):
    """Modelo con el 80 % inicial de fechas del entrenamiento; calibrador Platt con el 20 % final tras `gap` días."""
    dates = np.sort(df.fecha[train_mask].unique())
    k = int(len(dates) * 0.8)
    base = train_mask & (df.fecha <= dates[k - 1])
    cal = train_mask & (df.fecha >= dates[min(k + gap, len(dates) - 1)])
    X, y = df[T.FEATS].to_numpy(), df.tp_antes_que_sl.to_numpy()
    model = T.make(name).fit(X[base.to_numpy()], y[base.to_numpy()].astype(int))
    p_cal = model.predict_proba(X[cal.to_numpy()])[:, 1]
    y_cal = y[cal.to_numpy()].astype(int)
    platt = PlattCalibrator().fit(p_cal, y_cal)
    iso = IsotonicCalibrator().fit(p_cal, y_cal)
    info = {"base_hasta": dates[k - 1], "calibracion_desde": dates[min(k + gap, len(dates) - 1)], "calibracion_hasta": dates[-1],
            "filas_base": int(base.sum()), "filas_calibracion": int(cal.sum()), "platt": platt.params}
    return model, platt, iso, info


def probs_for(model, cal, df, mask):
    X = df[T.FEATS].to_numpy()[mask.to_numpy()]
    p = cal.transform(model.predict_proba(X)[:, 1])
    out = {}
    for s, d, q in zip(df.simbolo[mask], df.fecha[mask], p):
        out.setdefault(s, {})[d] = float(q)
    return out


def load_period(risk, start, end):
    csvm = CsvMexc(risk.symbols, T.PROC, until_ms=iso_to_ms(end) + DAY_MS)
    steps = sum(1 for c in csvm.data[risk.symbols[0]] if c.open_time >= iso_to_ms(start))
    return {s: csvm.data[s][-(steps + MIN_HISTORY):] for s in risk.symbols}, steps


def backtest(candles, steps, probs, risk, strat, p_min):
    models = {s: ProbLookupModel(s, probs[s], p_min, "calibrado") for s in risk.symbols}
    m = run_agent_variant(candles, models, risk, None, steps, False, strategy=strat)
    return {"rend_neto_pct": m["rendimiento_neto_pct"], "sharpe": m["sharpe"], "operaciones": m["operaciones_cerradas"],
            "acierto_pct": m["win_rate_pct"], "max_dd_pct": m["max_drawdown_pct"]}


def sharpe_key(r):
    return r["sharpe"] if r["sharpe"] is not None else float("-inf")


def plot(rel_raw, rel_cal, p_star, p_min, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    BLUE, ORANGE, GRAY, INK, INK2 = "#257de0", "#f47230", "#9c9c9c", "#1f1f1f", "#5c5c5c"
    fig, ax = plt.subplots(figsize=(6.4, 5.4), dpi=150)
    hi = max(0.5, max(b["p_media"] for b in rel_raw["bins"] + rel_cal["bins"]) * 1.15,
             max(b["tasa_real"] for b in rel_raw["bins"] + rel_cal["bins"]) * 1.15)
    ax.plot([0, hi], [0, hi], color=GRAY, lw=1, ls="--", zorder=1)
    for rel, color, label in ((rel_raw, ORANGE, "Sin calibrar"), (rel_cal, BLUE, "Calibrada (Platt)")):
        xs, ys = [b["p_media"] for b in rel["bins"]], [b["tasa_real"] for b in rel["bins"]]
        ax.plot(xs, ys, color=color, lw=2, marker="o", ms=6, mec="white", mew=1.5, zorder=3,
                label=f"{label} · Brier {rel['brier']:.4f} · ECE {rel['ece']:.3f}")
    ax.axvline(p_min, color=INK2, lw=1, zorder=2)
    ax.text(p_min, hi * 0.97, f" p_min = {p_min:.2f}", color=INK2, fontsize=8, va="top")
    if p_star is not None and p_star < hi:
        ax.axhline(p_star, color=INK2, lw=1, ls=":", zorder=2)
        ax.text(hi * 0.99, p_star, f"equilibrio p* ≈ {p_star:.2f} ", color=INK2, fontsize=8, ha="right", va="bottom")
    ax.set_xlim(0, hi); ax.set_ylim(0, hi)
    ax.set_xlabel("Probabilidad predicha (media del decil)", color=INK)
    ax.set_ylabel("Frecuencia real de TP antes que SL", color=INK)
    ax.set_title("Confiabilidad en VA · 10 cuantiles · 4 pares", color=INK, fontsize=11, loc="left")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRAY)
    ax.tick_params(colors=INK2, labelsize=8)
    ax.grid(color="#e6e6e6", lw=0.6, zorder=0)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def set_yaml(text, key, value):
    pat = re.compile(rf"^({re.escape(key)}:\s*)([^#\n]*?)(\s*(#.*)?)$", re.M)
    assert pat.search(text), key
    return pat.sub(lambda m: f"{m.group(1)}{value}{m.group(3)}", text, count=1)


def freeze_strategy(best, yaml_path):
    t = yaml_path.read_text(encoding="utf-8")
    if best["cambia"]:
        t = set_yaml(t, "sl_atr_mult", best["sl"])
        t = set_yaml(t, "tp_atr_mult", best["tp"])
        t = set_yaml(t, "entry_order_type", best["entrada"])
        t = re.sub(r"(entry_filters:\s*\n\s*enabled:\s*)(true|false)", lambda m: m.group(1) + ("true" if best["filtros"] else "false"), t)
    if not re.search(r"^modelo:", t, re.M):
        t += ("# Conjunto de modelos (WP-10): protocolo = models/<PAR>/ (regresión, contrato v1); clasificador =\n"
              "# models/clasificador/ (probabilidad calibrada, contrato v2, umbral p_min del contrato).\n"
              "modelo: clasificador\n")
    yaml_path.write_text(t, encoding="utf-8")


def main():
    risk, strat = load_risk(), load_strategy()
    sel = json.loads((EVID / "modelos_wp9.json").read_text(encoding="utf-8"))["seleccion"]
    name = sel["elegido"]
    if name not in ("logistica", "hgb"):
        raise SystemExit(f"Modelo elegido {name!r}: este script calibra los clásicos; para una red, exporta "
                         "model.keras desde Colab y agrega aquí su carga.")
    gap = gap_days(LAGS, strat.max_hold_days)
    df = T.load_pooled(risk.symbols)
    sp = T.splits(df, risk.symbols[0])
    tr_mask, va_mask = sp["VA"]

    # 1) calibración (solo TR) y confiabilidad en VA ------------------------------------------------------------
    model, platt, iso, cinfo = fit_calibrated(name, df, tr_mask, gap)
    X, y = df[T.FEATS].to_numpy(), df.tp_antes_que_sl.to_numpy()
    raw_va = model.predict_proba(X[va_mask.to_numpy()])[:, 1]
    y_va = y[va_mask.to_numpy()].astype(int)
    rel_raw, rel_cal, rel_iso = (reliability(y_va, raw_va), reliability(y_va, platt.transform(raw_va)),
                                 reliability(y_va, iso.transform(raw_va)))
    # probabilidad de equilibrio de la operación con SL/TP por ATR y el costo de ida y vuelta
    c = risk.costs().round_trip_pct(strat.entry_order_type, "market")
    atr_rel = float(np.median(df.loc[va_mask, "atr_rel"]))
    p_star = (strat.sl_atr_mult + c / atr_rel) / (strat.tp_atr_mult + strat.sl_atr_mult)

    # 2) p_min en VA (estrategia de partida) ---------------------------------------------------------------------
    b = partition_bounds(OUT, risk.symbols[0])
    va_all = df.conjunto.isin(["VA", "purga_VA_TE"]) & np.isfinite(df[T.FEATS]).all(axis=1)
    probs_va = probs_for(model, platt, df, va_all)
    cva, steps_va = load_period(risk, *b["VA"])
    grid = []
    for p in P_CANDIDATES:
        r = backtest(cva, steps_va, probs_va, risk, strat, p)
        grid.append({"p_min": p, **r, "elegible": r["operaciones"] >= MIN_TRADES})
        print(f"  p_min {p:.2f}: {r['rend_neto_pct']:+.2f} % · Sharpe {r['sharpe']} · {r['operaciones']} op.", flush=True)
    eleg = [g for g in grid if g["elegible"]]
    if eleg:
        p_min = max(eleg, key=sharpe_key)["p_min"]
        p_reason = f"mayor Sharpe neto en VA entre los candidatos con ≥ {MIN_TRADES} operaciones"
    else:
        p_min, p_reason = 0.30, f"ningún candidato llega a {MIN_TRADES} operaciones en VA: se fija 0.30 sin base empírica"

    # 3) estrategia: 12 combinaciones en VA y en los 4 pliegues ---------------------------------------------------
    fold_probs, fold_periods = {}, {}
    import csv
    with (OUT / "pliegues.csv").open(encoding="utf-8") as fh:
        folds = [r for r in csv.DictReader(fh) if r["simbolo"] == risk.symbols[0]]
    for f in folds:
        trm, _ = sp[f["pliegue"]]
        fm, fc, _, _ = fit_calibrated(name, df, trm, gap)
        mask = (df.conjunto == "TR") & (df.fecha >= f["prueba_inicio"]) & (df.fecha <= f["prueba_fin"]) & \
            np.isfinite(df[T.FEATS]).all(axis=1)
        fold_probs[f["pliegue"]] = probs_for(fm, fc, df, mask)
        fold_periods[f["pliegue"]] = load_period(risk, f["prueba_inicio"], f["prueba_fin"])
    variants = [(sl, tp, filt, entry) for sl, tp in ((1.5, 3.0), (2.0, 4.0), (1.0, 2.0)) for filt in (True, False)
                for entry in ("market", "limit")]
    rows = []
    for sl, tp, filt, entry in variants:
        s = replace(strat, sl_atr_mult=sl, tp_atr_mult=tp, entry_order_type=entry,
                    entry_filters={**strat.entry_filters, "enabled": filt})
        row = {"sl": sl, "tp": tp, "filtros": filt, "entrada": entry,
               "partida": (sl, tp, filt, entry) == (strat.sl_atr_mult, strat.tp_atr_mult, strat.filters().enabled,
                                                    strat.entry_order_type)}
        row["VA"] = backtest(cva, steps_va, probs_va, risk, s, p_min)
        for f in folds:
            cs, st = fold_periods[f["pliegue"]]
            row[f["pliegue"]] = backtest(cs, st, fold_probs[f["pliegue"]], risk, s, p_min)
        rows.append(row)
        print(f"  {sl}/{tp} filtros={filt} {entry}: VA Sharpe {row['VA']['sharpe']} ({row['VA']['operaciones']} op.)", flush=True)
    base = next(r for r in rows if r["partida"])
    fids = [f["pliegue"] for f in folds]
    for r in rows:
        r["gana_va"] = sharpe_key(r["VA"]) > sharpe_key(base["VA"])
        r["pliegues_ganados"] = sum(sharpe_key(r[k]) > sharpe_key(base[k]) for k in fids)
        r["reemplaza"] = (not r["partida"]) and r["gana_va"] and r["pliegues_ganados"] >= 3
    winners = [r for r in rows if r["reemplaza"]]
    best = max(winners, key=lambda r: sharpe_key(r["VA"])) if winners else base
    best = {**best, "cambia": bool(winners)}

    # 4) congelar: artefactos + contrato v2 + strategy.yaml --------------------------------------------------------
    MDIR.mkdir(parents=True, exist_ok=True)
    (MDIR / "model.pkl").write_bytes(pickle.dumps(model[-1]))
    (MDIR / "scaler.pkl").write_bytes(pickle.dumps(model[0]))
    (MDIR / "calibrator.pkl").write_bytes(pickle.dumps(platt))
    stamp = datetime.now(timezone.utc).date().isoformat()
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    contract = {
        "contract_version": 2, "output": "probability", "label": "tp_before_sl", "horizon_days": strat.max_hold_days,
        "model_type": name, "model_version": f"{name}-platt-{stamp}", "variables": T.FEATS,
        "calibrator": "calibrator.pkl", "p_min": p_min, "symbols": risk.symbols,
        "entrenamiento": cinfo, "seleccion_wp9": name, "generado": stamp, "commit": commit,
        "artifacts_sha256": {f: sha256_file(MDIR / f) for f in ("model.pkl", "scaler.pkl", "calibrator.pkl")},
    }
    (MDIR / "features.json").write_text(json.dumps(contract, indent=2, ensure_ascii=False), encoding="utf-8")
    freeze_strategy(best, ROOT / "config" / "strategy.yaml")

    plot(rel_raw, rel_cal, p_star, p_min, EVID / "calibracion_va.png")
    out = {"meta": {"generado": stamp, "commit": commit, "modelo": name, "perfil": risk.cost_profile},
           "calibracion": cinfo, "va": {"sin_calibrar": rel_raw, "platt": rel_cal, "isotonica_solo_comparacion": rel_iso},
           "p_equilibrio": p_star, "atr_rel_mediana_va": atr_rel, "costo_ida_vuelta": c,
           "p_min": {"candidatos": grid, "elegido": p_min, "motivo": p_reason},
           "estrategia": {"filas": rows, "elegida": best}}
    (EVID / "calibracion.json").write_text(json.dumps(out, indent=2, ensure_ascii=False, default=float), encoding="utf-8")
    write_doc(render(out, fids))
    print(f"\np_min = {p_min} ({p_reason}); estrategia: {best['sl']}/{best['tp']} filtros={best['filtros']} "
          f"{best['entrada']} ({'cambia' if best['cambia'] else 'se mantiene la de partida'})")


def f2(v, suf=""):
    return "—" if v is None else (f"{v:.2f}{suf}" if isinstance(v, float) else f"{v}{suf}")


def render(o, fids):
    va = o["va"]
    L = [f"Generado por `scripts/calibrate.py` el {o['meta']['generado']} (commit `{o['meta']['commit']}`), modelo "
         f"`{o['meta']['modelo']}`. Calibrador ajustado con TR desde {o['calibracion']['calibracion_desde']} hasta "
         f"{o['calibracion']['calibracion_hasta']} ({o['calibracion']['filas_calibracion']} filas); el modelo usa TR "
         f"hasta {o['calibracion']['base_hasta']}. Gráfica: `docs/evidencia/calibracion_va.png`.", "",
         "![Confiabilidad en VA](evidencia/calibracion_va.png)", "",
         "| Probabilidades en VA | Brier | ECE |", "|---|---|---|",
         f"| Sin calibrar | {va['sin_calibrar']['brier']:.4f} | {va['sin_calibrar']['ece']:.4f} |",
         f"| Platt (la que se usa) | {va['platt']['brier']:.4f} | {va['platt']['ece']:.4f} |",
         f"| Isotónica (solo comparación) | {va['isotonica_solo_comparacion']['brier']:.4f} | {va['isotonica_solo_comparacion']['ece']:.4f} |",
         "", "| Decil | p media (Platt) | Frecuencia real | Filas |", "|---|---|---|---|"]
    for i, bn in enumerate(va["platt"]["bins"], 1):
        L.append(f"| {i} | {bn['p_media']:.3f} | {bn['tasa_real']:.3f} | {bn['n']} |")
    L += ["", f"Probabilidad de equilibrio de la operación de partida: p* ≈ {o['p_equilibrio']:.3f} "
          f"(SL/TP por ATR con ATR/precio mediano de VA {o['atr_rel_mediana_va']:.3f} y costo de ida y vuelta "
          f"{o['costo_ida_vuelta'] * 100:.3f} %; no incluye las salidas por tiempo).", "",
          "### `p_min` en VA (estrategia de partida)", "",
          "| p_min | Rend. neto | Sharpe | Operaciones | Acierto | Elegible (≥ 5 op.) |", "|---|---|---|---|---|---|"]
    for g in o["p_min"]["candidatos"]:
        L.append(f"| {g['p_min']:.2f} | {f2(g['rend_neto_pct'], ' %')} | {f2(g['sharpe'])} | {g['operaciones']} | "
                 f"{f2(g['acierto_pct'], ' %')} | {'sí' if g['elegible'] else 'no'} |")
    L += ["", f"**`p_min` congelado = {o['p_min']['elegido']:.2f}** ({o['p_min']['motivo']}). Queda en el contrato "
          "(`models/clasificador/features.json`), no en el código.", "",
          f"### Estrategia (regla 8, con `p_min` = {o['p_min']['elegido']:.2f}): Sharpe neto", "",
          "| SL/TP (ATR) | Filtros WP-7 | Entrada | VA | " + " | ".join(fids) + " | Gana en VA | Pliegues ganados | Reemplaza |",
          "|---|---|---|---|" + "---|" * len(fids) + "---|---|---|"]
    for r in o["estrategia"]["filas"]:
        tag = " (partida)" if r["partida"] else ""
        L.append(f"| {r['sl']:g}/{r['tp']:g}{tag} | {'sí' if r['filtros'] else 'no'} | {r['entrada']} | "
                 f"{f2(r['VA']['sharpe'])} ({r['VA']['operaciones']}) | " +
                 " | ".join(f"{f2(r[k]['sharpe'])} ({r[k]['operaciones']})" for k in fids) +
                 f" | {'sí' if r['gana_va'] else 'no'} | {r['pliegues_ganados']} | {'**sí**' if r['reemplaza'] else 'no'} |")
    e = o["estrategia"]["elegida"]
    L += ["", "Entre paréntesis, las operaciones cerradas. " +
          (f"**Gana una alternativa: {e['sl']:g}/{e['tp']:g} ATR, filtros {'sí' if e['filtros'] else 'no'}, entrada "
           f"{e['entrada']}.** Se congeló en `config/strategy.yaml`." if e["cambia"] else
           "**Ninguna alternativa cumple la regla: se congelan los valores de partida** (1.5/3 ATR, filtros, mercado).")]
    return "\n".join(L)


def write_doc(table):
    doc = ROOT / "docs" / "MODELO.md"
    text = doc.read_text(encoding="utf-8")
    s, e = "<!-- CALIBRACION:INICIO -->", "<!-- CALIBRACION:FIN -->"
    if s not in text:
        text += f"\n## Calibración, `p_min` y estrategia congelada (WP-10)\n\n{s}\n{e}\n"
    doc.write_text(re.sub(re.escape(s) + r".*?" + re.escape(e), lambda _: f"{s}\n{table}\n{e}", text, flags=re.S),
                   encoding="utf-8")


if __name__ == "__main__":
    main()
