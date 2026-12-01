"""WP-9: candidatos clásicos (local) + redes de Colab, comparados con los mismos datos, pliegues y backtest.

    cd backend
    ..\\.venv\\Scripts\\python ../scripts/train_models.py

Lee data/processed/*_dataset_v2.csv y outputs/pliegues.csv (WP-8). Si existe outputs/wp9_colab.json (lo genera
notebooks/03_dl_colab.ipynb en Colab T4), incorpora la MLP y la LSTM. Aplica la regla de selección pre-registrada
(docs/MODELO.md, regla 7 y enmienda 1) y exporta el elegido a models/clasificador/.

Salidas: outputs/comparacion_modelos.csv, outputs/wp9_probs_oof.csv, outputs/wp9_probs_va.csv,
docs/evidencia/modelos_wp9.json, tabla entre los marcadores MODELOS de docs/MODELO.md y filas wp9-* en
outputs/experimentos.csv. TE no existe en estos datos (WP-8).
"""
from __future__ import annotations

import csv
import hashlib
import json
import pickle
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent import MIN_HISTORY                                  # noqa: E402
from app.backtest import CsvMexc, iso_to_ms, partition_bounds, run_agent_variant   # noqa: E402
from app.classifier import COMPLEXITY, ProbLookupModel, select_model   # noqa: E402
from app.config import load_risk, load_strategy                    # noqa: E402
from app.dataset import feature_names                              # noqa: E402
from app.mexc import DAY_MS                                        # noqa: E402
from app.stats import bootstrap_se_total, daily_returns_from_equity   # noqa: E402

PROC, OUT, EVID = ROOT / "data" / "processed", ROOT / "outputs", ROOT / "docs" / "evidencia"
P_MIN = 0.30                     # enmienda 1: umbral común para comparar PnL (el definitivo es del WP-10)
SEED = 42
FEATS = feature_names()


def load_pooled(symbols) -> pd.DataFrame:
    frames = []
    for s in symbols:
        df = pd.read_csv(PROC / f"{s}_dataset_v2.csv", keep_default_na=True)
        df.insert(0, "simbolo", s)
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    if "TE" in set(df.conjunto):
        raise SystemExit("El conjunto de datos contiene TE: regenerarlo con scripts/build_dataset.py (WP-8).")
    df["fecha"] = df.fecha_emision.astype(str)
    df["usable"] = df.descartada.isna() & df.tp_antes_que_sl.notna()
    return df


def splits(df: pd.DataFrame, symbol0: str) -> dict:
    """{evaluación: (máscara entrenamiento, máscara prueba)}. Pliegues por fecha (enmienda 1) y VA."""
    with (OUT / "pliegues.csv").open(encoding="utf-8") as fh:
        folds = [r for r in csv.DictReader(fh) if r["simbolo"] == symbol0]
    tr = (df.conjunto == "TR") & df.usable
    out = {}
    for f in folds:
        train = tr & (df.fecha <= f["entrenamiento_fin"])
        test = tr & (df.fecha >= f["prueba_inicio"]) & (df.fecha <= f["prueba_fin"])
        out[f["pliegue"]] = (train, test)
    out["VA"] = (tr, (df.conjunto == "VA") & df.usable)
    return out


def make(name):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    if name == "logistica":
        return make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=2000))
    if name == "hgb":
        return make_pipeline(StandardScaler(), HistGradientBoostingClassifier(
            max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=1.0, min_samples_leaf=50,
            early_stopping=False, random_state=SEED))
    raise ValueError(name)


class BaseRate:
    def fit(self, X, y):
        self.p = float(np.mean(y))
        return self

    def predict_proba(self, X):
        return np.column_stack([np.full(len(X), 1 - self.p), np.full(len(X), self.p)])


