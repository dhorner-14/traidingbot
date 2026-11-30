# Modelo: objetivo, etiqueta, ventanas y validación

Código: `backend/app/dataset.py` (probado en `backend/tests/test_dataset.py`). Generación: `scripts/build_dataset.py`.
Notebook: `notebooks/02_modelos.ipynb`. Evidencia: `outputs/limpieza.csv`, `outputs/pliegues.csv`,
`docs/evidencia/limpieza.json`, `docs/evidencia/etiquetas.json`.

## Datos y limpieza

Velas diarias de MEXC Spot (BTC, ETH, SOL, ADA contra USDT), descargadas y limpiadas en `avance1_mexc.ipynb`. La tabla
de limpieza (`outputs/limpieza.csv`) se genera comparando la serie cruda con la limpia:

| Problema | Encontrado | Tratamiento |
|---|---|---|
| Duplicados, desorden, nulos, precios ≤ 0, OHLC incoherente | 0 en los cuatro pares | Se habrían eliminado (fila) u ordenado. |
| Vela abierta al descargar | 1 por par | Excluida: solo velas cerradas. |
| Volumen cero | 0 | Se conservaría y se cuenta. |
| Huecos de calendario | 1 día en BTC (2019-03-20) y en ETH (2019-03-13) | No se rellenan; son anteriores a TR. |
| Cambio de hora de apertura | BTC y ETH: 16:00 UTC hasta 2018-08-22, 00:00 UTC desde 2018-08-23 | Documentado (WP-24); anterior a TR. |
| Atípicos (\|z robusto\| > 8 del log-rendimiento) | 4–7 por par (p. ej. 2020-03-12, 2021-05-19, FTX 2022-11-09) | Se conservan y se marcan: son movimientos reales; quitarlos haría el backtest optimista. |

## Objetivo y etiqueta

Emisión **t** = vela diaria t cerrada. La decisión se toma al cierre de t y se ejecuta a la apertura de t+1 (igual
que el agente en la repetición).

- **`y = C(t+1)/C(t) − 1`**: objetivo del protocolo de la práctica (regresión). Se conserva.
- **`tp_antes_que_sl`** (clasificación, decisión abierta nº 4): se simula una entrada larga a la apertura de t+1 con
  el SL y el TP que calcula `execution.plan_entry` (1.5·ATR14 y 3·ATR14 de `config/strategy.yaml`) y se gestiona
  vela a vela con `execution.on_bar`, **las mismas funciones que usa el bot** (prueba
  `test_label_uses_the_bot_order_engine`). Vale **1** si el TP se toca antes que el SL dentro de `max_hold_days` = 10
  velas y **0** si se toca antes el SL o se cumple el tiempo máximo. Si una vela toca ambos niveles cuenta como SL
  (regla conservadora del WP-4).
- **Operaciones sin resolución:** si faltan velas futuras para cubrir las 10 velas, la fila queda sin etiqueta y se
  descarta (nunca se rellena). Con la purga descrita abajo esto no ocurre dentro de TR ni de VA.
- También se guarda `ret_neto_operacion` (rendimiento neto de costos del perfil activo de esa operación simulada) y
  la causa de salida (`take_profit`, `stop_loss`, `tiempo`).

**Por qué se alinea con la regla de trading:** el bot entra largo, protege con SL/TP por ATR y sale por tiempo a
los 10 días. Lo que importa para el PnL no es si mañana sube, sino si la operación que el bot abriría termina en TP.
La etiqueta mide exactamente eso con el mismo motor de órdenes y los mismos niveles. Es desbalanceada (≈ 18 % de
TP en TR, ≈ 15 % en VA; `docs/evidencia/etiquetas.json`), por eso se evalúa con Brier, log-loss y PnL neto, no con
exactitud.

## Variables (solo pasado)

28 por emisión, todas con información hasta el cierre de t (`dataset.feature_matrix`):

- `r_t-19 … r_t-0`: 20 rezagos de rendimiento simple (protocolo; `LAGS = 20`).
- `dist_sma20`, `dist_sma50`, `vol20`, `rsi14`, `macd_hist_rel` (histograma MACD / precio), `bb_pctb` (%b de
  Bollinger 20, 2), `atr_rel` (ATR14 / precio), `vol_ratio20` (volumen / su SMA20), con los indicadores verificados
  del WP-2.

`test_features_use_only_the_past` comprueba que las variables de la fila i no cambian si se altera el futuro. Las
primeras filas sin historia suficiente (SOL al inicio de TR) se descartan como «calentamiento».

## Ventanas, separación y pliegues

`GAP_DIAS = max(LAGS, max_hold_days) = max(20, 10) = 20`.

- **Particiones** (de `outputs/tabla_particiones.csv`, por fecha de emisión): TR 2020-07-28 a 2024-12-25, VA 2024-12-26
  a 2025-12-05, TE 2025-12-06 a 2026-11-16.
- **Purga entre conjuntos:** se descartan las últimas `GAP_DIAS` emisiones de TR (`purga_TR_VA`) y de VA
  (`purga_VA_TE`). Así, el horizonte de 10 días de la etiqueta de la última fila de TR termina antes de VA, y el de
  VA termina antes de TE. Filas utilizables por par: TR 2020-07-28 a 2024-12-05, VA 2024-12-26 a 2025-11-15. Se
  conservan las verificaciones del protocolo (`max(TR) < min(VA)`), en el notebook con `assert`.
- **TE no está en el conjunto de datos de modelos**: `build_dataset.py` solo carga velas que abren antes del inicio
  de TE. Sus filas se construyen una sola vez en la evaluación final (WP-11B, `docs/REGISTRO_TE.md`).
- **Walk-forward dentro de TR:** 4 pliegues expansivos (`dataset.expanding_folds`). El primero entrena con el 40 %
  inicial de TR y el resto se divide en 4 bloques de prueba de 239 emisiones. Entre cada entrenamiento y su prueba se
  descartan 20 emisiones. Las fechas, los tamaños y la verificación automática de no traslape
  (`dataset.overlap_violations`: horizonte de la etiqueta y ventana de 20 rezagos) están en `outputs/pliegues.csv`.
  Como referencia trivial, las filas `wp8-*-tasa_base-F*` de `outputs/experimentos.csv` guardan el Brier de predecir
  la tasa de TP del entrenamiento.
- **Escalador por pliegue:** `dataset.fit_scaler_in_fold` ajusta el `StandardScaler` solo con el entrenamiento de cada
  pliegue (prueba `test_scaler_is_refit_per_fold_with_train_only`; demostración en la sección 6 del notebook). Para el
  modelo final, el escalador se ajusta solo con TR (sin purga).
