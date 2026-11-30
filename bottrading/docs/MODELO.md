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

## Pre-registro (WP-11A) — escrito el 2026-11-29, antes de entrenar o evaluar cualquier modelo nuevo

Este apartado se commitea **solo**, antes de las corridas del WP-11A (líneas base), del WP-9 (modelos) y del WP-10
(calibración). No se modifica después: cualquier cambio posterior se agrega como «enmienda» con fecha y motivo, y no
puede apoyarse en resultados de TE.

**Qué ya se vio antes de esta fecha (transparencia):** el modelo del protocolo (regresión lineal sobre 20 rezagos)
se evaluó en VA en los WP-1 a WP-7 (último: −0.72 % con 4 operaciones; comprar y mantener −24.5 %). No es un
candidato del WP-9 (los candidatos usan la etiqueta `tp_antes_que_sl`). TE se tocó una vez por error y se descartó
(`docs/REGISTRO_TE.md`).

1. **Línea base principal:** **comprar y mantener** (decisión del usuario): 100 % del capital de cada bolsa comprado a
   la apertura del primer día del periodo y vendido al último cierre, con los mismos costos. Líneas base
   secundarias: **azar** y **cruce de medias SMA10/SMA30**.
2. **Métricas:** rendimiento neto de costos sobre el capital inicial (perfil `academico`, 0.10 % por lado más spread y
   deslizamiento) y Sharpe de los rendimientos diarios del patrimonio total (anualizado con √365). Secundarias:
   drawdown máximo, operaciones, acierto con IC de Wilson, profit factor, exposición. Los perfiles `protocolo` y
   `mexc_verificar` se reportan como sensibilidad y **no** se usan para elegir nada.
3. **Periodos:** selección con VA (2024-12-26 a 2025-12-05) y con las pruebas de los 4 pliegues de TR
   (`outputs/pliegues.csv`); TE (2025-12-06 a 2026-11-16) una sola vez al final, con todo congelado (WP-11B).
4. **Criterio de éxito** (se evalúa en TE y se reporta también en VA y en los pliegues). El modelo «supera a la línea
   base» solo si se cumplen las tres condiciones:
   a. rendimiento neto y Sharpe mayores que comprar y mantener, con *block bootstrap* (bloques de 10 días, 10 000
      remuestreos) del rendimiento diario excedente: IC 95 % por encima de 0 y p < 0.05;
   b. percentil ≥ 95 frente al azar (p-valor empírico `(1 + #{azar ≥ modelo}) / (1 + N)` < 0.05);
   c. rendimiento neto > 0. En un periodo bajista, quedarse en efectivo le gana a comprar y mantener sin que eso sea
      rentabilidad; por eso (c) es obligatoria.
   Si no se cumplen, el informe lo dice con las cifras.
5. **Azar:** Monte Carlo de 1 000 corridas (semilla 42). En cada una y por par se abren las mismas N operaciones que
   abrió el modelo, en días elegidos al azar sin solaparse, con las duraciones y los montos de las operaciones reales
   del modelo (permutados), compra a la apertura y venta a la apertura del día de salida, con los mismos costos.
6. **Cruce de medias:** señal de compra si SMA10 > SMA30 al cierre y de venta si SMA10 ≤ SMA30. Corre en el **mismo
   `Agent`** (motor de órdenes, SL/TP, tamaño y riesgo) que el modelo, con los filtros de tendencia del WP-7 apagados
   (el cruce ya es una regla de tendencia).
7. **Regla de selección de modelo (WP-9):** candidatos en orden de complejidad: tasa base < regresión logística L2 <
   `HistGradientBoostingClassifier` < MLP < LSTM. Misma etiqueta, mismas variables y mismos pliegues para todos.
   a. Se calcula el Brier medio en las 4 pruebas de pliegue y en VA, con su error estándar entre pliegues.
   b. Son elegibles los modelos cuyo Brier en VA sea menor que el de la tasa base. Si ninguno lo es, se declara que
      no hay señal predictiva y se reporta así.
   c. Entre los elegibles se elige el **más simple** cuyo Brier medio quede dentro de 1 error estándar del mejor **y**
      cuyo PnL neto en VA (backtest con costos, mismo `p_min`) quede dentro de 1 error estándar del mejor (error
      estándar del PnL: bootstrap de bloques de 10 días).
   d. La MLP y la LSTM se entrenan en Colab T4 con 3 semillas; cuenta la media de las 3.
8. **Umbrales:** `p_min` se elige en VA entre {0.20, 0.25, 0.30, 0.35, 0.40} (WP-10) maximizando el Sharpe neto.
   Los parámetros de la estrategia (`sl/tp` en {1.5/3, 2/4, 1/2} ATR, filtros del WP-7 sí/no, entrada a mercado o
   límite) se quedan en sus valores de partida, salvo que una alternativa gane en Sharpe neto en VA **y** en al
   menos 3 de los 4 pliegues. Se eligen una vez y se congelan en `config/strategy.yaml` con la tabla de respaldo.
9. **Regla de reentrenamiento (WP-11B):** estado `degradado` si el Brier móvil de 60 días supera 1.25 veces el de VA
   durante 2 semanas seguidas, o si el PSI frente a TR supera 0.25 en 2 o más variables. Entonces se reentrena con el
   mismo walk-forward, se crea una versión nueva y se corre 30 días en sombra (Paper, sin reemplazar la versión
   activa) antes de activarla.
