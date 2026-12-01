"""Genera notebooks/03_dl_colab.ipynb (WP-9: MLP y LSTM en Colab con GPU T4, 3 semillas).

    .venv\\Scripts\\python scripts/make_notebook_03.py

El notebook usa EXACTAMENTE los mismos datos, variables y pliegues que scripts/train_models.py (este verifica el
número de filas de cada evaluación al leer el resultado). Salida: wp9_colab.json (+ modelos .keras), que se copian a
outputs/ y models/clasificador/ del repositorio.
"""
from pathlib import Path

import nbformat as nbf

ROOT = Path(__file__).resolve().parents[1]
md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell

cells = [
    md("# 03 · Redes (MLP y LSTM) en Colab T4 — WP-9\n"
       "**Antes de ejecutar:** *Entorno de ejecución → Cambiar tipo de entorno → GPU T4*.\n\n"
       "1. Sube estos 5 archivos del repositorio cuando lo pida la celda 2: `data/processed/BTCUSDT_dataset_v2.csv`, "
       "`ETHUSDT_dataset_v2.csv`, `SOLUSDT_dataset_v2.csv`, `ADAUSDT_dataset_v2.csv` y `outputs/pliegues.csv`.\n"
       "2. *Entorno de ejecución → Ejecutar todo*.\n"
       "3. Al final se descarga `wp9_colab.zip`. Copia `wp9_colab.json` a `outputs/` y los `.keras` a "
       "`models/clasificador/`; luego, en tu PC: `cd backend` y `..\\.venv\\Scripts\\python ../scripts/train_models.py`.\n\n"
       "Arquitecturas e hiperparámetros fijos de la **enmienda 1** de `docs/MODELO.md` (no se ajustan aquí). TE no está "
       "en estos archivos."),
    code("import subprocess, sys, platform, json, time, os\n"
         "gpu = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader'],\n"
         "                     capture_output=True, text=True).stdout.strip() or 'sin GPU'\n"
         "print(gpu)\nprint(subprocess.run(['nvidia-smi'], capture_output=True, text=True).stdout)\n"
         "import tensorflow as tf, numpy as np, pandas as pd, sklearn\n"
         "print('TF', tf.__version__, '| GPUs:', tf.config.list_physical_devices('GPU'))\n"
         "assert tf.config.list_physical_devices('GPU'), 'Activa la GPU T4 (Entorno de ejecución → Cambiar tipo de entorno)'"),
    code("SYMS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'ADAUSDT']\n"
         "need = [f'{s}_dataset_v2.csv' for s in SYMS] + ['pliegues.csv']\n"
         "missing = [f for f in need if not os.path.exists(f)]\n"
         "if missing:\n    from google.colab import files\n    print('Sube:', missing)\n    files.upload()\n"
         "assert all(os.path.exists(f) for f in need), f'Faltan: {[f for f in need if not os.path.exists(f)]}'"),
    md("## Datos y particiones (idénticos a `scripts/train_models.py`)"),
    code("LAGS = 20\nTECH = ['dist_sma20', 'dist_sma50', 'vol20', 'rsi14', 'macd_hist_rel', 'bb_pctb', 'atr_rel', 'vol_ratio20']\n"
         "LAG_COLS = [f'r_t-{k}' for k in range(LAGS - 1, -1, -1)]\nFEATS = LAG_COLS + TECH\n"
         "frames = []\nfor s in SYMS:\n    d = pd.read_csv(f'{s}_dataset_v2.csv'); d.insert(0, 'simbolo', s); frames.append(d)\n"
         "df = pd.concat(frames, ignore_index=True)\nassert 'TE' not in set(df.conjunto)\n"
         "df['fecha'] = df.fecha_emision.astype(str)\ndf['usable'] = df.descartada.isna() & df.tp_antes_que_sl.notna()\n"
         "pl = pd.read_csv('pliegues.csv'); pl = pl[pl.simbolo == SYMS[0]]\n"
         "tr = (df.conjunto == 'TR') & df.usable\nSPLITS = {}\nfor _, f in pl.iterrows():\n"
         "    SPLITS[f.pliegue] = (tr & (df.fecha <= f.entrenamiento_fin), tr & (df.fecha >= f.prueba_inicio) & (df.fecha <= f.prueba_fin))\n"
         "SPLITS['VA'] = (tr, (df.conjunto == 'VA') & df.usable)\n"
         "VA_ALL = df.conjunto.isin(['VA', 'purga_VA_TE']) & np.isfinite(df[FEATS]).all(axis=1)\n"
         "X, Y = df[FEATS].to_numpy('float32'), df.tp_antes_que_sl.fillna(-1).to_numpy()\n"
         "print({k: (int(a.sum()), int(b.sum())) for k, (a, b) in SPLITS.items()}, '| VA para backtest:', int(VA_ALL.sum()))"),
    md("## Modelos (enmienda 1)"),
    code("from tensorflow import keras\nfrom tensorflow.keras import layers\n\n"
         "def build(name):\n"
         "    if name == 'mlp':\n"
         "        inp = keras.Input((len(FEATS),))\n"
         "        h = layers.Dense(32, activation='relu')(inp); h = layers.Dropout(0.2)(h)\n"
         "        h = layers.Dense(16, activation='relu')(h)\n"
         "        m = keras.Model(inp, layers.Dense(1, activation='sigmoid')(h))\n"
         "    else:  # lstm: secuencia de los 20 rezagos + rama densa de las 8 técnicas\n"
         "        inp = keras.Input((len(FEATS),))\n"
         "        seq = layers.Reshape((LAGS, 1))(inp[:, :LAGS])\n"
         "        a = layers.LSTM(16)(seq)\n"
         "        b = layers.Dense(16, activation='relu')(inp[:, LAGS:])\n"
         "        h = layers.Dense(16, activation='relu')(layers.Concatenate()([a, b]))\n"
         "        m = keras.Model(inp, layers.Dense(1, activation='sigmoid')(h))\n"
         "    m.compile(optimizer=keras.optimizers.Adam(1e-3), loss='binary_crossentropy')\n"
         "    return m"),
    code("from sklearn.preprocessing import StandardScaler\n"
         "from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score, accuracy_score\n\n"
         "def scores(y, p):\n    p = np.clip(p, 1e-6, 1 - 1e-6)\n"
         "    return {'n': int(len(y)), 'brier': float(brier_score_loss(y, p)), 'logloss': float(log_loss(y, p, labels=[0, 1])),\n"
         "            'auc': float(roc_auc_score(y, p)), 'exactitud': float(accuracy_score(y, p >= 0.5))}\n\n"
         "def fit(name, seed, train_mask):\n"
         "    keras.utils.set_random_seed(seed)\n"
         "    idx = np.where(train_mask.to_numpy())[0]\n"
         "    idx = idx[np.argsort(df.fecha.to_numpy()[idx], kind='stable')]        # orden temporal\n"
         "    cut = int(len(idx) * 0.85)                                             # último 15 %: early stopping\n"
         "    sc = StandardScaler().fit(X[idx[:cut]])                                # escalador solo con entrenamiento\n"
         "    m = build(name)\n"
         "    es = keras.callbacks.EarlyStopping(patience=10, restore_best_weights=True)\n"
         "    m.fit(sc.transform(X[idx[:cut]]), Y[idx[:cut]], validation_data=(sc.transform(X[idx[cut:]]), Y[idx[cut:]]),\n"
         "          epochs=100, batch_size=64, callbacks=[es], verbose=0)\n"
         "    return m, sc"),
    md("## Entrenamiento: 2 modelos × 3 semillas × (4 pliegues + VA)"),
    code("RES = {'entorno': {'gpu': gpu, 'tensorflow': tf.__version__, 'python': platform.python_version(),\n"
         "                   'sklearn': sklearn.__version__, 'fecha_utc': pd.Timestamp.utcnow().isoformat()}, 'modelos': {}}\n"
         "for name in ('mlp', 'lstm'):\n    RES['modelos'][name] = {'semillas': {}}\n"
         "    for seed in (42, 7, 2026):\n        ev, t_train = {}, 0.0\n"
         "        for k, (trm, tem) in SPLITS.items():\n            t0 = time.perf_counter()\n"
         "            m, sc = fit(name, seed, trm)\n            t_train += time.perf_counter() - t0\n"
         "            te = tem.to_numpy()\n            p = m.predict(sc.transform(X[te]), verbose=0).ravel()\n"
         "            ev[k] = scores(Y[te].astype(int), p)\n"
         "        pva = m.predict(sc.transform(X[VA_ALL.to_numpy()]), verbose=0).ravel()   # modelo entrenado con TR\n"
         "        probs = {}\n        for s, d, q in zip(df.simbolo[VA_ALL], df.fecha[VA_ALL], pva):\n"
         "            probs.setdefault(s, {})[d] = float(q)\n"
         "        x1 = sc.transform(X[VA_ALL.to_numpy()][:1])\n        m(x1, training=False)\n        t0 = time.perf_counter()\n"
         "        for _ in range(200):\n            m(x1, training=False)\n"
         "        lat = (time.perf_counter() - t0) / 200 * 1000\n"
         "        m.save(f'{name}_seed{seed}.keras')\n"
         "        import pickle; pickle.dump(sc, open(f'{name}_seed{seed}_scaler.pkl', 'wb'))\n"
         "        RES['modelos'][name]['semillas'][str(seed)] = {'evaluaciones': ev, 'tiempo_entrenamiento_s': round(t_train, 2),\n"
         "                                                     'latencia_ms': round(lat, 3), 'parametros': int(m.count_params()),\n"
         "                                                     'probs_va': probs}\n"
         "        print(name, seed, {k: round(v['brier'], 4) for k, v in ev.items()}, f'{t_train:.0f} s')"),
    code("rows = [{'modelo': n, 'semilla': s, **{f'brier_{k}': v['brier'] for k, v in d['evaluaciones'].items()},\n"
         "         'auc_VA': d['evaluaciones']['VA']['auc'], 'entrenamiento_s': d['tiempo_entrenamiento_s'], 'latencia_ms': d['latencia_ms']}\n"
         "        for n, m in RES['modelos'].items() for s, d in m['semillas'].items()]\npd.DataFrame(rows).round(4)"),
    md("## Exportar y descargar"),
    code("json.dump(RES, open('wp9_colab.json', 'w'), indent=1)\n"
         "import zipfile, glob\nwith zipfile.ZipFile('wp9_colab.zip', 'w') as z:\n"
         "    for f in ['wp9_colab.json'] + glob.glob('*.keras') + glob.glob('*_scaler.pkl'):\n        z.write(f)\n"
         "try:\n    from google.colab import files; files.download('wp9_colab.zip')\nexcept ImportError:\n    print('Fuera de Colab: wp9_colab.zip queda en la carpeta actual')"),
]

nb = nbf.v4.new_notebook(cells=cells, metadata={
    "accelerator": "GPU", "colab": {"provenance": [], "gpuType": "T4"},
    "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
    "language_info": {"name": "python"}})
out = ROOT / "notebooks" / "03_dl_colab.ipynb"
nbf.write(nb, out)
print(f"Escrito {out}")