def n_params(name, model) -> int:
    if name == "tasa_base":
        return 1
    est = model[-1]
    if name == "logistica":
        return int(est.coef_.size + est.intercept_.size)
    return int(sum(p.nodes.shape[0] for preds in est._predictors for p in preds))   # nodos de todos los árboles


def scores(y, p) -> dict:
    from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return {"n": int(len(y)), "brier": float(brier_score_loss(y, p)), "logloss": float(log_loss(y, p, labels=[0, 1])),
            "auc": float(roc_auc_score(y, p)) if len(set(y)) == 2 else None,
            "exactitud": float(accuracy_score(y, p >= 0.5)), "tasa_real": float(np.mean(y)), "p_media": float(np.mean(p))}


def fit_local(name, df, sp):
    """Entrena y evalúa un candidato local en los 4 pliegues y en VA; devuelve métricas, OOF y prob. de VA."""
    X, y = df[FEATS].to_numpy(), df.tp_antes_que_sl.to_numpy()
    res, oof, t_train = {}, [], 0.0
    for ev, (tr, te) in sp.items():
        m = BaseRate() if name == "tasa_base" else make(name)
        t0 = time.perf_counter()
        m.fit(X[tr.to_numpy()], y[tr.to_numpy()].astype(int))
        t_train += time.perf_counter() - t0
        p = m.predict_proba(X[te.to_numpy()])[:, 1]
        res[ev] = scores(y[te.to_numpy()].astype(int), p)
        oof += [{"modelo": name, "evaluacion": ev, "simbolo": s, "fecha": d, "p": float(q), "y": int(t)}
                for s, d, q, t in zip(df.simbolo[te], df.fecha[te], p, y[te.to_numpy()])]
        if ev == "VA":
            final = m
    # probabilidades para el backtest de VA: modelo entrenado con TR, todas las emisiones de VA (incluida su purga)
    va_all = df.conjunto.isin(["VA", "purga_VA_TE"]) & np.isfinite(df[FEATS]).all(axis=1)
    pva = final.predict_proba(X[va_all.to_numpy()])[:, 1]
    probs = {}
    for s, d, q in zip(df.simbolo[va_all], df.fecha[va_all], pva):
        probs.setdefault(s, {})[d] = float(q)
    x1 = X[va_all.to_numpy()][:1]
    t0 = time.perf_counter()
    for _ in range(200):
        final.predict_proba(x1)
    lat = (time.perf_counter() - t0) / 200 * 1000
    return {"evaluaciones": res, "tiempo_entrenamiento_s": round(t_train, 3), "latencia_ms": round(lat, 3),
            "parametros": n_params(name, final), "probs_va": probs, "oof": oof, "final": final}


def backtest_va(probs, risk, strat, name):
    b = partition_bounds(OUT, risk.symbols[0])
    start, end = b["VA"]
    csvm = CsvMexc(risk.symbols, PROC, until_ms=iso_to_ms(end) + DAY_MS)
    steps = sum(1 for c in csvm.data[risk.symbols[0]] if c.open_time >= iso_to_ms(start))
    candles = {s: csvm.data[s][-(steps + MIN_HISTORY):] for s in risk.symbols}
    models = {s: ProbLookupModel(s, probs[s], P_MIN, name) for s in risk.symbols}
    m = run_agent_variant(candles, models, risk, None, steps, False, strategy=strat, keep_trades=True)
    se = bootstrap_se_total(daily_returns_from_equity(m["equity_diaria"])) * 100
    return {"rendimiento_neto_pct": m["rendimiento_neto_pct"], "pnl_se_pct": round(se, 3), "sharpe": m["sharpe"],
            "operaciones": m["operaciones_cerradas"], "acierto_pct": m["win_rate_pct"],
            "max_drawdown_pct": m["max_drawdown_pct"], "pasos": steps}


