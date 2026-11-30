"""WP-8: genera el conjunto de datos de los modelos y su evidencia (todo por código, nada a mano).

    cd backend
    ..\\.venv\\Scripts\\python ../scripts/build_dataset.py

Salidas:
  data/processed/<SIMBOLO>_dataset_v2.csv   variables, y, tp_antes_que_sl y partición de cada emisión (solo TR y VA)
  outputs/limpieza.csv                       tabla de limpieza por símbolo (+ detalle en docs/evidencia/limpieza.json)
  outputs/pliegues.csv                       pliegues walk-forward dentro de TR con fechas, purga y verificación
  docs/evidencia/etiquetas.json              distribución de la etiqueta por símbolo y conjunto
  outputs/experimentos.csv                   filas «tasa_base» por pliegue (referencia trivial de Brier)

TE NO se genera aquí: sus filas se construyen una sola vez en la evaluación final (WP-11B, docs/REGISTRO_TE.md).
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import dataset as D                                  # noqa: E402
from app.backtest import _read_clean_csv, iso_to_ms, partition_bounds   # noqa: E402
from app.config import load_risk, load_strategy               # noqa: E402
from app.mexc import DAY_MS                                    # noqa: E402

PROC, OUT, EVID = ROOT / "data" / "processed", ROOT / "outputs", ROOT / "docs" / "evidencia"
N_FOLDS = 4


def write_csv(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def build_symbol(sym, risk, cfg):
    b = partition_bounds(OUT, sym)
    tr0, va0, te0 = iso_to_ms(b["TR"][0]), iso_to_ms(b["VA"][0]), iso_to_ms(b["TE"][0])
    gap = D.gap_days(D.LAGS, cfg.max_hold_days)
    # Solo velas que ABREN antes del inicio de TE: las etiquetas del final de VA quedan sin resolver o purgadas.
    candles = _read_clean_csv(PROC / f"{sym}_1d_limpio.csv", until_ms=te0)
    names, Xf = D.feature_matrix(candles)
    labs = D.labels(candles, cfg, risk.symbol_rules[sym], risk.costs())
    em = np.array([c.open_time for c in candles])
    # Las fechas de la tabla de particiones son días: se comparan por día (BTC/ETH abrían a las 16:00 UTC en 2017-18).
    dkey = (em // DAY_MS) * DAY_MS
    rows, sets = [], []
    for i, c in enumerate(candles):
        d = dkey[i]
        if d < tr0 or d >= te0:
            continue
        if d < va0:
            part = "TR" if d < va0 - gap * DAY_MS else "purga_TR_VA"
        else:
            part = "VA" if d < te0 - gap * DAY_MS else "purga_VA_TE"
        lab = labs[i]
        reason = None
        if np.isnan(Xf[i]).any():
            reason = "calentamiento"
        elif lab.tp_antes_que_sl is None or lab.y is None:
            reason = lab.resultado
        row = {"fecha_emision": D.day(c.open_time), "conjunto": part, "descartada": reason or ""}
        row.update({n: float(v) for n, v in zip(names, Xf[i])})
        row.update({"y": lab.y, "tp_antes_que_sl": lab.tp_antes_que_sl, "resultado": lab.resultado,
                    "barras": lab.barras, "ret_neto_operacion": lab.ret_neto})
        rows.append(row)
        sets.append((part, reason))
    write_csv(PROC / f"{sym}_dataset_v2.csv", rows)

    usable = [i for i, (p, r) in enumerate(sets) if p == "TR" and r is None]
    tr_rows = [rows[i] for i in usable]
    em_tr = np.array([iso_to_ms(r["fecha_emision"]) for r in tr_rows])
    y_tr = np.array([r["tp_antes_que_sl"] for r in tr_rows], float)
    folds, exp_rows = [], []
    for f in D.expanding_folds(len(tr_rows), N_FOLDS, gap=gap):
        tr, te = f.idx("train"), f.idx("test")
        viol = D.overlap_violations(em_tr, tr, te, D.LAGS, cfg.max_hold_days)
        base = y_tr[tr].mean()
        brier = float(np.mean((y_tr[te] - base) ** 2))
        folds.append({"simbolo": sym, "pliegue": f.id,
                      "entrenamiento_inicio": tr_rows[tr[0]]["fecha_emision"], "entrenamiento_fin": tr_rows[tr[-1]]["fecha_emision"],
                      "purga_inicio": tr_rows[f.purge[0]]["fecha_emision"], "purga_fin": tr_rows[f.purge[1] - 1]["fecha_emision"],
                      "prueba_inicio": tr_rows[te[0]]["fecha_emision"], "prueba_fin": tr_rows[te[-1]]["fecha_emision"],
                      "n_entrenamiento": len(tr), "n_purga": f.purge[1] - f.purge[0], "n_prueba": len(te),
                      "tasa_tp_entrenamiento": round(float(base), 4), "tasa_tp_prueba": round(float(y_tr[te].mean()), 4),
                      "sin_traslape": not viol, "violaciones": "; ".join(viol)})
        exp_rows.append({"id": f"wp8-{sym}-tasa_base-{f.id}", "capitulo": "WP-8", "activo": sym, "modelo": "tasa_base",
                         "variables": "ninguna", "configuracion": "p = tasa de TP del entrenamiento del pliegue",
                         "semilla": 42, "dispositivo": "CPU", "tiempo_s": 0.0, "conjunto": f"{f.id}-prueba",
                         "n": len(te), "pliegue": f.id, "etiqueta": "tp_antes_que_sl", "brier": round(brier, 5)})
    # verificación entre conjuntos: TR (sin purga) vs VA
    va_idx = [i for i, (p, r) in enumerate(sets) if p == "VA" and r is None]
    em_all = np.array([iso_to_ms(r["fecha_emision"]) for r in rows])
    cross = D.overlap_violations(em_all, np.array(usable),
                                 np.array(va_idx), D.LAGS, cfg.max_hold_days)
    stats = {}
    for part in ("TR", "VA"):
        sel = [rows[i] for i, (p, r) in enumerate(sets) if p == part]
        ok = [r for r in sel if not r["descartada"]]
        stats[part] = {"filas": len(sel), "utilizables": len(ok),
                       "descartadas": dict(Counter(r["descartada"] for r in sel if r["descartada"])),
                       "resultados": dict(Counter(r["resultado"] for r in ok)),
                       "tasa_tp_antes_que_sl": round(float(np.mean([r["tp_antes_que_sl"] for r in ok])), 4) if ok else None}
    stats["purga_TR_VA"] = sum(1 for p, _ in sets if p == "purga_TR_VA")
    stats["purga_VA_TE"] = sum(1 for p, _ in sets if p == "purga_VA_TE")
    stats["TR_vs_VA_sin_traslape"] = not cross
    return folds, exp_rows, stats


def update_experiments(new_rows):
    path = OUT / "experimentos.csv"
    with path.open(encoding="utf-8") as fh:
        old = list(csv.DictReader(fh))
    old = [r for r in old if not r["id"].startswith("wp8-")]
    cols = list(old[0].keys()) if old else []
    for r in new_rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in old + new_rows:
            w.writerow({k: r.get(k, "") for k in cols})


def main():
    risk, cfg = load_risk(), load_strategy()
    clean_rows, clean_detail, folds, exp, labels = [], {}, [], [], {}
    for sym in risk.symbols:
        raw_path = ROOT / "data" / "raw" / f"{sym}_1d_raw.csv"
        clean = _read_clean_csv(PROC / f"{sym}_1d_limpio.csv")
        if raw_path.exists():
            rep = D.cleaning_report(sym, D.read_raw(raw_path), clean)
            clean_detail[sym] = rep
            clean_rows.append({k: (v if not isinstance(v, list) else len(v)) for k, v in rep.items()
                               if not k.endswith("_detalle")} | {"horas_apertura_utc": "/".join(map(str, rep["horas_apertura_utc"]))})
        f, e, s = build_symbol(sym, risk, cfg)
        folds += f
        exp += e
        labels[sym] = s
        print(f"{sym}: TR {s['TR']['utilizables']} · VA {s['VA']['utilizables']} filas utilizables; "
              f"tasa TP TR {s['TR']['tasa_tp_antes_que_sl']}")
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if clean_rows:
        write_csv(OUT / "limpieza.csv", clean_rows)
        EVID.mkdir(parents=True, exist_ok=True)
        (EVID / "limpieza.json").write_text(json.dumps({"generado": stamp, "acciones": D.CLEANING_ACTIONS,
                                                        "simbolos": clean_detail}, indent=2, ensure_ascii=False),
                                            encoding="utf-8")
    else:
        print("Aviso: no hay data/raw/*_1d_raw.csv (se ignora en git); se conserva outputs/limpieza.csv anterior.")
    write_csv(OUT / "pliegues.csv", folds)
    (EVID / "etiquetas.json").write_text(json.dumps({"generado": stamp, "gap_dias": D.gap_days(D.LAGS, cfg.max_hold_days),
                                                     "lags": D.LAGS, "max_hold_days": cfg.max_hold_days,
                                                     "sl_atr": cfg.sl_atr_mult, "tp_atr": cfg.tp_atr_mult,
                                                     "perfil_costos": risk.cost_profile, "simbolos": labels},
                                                    indent=2, ensure_ascii=False), encoding="utf-8")
    update_experiments(exp)
    bad = [f for f in folds if not f["sin_traslape"]] + [s for s, v in labels.items() if not v["TR_vs_VA_sin_traslape"]]
    if bad:
        raise SystemExit(f"Traslape detectado: {bad}")
    print("Verificación de traslape: OK en todos los pliegues y entre TR y VA.")


if __name__ == "__main__":
    main()
