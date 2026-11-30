"""Genera notebooks/02_modelos.ipynb (WP-8: datos, etiquetas y walk-forward). Ejecutarlo después con nbconvert:

    .venv\\Scripts\\python scripts/make_notebook_02.py
    .venv\\Scripts\\python -m jupyter nbconvert --to notebook --execute --inplace notebooks/02_modelos.ipynb

El notebook solo llama a backend/app/dataset.py y scripts/build_dataset.py (la lógica está probada en
backend/tests/test_dataset.py). No entrena modelos: eso es el WP-9, después del pre-registro del WP-11A.
"""
from pathlib import Path

import nbformat as nbf

ROOT = Path(__file__).resolve().parents[1]
md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell

cells = [
    md("# 02 · Datos limpios, objetivo, etiquetas y walk-forward con separación (WP-8)\n"
       "Reutiliza las velas limpias de `avance1_mexc.ipynb` (`data/processed/*_1d_limpio.csv`) y las particiones "
       "TR/VA/TE de `outputs/tabla_particiones.csv`. **TE no se carga en este notebook**: sus filas se construyen una "
       "sola vez en la evaluación final (WP-11B). Definiciones completas en `docs/MODELO.md`."),
    code("import sys, json\nfrom pathlib import Path\nimport numpy as np, pandas as pd\n"
         "ROOT = Path.cwd().resolve()\nROOT = ROOT.parent if ROOT.name == 'notebooks' else ROOT\n"
         "sys.path.insert(0, str(ROOT / 'backend')); sys.path.insert(0, str(ROOT / 'scripts'))\n"
         "from app import dataset as D\nfrom app.config import load_strategy, load_risk\nimport build_dataset\n"
         "pd.set_option('display.width', 200); pd.set_option('display.max_columns', 30)\n"
         "cfg, risk = load_strategy(), load_risk()\n"
         "GAP_DIAS = D.gap_days(D.LAGS, cfg.max_hold_days)\n"
         "print('LAGS =', D.LAGS, '| max_hold_days =', cfg.max_hold_days, '| GAP_DIAS =', GAP_DIAS)"),
    md("## 1. Construcción reproducible\nEl script genera el conjunto de datos, la tabla de limpieza, las etiquetas y "
       "los pliegues; aquí se vuelve a ejecutar para que el notebook refleje exactamente lo versionado."),
    code("build_dataset.main()"),
    md("## 2. Limpieza documentada\nProblemas detectados en la serie cruda de MEXC por símbolo y qué se hizo con cada uno. "
       "Los huecos **no se rellenan** (política del WP-24)."),
    code("limp = pd.read_csv(ROOT / 'outputs' / 'limpieza.csv')\nlimp"),
    code("pd.DataFrame({'problema': list(D.CLEANING_ACTIONS), 'tratamiento': list(D.CLEANING_ACTIONS.values())})"),
    code("det = json.loads((ROOT / 'docs' / 'evidencia' / 'limpieza.json').read_text(encoding='utf-8'))['simbolos']\n"
         "for s, v in det.items():\n    print(s, '| huecos:', v['huecos_detalle'] or '—', '| cambio 16:00→00:00 UTC:', "
         "v['cambio_hora_apertura'] or '—')\n    print('   atípicos (conservados):', ', '.join(v['atipicos_detalle']))"),
    md("## 3. Objetivo y etiqueta\n"
       "* `y = C(t+1)/C(t) − 1`: objetivo del protocolo (regresión), se conserva.\n"
       "* `tp_antes_que_sl`: entrada larga a la apertura de t+1 con el SL (1.5·ATR14) y TP (3·ATR14) de "
       "`execution.plan_entry`, gestionada vela a vela con `execution.on_bar` — **las mismas funciones del bot**. "
       "`1` si toca el TP antes que el SL en ≤ `max_hold_days` velas; `0` si toca antes el SL o vence el tiempo. "
       "Si la misma vela toca ambos, cuenta como SL (regla conservadora del WP-4). Sin velas futuras suficientes: "
       "sin etiqueta, la fila se descarta."),
    code("lab = json.loads((ROOT / 'docs' / 'evidencia' / 'etiquetas.json').read_text(encoding='utf-8'))['simbolos']\n"
         "pd.DataFrame([{'simbolo': s, 'conjunto': p, 'filas': v[p]['filas'], 'utilizables': v[p]['utilizables'],\n"
         "               **{k: v[p]['resultados'].get(k, 0) for k in ('take_profit', 'stop_loss', 'tiempo')},\n"
         "               'tasa_tp': v[p]['tasa_tp_antes_que_sl'], 'purga_TR_VA': v['purga_TR_VA'], 'purga_VA_TE': v['purga_VA_TE']}\n"
         "              for s, v in lab.items() for p in ('TR', 'VA')])"),
    md("**Lectura:** la tasa de TP está muy por debajo de 50 %: con RR bruto 2, el acierto de equilibrio sin costos "
       "es ≈ 33 % solo si todas las operaciones terminan en SL o TP; las salidas por tiempo cambian ese umbral. "
       "Que la etiqueta sea desbalanceada es esperable y obliga a evaluar con Brier/log-loss y PnL, no con exactitud."),
    md("## 4. Variables (solo pasado)\n20 rezagos de rendimiento (protocolo) + 8 técnicas del WP-2. Cada fila usa solo "
       "velas hasta su emisión; `tests/test_dataset.py::test_features_use_only_the_past` lo verifica alterando el futuro."),
    code("btc = pd.read_csv(ROOT / 'data' / 'processed' / 'BTCUSDT_dataset_v2.csv')\n"
         "print(btc.conjunto.value_counts().to_dict())\nbtc[btc.conjunto == 'TR'][D.FEATURES_TECH].describe().T.round(4)"),
    md("## 5. Separación (embargo/purga) y verificaciones del protocolo\n"
       f"Entre TR y VA y entre VA y TE se descartan `GAP_DIAS` emisiones al final del conjunto anterior "
       "(`purga_TR_VA`, `purga_VA_TE`); entre pliegues, las mismas `GAP_DIAS` filas antes de cada prueba."),
    code("for s in risk.symbols:\n    df = pd.read_csv(ROOT / 'data' / 'processed' / f'{s}_dataset_v2.csv', parse_dates=['fecha_emision'])\n"
         "    tr, va = df[df.conjunto == 'TR'].fecha_emision, df[df.conjunto == 'VA'].fecha_emision\n"
         "    pv = df[df.conjunto == 'purga_VA_TE'].fecha_emision\n"
         "    assert tr.max() < va.min(), s                                   # verificación del protocolo\n"
         "    assert (va.min() - tr.max()).days > GAP_DIAS, s                 # separación TR→VA\n"
         "    assert 'TE' not in set(df.conjunto), s                          # TE no está en este conjunto de datos\n"
         "    print(f'{s}: max(TR) {tr.max().date()} < min(VA) {va.min().date()} (hueco {(va.min() - tr.max()).days - 1} d); '\n"
         "          f'VA termina {va.max().date()}, purga VA→TE {pv.min().date()}…{pv.max().date()}')"),
    md("### Pliegues expansivos dentro de TR\nCada pliegue entrena desde el inicio de TR hasta antes de su purga y prueba "
       "en el bloque siguiente. La columna `sin_traslape` es la verificación automática de `dataset.overlap_violations` "
       "(horizonte de la etiqueta y ventana de 20 rezagos)."),
    code("pl = pd.read_csv(ROOT / 'outputs' / 'pliegues.csv')\nassert pl.sin_traslape.all() and (pl.groupby('simbolo').size() >= 3).all()\n"
         "pl[pl.simbolo == 'BTCUSDT']"),
    md("## 6. Escalador reajustado en cada pliegue\nEl `StandardScaler` se ajusta **solo con el entrenamiento de cada "
       "pliegue** (`dataset.fit_scaler_in_fold`). La media cambia de un pliegue a otro y nunca incluye la prueba."),
    code("ok = btc[(btc.conjunto == 'TR') & btc.descartada.isna()].reset_index(drop=True)\nXa = ok[D.feature_names()].to_numpy()\n"
         "rows = []\nfor f in D.expanding_folds(len(ok), 4, gap=GAP_DIAS):\n    sc, xtr, xte = D.fit_scaler_in_fold(Xa, f)\n"
         "    assert np.allclose(sc.mean_, Xa[f.idx('train')].mean(axis=0))\n"
         "    rows.append({'pliegue': f.id, 'n_ent': len(xtr), 'n_prueba': len(xte),\n"
         "                 'media_atr_rel': sc.mean_[D.feature_names().index('atr_rel')],\n"
         "                 'media_prueba_escalada_atr_rel': xte[:, D.feature_names().index('atr_rel')].mean()})\n"
         "pd.DataFrame(rows).round(4)"),
    md("La media escalada de la prueba no es 0: es la deriva real entre el pasado y el bloque siguiente, que un "
       "escalador ajustado con todos los datos ocultaría.\n\n"
       "## 7. Siguiente paso\nPre-registro (WP-11A, `docs/MODELO.md`) **antes** de entrenar; después, modelos clásicos "
       "y profundos con estos mismos datos y pliegues (WP-9)."),
]

nb = nbf.v4.new_notebook(cells=cells, metadata={
    "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
    "language_info": {"name": "python", "version": "3.12"}})
out = ROOT / "notebooks" / "02_modelos.ipynb"
nbf.write(nb, out)
print(f"Escrito {out}")