def summarize(name, ev: dict, extra: dict, bt: dict, seeds: int = 1) -> dict:
    b = [ev[k]["brier"] for k in ev]
    return {"modelo": name, "semillas": seeds,
            "brier_medio": float(np.mean(b)), "brier_se": float(np.std(b, ddof=1) / np.sqrt(len(b))),
            "brier_va": ev["VA"]["brier"], "logloss_va": ev["VA"]["logloss"], "auc_va": ev["VA"]["auc"],
            "auc_medio_pliegues": float(np.mean([ev[k]["auc"] for k in ev if k != "VA" and ev[k]["auc"] is not None]))
            if name != "tasa_base" else None,
            "exactitud_va": ev["VA"]["exactitud"], "pnl_va": bt["rendimiento_neto_pct"], "pnl_se": bt["pnl_se_pct"],
            "sharpe_va": bt["sharpe"], "operaciones_va": bt["operaciones"], "acierto_va_pct": bt["acierto_pct"],
            "parametros": extra["parametros"], "tiempo_entrenamiento_s": extra["tiempo_entrenamiento_s"],
            "latencia_ms": extra["latencia_ms"]}


def colab_candidates(sp, risk, strat):
    """MLP y LSTM de Colab: métricas medias de las 3 semillas y PnL medio de los 3 backtests (enmienda 1)."""
    path = OUT / "wp9_colab.json"
    if not path.exists():
        return [], None
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for name, m in data["modelos"].items():
        seeds = m["semillas"]
        evs = list(sp)
        for sd in seeds.values():                                    # mismos tamaños de evaluación que aquí
            for k in evs:
                expected = int(sp[k][1].sum())
                if sd["evaluaciones"][k]["n"] != expected:
                    raise SystemExit(f"Colab {name}: la evaluación {k} tiene {sd['evaluaciones'][k]['n']} filas y aquí "
                                     f"{expected}. Usa los mismos datos y pliegues.")
        ev = {k: {met: float(np.mean([s["evaluaciones"][k][met] for s in seeds.values()]))
                  for met in ("brier", "logloss", "auc", "exactitud")} for k in evs}
        bts = [backtest_va(s["probs_va"], risk, strat, f"{name}-{seed}") for seed, s in seeds.items()]
        bt = {"rendimiento_neto_pct": float(np.mean([b["rendimiento_neto_pct"] for b in bts])),
              "pnl_se_pct": float(np.mean([b["pnl_se_pct"] for b in bts])),
              "sharpe": float(np.mean([b["sharpe"] or 0 for b in bts])),
              "operaciones": float(np.mean([b["operaciones"] for b in bts])),
              "acierto_pct": None}
        extra = {"parametros": int(np.mean([s["parametros"] for s in seeds.values()])),
                 "tiempo_entrenamiento_s": float(np.mean([s["tiempo_entrenamiento_s"] for s in seeds.values()])),
                 "latencia_ms": float(np.mean([s["latencia_ms"] for s in seeds.values()]))}
        rows.append((summarize(name, ev, extra, bt, len(seeds)), ev, bts))
    return rows, data.get("entorno")


def fmt(v, d=4):
    if v is None:
        return "—"
    return f"{v:.{d}f}" if isinstance(v, float) else str(v)


def render(rows, sel, meta):
    L = [f"Generado por `scripts/train_models.py` el {meta['generado']} (commit `{meta['commit']}`). Modelo apilado "
         f"de los 4 pares, etiqueta `tp_antes_que_sl`, 28 variables. PnL: backtest en VA con el mismo `Agent`, "
         f"perfil `{meta['perfil']}`, `p_min` = {P_MIN}. Redes: {meta['colab']}.", "",
         "| Modelo | Semillas | Brier medio ± SE (4 pliegues + VA) | Brier VA | Log-loss VA | AUC VA | AUC medio pliegues | "
         "Exactitud VA | PnL neto VA ± SE | Sharpe VA | Operaciones VA | Parámetros | Entrenamiento (s) | Latencia (ms) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: COMPLEXITY.index(r["modelo"])):
        L.append(f"| {r['modelo']} | {r['semillas']} | {r['brier_medio']:.4f} ± {r['brier_se']:.4f} | {r['brier_va']:.4f} | "
                 f"{r['logloss_va']:.4f} | {fmt(r['auc_va'], 3)} | {fmt(r['auc_medio_pliegues'], 3)} | {r['exactitud_va']:.3f} | "
                 f"{r['pnl_va']:.2f} % ± {r['pnl_se']:.2f} | {fmt(r['sharpe_va'], 2)} | {fmt(r['operaciones_va'], 1)} | "
                 f"{r['parametros']} | {fmt(r['tiempo_entrenamiento_s'], 2)} | {fmt(r['latencia_ms'], 3)} |")
    L += ["", f"**Regla de selección (pre-registro 7 + enmienda 1):** elegibles = {', '.join(sel['elegibles']) or 'ninguno'}; "
          f"dentro de 1 SE del mejor en Brier y PnL = {', '.join(sel.get('dentro_de_1se', [])) or '—'}. "
          f"**Elegido: {sel['elegido'] or 'ninguno'}** ({sel['motivo']})."]
    if meta["provisional"]:
        L += ["", "**Provisional:** faltan la MLP y la LSTM (Colab T4, `notebooks/03_dl_colab.ipynb`). La selección se "
              "vuelve a calcular al agregar `outputs/wp9_colab.json`."]
    return "\n".join(L)


def write_doc(table):
    doc = ROOT / "docs" / "MODELO.md"
    text = doc.read_text(encoding="utf-8")
    s, e = "<!-- MODELOS:INICIO -->", "<!-- MODELOS:FIN -->"
    if s not in text:
        text += f"\n## Comparación de modelos (WP-9)\n\n{s}\n{e}\n"
    doc.write_text(re.sub(re.escape(s) + r".*?" + re.escape(e), lambda _: f"{s}\n{table}\n{e}", text, flags=re.S),
                   encoding="utf-8")


def export(name, fitted, df, meta):
    d = ROOT / "models" / "clasificador" / "wp9"          # selección del WP-9; el contrato v2 del bot lo escribe el WP-10
    d.mkdir(parents=True, exist_ok=True)
    contract = {"contrato": "clasificador-v1 (el v2 con calibración y hash lo completa el WP-10)", "modelo": name,
                "etiqueta": "tp_antes_que_sl", "variables": FEATS, "p_min_comparacion": P_MIN,
                "entrenamiento": {"desde": df[df.conjunto == "TR"].fecha.min(), "hasta": df[(df.conjunto == "TR") & df.usable].fecha.max(),
                                  "filas": int(((df.conjunto == "TR") & df.usable).sum()), "pares": sorted(df.simbolo.unique())},
                "generado": meta["generado"], "commit": meta["commit"]}
    if name in ("mlp", "lstm"):
        contract["artefacto"] = "model.keras (descargar de Colab: notebooks/03_dl_colab.ipynb)"
    else:
        blob = pickle.dumps(fitted)
        (d / "model.pkl").write_bytes(blob)
        contract["artefacto"] = "model.pkl"
        contract["sha256"] = hashlib.sha256(blob).hexdigest()
    (d / "contract.json").write_text(json.dumps(contract, indent=2, ensure_ascii=False), encoding="utf-8")
    return contract


def update_experiments(rows):
    path = OUT / "experimentos.csv"
    with path.open(encoding="utf-8") as fh:
        old = [r for r in csv.DictReader(fh) if not r["id"].startswith("wp9-")]
    new = [{"id": f"wp9-{r['modelo']}-VA", "capitulo": "WP-9", "activo": "4 pares (apilado)", "modelo": r["modelo"],
            "variables": "28 (20 rezagos + 8 técnicas)", "configuracion": "enmienda 1 de docs/MODELO.md",
            "semilla": "42,7,2026" if r["semillas"] == 3 else 42, "dispositivo": "GPU T4 (Colab)" if r["modelo"] in ("mlp", "lstm") else "CPU",
            "tiempo_s": r["tiempo_entrenamiento_s"], "conjunto": "VA", "n": "", "pliegue": "", "etiqueta": "tp_antes_que_sl",
            "brier": round(r["brier_va"], 5), "brier_medio": round(r["brier_medio"], 5), "auc": r["auc_va"] and round(r["auc_va"], 4),
            "logloss": round(r["logloss_va"], 5), "pnl_neto_va_pct": r["pnl_va"]} for r in rows]
    cols = list(old[0].keys())
    for r in new:
        cols += [k for k in r if k not in cols]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in old + new:
            w.writerow({k: r.get(k, "") for k in cols})


def main():
    risk, strat = load_risk(), load_strategy()
    df = load_pooled(risk.symbols)
    sp = splits(df, risk.symbols[0])
    print("Evaluaciones:", {k: (int(a.sum()), int(b.sum())) for k, (a, b) in sp.items()}, flush=True)
    rows, detail, oof, probs_rows, fitted = [], {}, [], [], {}
    for name in ("tasa_base", "logistica", "hgb"):
        r = fit_local(name, df, sp)
        bt = backtest_va(r["probs_va"], risk, strat, name)
        rows.append(summarize(name, r["evaluaciones"], r, bt))
        detail[name] = {"evaluaciones": r["evaluaciones"], "backtest_va": bt}
        oof += r["oof"]
        probs_rows += [{"modelo": name, "simbolo": s, "fecha": d, "p": p} for s, v in r["probs_va"].items() for d, p in v.items()]
        fitted[name] = r["final"]
        print(f"  {name}: Brier VA {rows[-1]['brier_va']:.4f} · AUC VA {fmt(rows[-1]['auc_va'], 3)} · "
              f"PnL VA {bt['rendimiento_neto_pct']:+.2f} % ({bt['operaciones']} op.)", flush=True)
    dl, entorno = colab_candidates(sp, risk, strat)
    for summ, ev, bts in dl:
        rows.append(summ)
        detail[summ["modelo"]] = {"evaluaciones_media_semillas": ev, "backtests_va_por_semilla": bts}
        print(f"  {summ['modelo']} (Colab): Brier VA {summ['brier_va']:.4f} · PnL VA {summ['pnl_va']:+.2f} %", flush=True)
    sel = select_model(rows)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "backend", "scripts", "config"],
                           capture_output=True, text=True, cwd=ROOT).stdout.strip()
    meta = {"generado": datetime.now(timezone.utc).date().isoformat(), "commit": commit + (" + cambios locales sin commitear" if dirty else ""),
            "perfil": risk.cost_profile, "provisional": not dl,
            "colab": f"Colab ({entorno.get('gpu', '?')})" if dl else "pendientes (Colab T4)",
            "python": platform.python_version()}
    pd.DataFrame(rows).to_csv(OUT / "comparacion_modelos.csv", index=False)
    pd.DataFrame(oof).to_csv(OUT / "wp9_probs_oof.csv", index=False)
    pd.DataFrame(probs_rows).to_csv(OUT / "wp9_probs_va.csv", index=False)
    contract = export(sel["elegido"], fitted.get(sel["elegido"]), df, meta) if sel["elegido"] else None
    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / "modelos_wp9.json").write_text(json.dumps({"meta": meta, "entorno_colab": entorno, "p_min": P_MIN,
                                                      "filas": rows, "seleccion": sel, "detalle": detail,
                                                      "contrato_exportado": contract}, indent=2, ensure_ascii=False,
                                                     default=float), encoding="utf-8")
    write_doc(render(rows, sel, meta))
    update_experiments(rows)
    print(f"\nSelección: {sel}")


if __name__ == "__main__":
    main()
