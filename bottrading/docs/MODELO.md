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

### Enmienda 1 — 2026-11-30, antes de entrenar cualquier candidato del WP-9

Precisa detalles que el pre-registro dejó abiertos. Se commitea sola, antes de la primera corrida del WP-9.

- **Un modelo para los 4 pares** (datos apilados), con las 28 variables del WP-8. Todas son relativas (rendimientos,
  distancias, %b, ATR/precio), así que no dependen de la escala de precio. Motivo: con un modelo por par, el primer
  pliegue tendría solo unas 600 filas.
- **Pliegues del modelo apilado:** se usan las fechas de `outputs/pliegues.csv` del primer par. Cada fila de
  cualquier par cae en entrenamiento, purga o prueba según su fecha de emisión.
- **Hiperparámetros fijos, no se ajustan:**
  - Regresión logística L2 con C = 1, sobre variables escaladas.
  - `HistGradientBoostingClassifier` con max_depth 3, learning_rate 0.05, max_iter 200, l2 1.0 y
    min_samples_leaf 50.
  - MLP: Dense(32, relu), Dropout(0.2), Dense(16, relu), salida sigmoide.
  - LSTM: LSTM(16) sobre la secuencia de los 20 rezagos y Dense(16) sobre las 8 técnicas. Las dos ramas se
    concatenan y siguen Dense(16) y la salida sigmoide.
  - Las dos redes usan Adam 1e-3, lotes de 64 y hasta 100 épocas, con *early stopping* (paciencia 10) sobre el
    último 15 % del entrenamiento, en orden temporal. Se entrenan con las semillas 42, 7 y 2026.
- **Métricas:**
  - Exactitud con umbral 0.5.
  - «Brier medio» = media de las 5 evaluaciones (4 pruebas de pliegue + VA). Su error estándar = desviación estándar
    de esas 5 / √5.
  - Error estándar del PnL en VA: *block bootstrap* (bloques de 10 días, 2 000 remuestreos) de los rendimientos
    diarios del patrimonio total.
- **Umbral común para el PnL del WP-9:** `p_min` = 0.30 para todos los candidatos (centro de la grilla del WP-10).
  El valor definitivo se elige en el WP-10 con la regla 8.
- **Backtest:** las probabilidades de VA de cada candidato salen del modelo entrenado solo con TR (sin la purga) y
  pasan al mismo `Agent` (estrategia y riesgo de `config/`, perfil `academico`). Las redes se entrenan en Colab, que
  exporta sus probabilidades. Así el backtest local es idéntico para todos y no necesita TensorFlow.

### Enmienda 2 — 2026-11-30, antes de calibrar o elegir `p_min` (WP-10)

- **Calibración separada de VA:** el modelo elegido en el WP-9 se reentrena con las filas de TR hasta el 80 % de
  sus fechas. Luego se descartan `GAP_DIAS` = 20 emisiones, y el calibrador se ajusta con el 20 % final de TR. VA no
  interviene en el calibrador, solo en `p_min` y en la estrategia. El modelo que se usa en VA, en el bot y en TE es
  ese par (modelo del 80 % + calibrador), ambos congelados.
- **Método:** Platt (regresión logística sobre el logit de la probabilidad). Se elige porque tiene 2 parámetros:
  la isotónica, con unas 1 200 filas de calibración, se sobreajusta con facilidad. La isotónica se reporta solo
  como comparación y no se usa.
- **Diagrama de confiabilidad:** 10 cuantiles de probabilidad predicha en VA, más Brier y ECE (error de calibración
  esperado, ponderado por bin), antes y después de calibrar.
- **`p_min`:** candidatos {0.20, 0.25, 0.30, 0.35, 0.40}. Gana el de mayor Sharpe neto en el backtest de VA (mismo
  `Agent`, perfil `academico`), entre los que tengan **al menos 5 operaciones cerradas** en VA. Si ninguno llega a
  5, se fija 0.30 y se declara que no hay base empírica para el umbral. En el informe se marca, junto al diagrama,
  la probabilidad de equilibrio de la operación (`p* = (L + c)/(W + L)` con las distancias de SL/TP y el costo de
  ida y vuelta).
- **Estrategia (regla 8):** con el `p_min` elegido, se comparan las 12 combinaciones de SL/TP {1.5/3, 2/4, 1/2} ATR
  × filtros del WP-7 {sí, no} × entrada {mercado, límite} contra los valores de partida (1.5/3, sí, mercado), en VA
  y en las pruebas de los 4 pliegues. En cada pliegue, el modelo y el calibrador se ajustan con la misma división
  80/20 de su entrenamiento. Una alternativa reemplaza a la de partida solo si tiene mayor Sharpe neto en VA **y**
  en al menos 3 de los 4 pliegues. Si varias cumplen, gana la de mayor Sharpe en VA. Un Sharpe indefinido (sin
  operaciones) cuenta como peor que cualquier valor definido.

### Enmienda 3 — 2026-11-30: salida alineada con la etiqueta (decisión del usuario, **posterior a ver VA**)

- **Qué cambia:** con el clasificador (contrato v2) se elimina la salida por «señal contraria». Una posición abierta
  solo se cierra por riesgo o kill switch, SL, TP o tiempo máximo (10 días). Con el modelo de regresión del protocolo
  (contrato v1) la salida por señal contraria se mantiene. Se controla con `contrary_signal_exit` en
  `config/strategy.yaml`.
- **Por qué:** la etiqueta `tp_antes_que_sl` mide si una operación mantenida hasta SL, TP o 10 días termina en TP.
  Cerrarla cuando la probabilidad del día siguiente baja de `p_min` gestiona una operación distinta de la que el
  modelo evalúa. La justificación es de coherencia, no de resultado.
- **Transparencia:** se decidió **después** de ver en VA que las 6 operaciones terminaban por señal contraria a los
  1–2 días (hallazgo del WP-10). VA queda, por lo tanto, usado dos veces para la estrategia, y el informe final lo
  declara. TE sigue sin tocarse.
- **Procedimiento:** se vuelve a correr `scripts/calibrate.py` sin cambiar nada más: mismo calibrador (no depende de
  la salida), misma grilla de `p_min` y de estrategia, y mismas reglas de la enmienda 2. Las tablas anteriores
  quedan en el historial de git (commit `d81f4d8`).

## Resultados de las líneas base (WP-11A)

<!-- LINEAS_BASE:INICIO -->
Generado por `scripts/run_baselines.py` el 2026-11-30 (commit `35a31ab + cambios locales sin commitear`), sin LLM, 1000 corridas de azar. Capital inicial 50000 USDT en 4 bolsas.

### Resumen (perfil `academico`)

| Periodo | Días | Modelo | Comprar y mantener | Cruce SMA10/30 | Azar: mediana | Percentil del modelo | p-valor (azar) | Operaciones del modelo | Exposición media del modelo |
|---|---|---|---|---|---|---|---|---|---|
| VA (2024-12-26 a 2025-12-05) | 345 | -0.72 % | -24.54 % | -1.33 % | -0.04 % | 1.6 | 0.984 | 4 | 0.08 % |
| F1 (2022-04-25 a 2022-12-19) | 239 | -0.29 % | -70.22 % | -0.76 % | -0.44 % | 61.0 | 0.3906 | 14 | 0.36 % |
| F2 (2022-12-20 a 2023-08-15) | 239 | 2.09 % | 56.34 % | 2.16 % | 0.34 % | 94.3 | 0.0579 | 29 | 1.33 % |
| F3 (2023-08-16 a 2024-04-10) | 239 | -0.56 % | 252.53 % | 0.76 % | 0.11 % | 6.3 | 0.9371 | 5 | 0.23 % |
| F4 (2024-04-11 a 2024-12-05) | 239 | -0.20 % | 44.83 % | -0.51 % | 0.02 % | 28.5 | 0.7153 | 8 | 0.25 % |

### Criterio pre-registrado, verificación preliminar (perfil principal)

Condiciones (a) a (c) del pre-registro. El *block bootstrap* de (a) se agrega en el WP-11B; aquí (a) solo compara los valores puntuales.

| Periodo | (a) Rend. > comprar y mantener | (a) Sharpe > comprar y mantener | (b) Percentil ≥ 95 frente al azar | (c) Rend. > 0 | ¿Cumple? |
|---|---|---|---|---|---|
| VA | sí | no | no | no | **no** |
| F1 | sí | sí | no | no | **no** |
| F2 | no | sí | no | sí | **no** |
| F3 | no | no | no | no | **no** |
| F4 | no | no | no | no | **no** |

### Detalle por estrategia (perfil principal)

| Periodo | Estrategia | Rend. neto | Sharpe | Drawdown máx. | Operaciones | Acierto (IC 95 %) | Profit factor | Costos USDT |
|---|---|---|---|---|---|---|---|---|
| VA | Modelo | -0.72 % | -0.91 | 0.96 % | 4 | 25.00 % [4.6, 69.9] | 0.04 | 20.14 |
| VA | Comprar y mantener | -24.54 % | -0.06 | 48.57 % | 4 | 0.00 % [0, 49] | 0.00 | 149.11 |
| VA | Cruce SMA10/30 | -1.33 % | -1.66 | 1.41 % | 8 | 12.50 % [2.2, 47.1] | 0.17 | 33.12 |
| F1 | Modelo | -0.29 % | -0.58 | 0.56 % | 14 | 35.71 % [16.3, 61.2] | 0.56 | 52.27 |
| F1 | Comprar y mantener | -70.22 % | -1.74 | 70.22 % | 4 | 0.00 % [0, 49] | 0.00 | 110.24 |
| F1 | Cruce SMA10/30 | -0.76 % | -2.01 | 0.81 % | 4 | 0.00 % [0, 49] | 0.00 | 14.82 |
| F2 | Modelo | 2.09 % | 1.70 | 0.61 % | 29 | 65.52 % [47.3, 80.1] | 3.82 | 203.24 |
| F2 | Comprar y mantener | 56.34 % | 1.47 | 31.34 % | 4 | 100.00 % [51, 100] | — | 217.95 |
| F2 | Cruce SMA10/30 | 2.16 % | 1.31 | 1.01 % | 20 | 60.00 % [38.7, 78.1] | 2.52 | 109.07 |
| F3 | Modelo | -0.56 % | -1.77 | 0.56 % | 5 | 0.00 % [0, 43.4] | 0.00 | 52.03 |
| F3 | Comprar y mantener | 252.53 % | 3.33 | 22.05 % | 4 | 100.00 % [51, 100] | — | 384.92 |
| F3 | Cruce SMA10/30 | 0.76 % | 0.77 | 1.13 % | 10 | 50.00 % [23.7, 76.3] | 1.91 | 79.03 |
| F4 | Modelo | -0.20 % | -0.43 | 0.78 % | 8 | 37.50 % [13.7, 69.4] | 0.72 | 43.36 |
| F4 | Comprar y mantener | 44.83 % | 1.23 | 33.39 % | 4 | 100.00 % [51, 100] | — | 208.15 |
| F4 | Cruce SMA10/30 | -0.51 % | -1.70 | 0.52 % | 3 | 0.00 % [0, 56.2] | 0.00 | 15.58 |

### Por perfil de costos (rendimiento neto)

| Periodo | Perfil | Modelo | Comprar y mantener | Cruce SMA10/30 | p-valor modelo vs azar |
|---|---|---|---|---|---|
| VA | `protocolo` | -0.71 % | -24.39 % | -1.32 % | 0.984 |
| VA | `academico` | -0.72 % | -24.54 % | -1.33 % | 0.984 |
| VA | `mexc_verificar` | -0.71 % | -24.47 % | -1.33 % | 0.984 |
| F1 | `protocolo` | -0.24 % | -70.16 % | -0.76 % | 0.3926 |
| F1 | `academico` | -0.29 % | -70.22 % | -0.76 % | 0.3906 |
| F1 | `mexc_verificar` | -0.27 % | -70.19 % | -0.76 % | 0.3926 |
| F2 | `protocolo` | 1.67 % | 56.65 % | 2.38 % | 0.1898 |
| F2 | `academico` | 2.09 % | 56.34 % | 2.16 % | 0.0579 |
| F2 | `mexc_verificar` | 2.27 % | 56.50 % | 2.28 % | 0.0579 |
| F3 | `protocolo` | -0.61 % | 253.23 % | 0.88 % | 0.9451 |
| F3 | `academico` | -0.56 % | 252.53 % | 0.76 % | 0.9371 |
| F3 | `mexc_verificar` | -0.54 % | 252.88 % | 0.82 % | 0.9371 |
| F4 | `protocolo` | -0.15 % | 45.12 % | -0.51 % | 0.7123 |
| F4 | `academico` | -0.20 % | 44.83 % | -0.51 % | 0.7153 |
| F4 | `mexc_verificar` | -0.17 % | 44.97 % | -0.51 % | 0.7133 |

### Por régimen (perfil principal; régimen del día de decisión, los 4 pares juntos)

| Periodo | Régimen | Días·par | Rend. diario medio del activo | Modelo: operaciones / acierto / rend. medio | Cruce: operaciones / acierto / rend. medio |
|---|---|---|---|---|---|
| VA | alcista/alta | 63 | 0.04 % | 0 / — / — | 2 / 0.00 % / -10.18 % |
| VA | alcista/normal | 411 | 0.08 % | 0 / — / — | 0 / — / — |
| VA | bajista/alta | 290 | 0.05 % | 0 / — / — | 1 / 0.00 % / -7.96 % |
| VA | bajista/normal | 370 | -0.20 % | 0 / — / — | 2 / 50.00 % / 2.94 % |
| VA | lateral/alta | 60 | -0.15 % | 0 / — / — | 1 / 0.00 % / -11.86 % |
| VA | lateral/normal | 186 | 0.18 % | 4 / 25.00 % / -5.66 % | 2 / 0.00 % / -7.77 % |
| F1 | alcista/normal | 120 | -0.68 % | 6 / 33.30 % / -0.85 % | 0 / — / — |
| F1 | bajista/alta | 177 | -0.48 % | 0 / — / — | 1 / 0.00 % / -0.98 % |
| F1 | bajista/normal | 532 | -0.28 % | 0 / — / — | 3 / 0.00 % / -10.46 % |
| F1 | lateral/alta | 15 | 1.10 % | 0 / — / — | 0 / — / — |
| F1 | lateral/normal | 112 | -0.84 % | 8 / 37.50 % / -0.73 % | 0 / — / — |
| F2 | alcista/alta | 46 | -0.14 % | 0 / — / — | 0 / — / — |
| F2 | alcista/normal | 401 | 0.07 % | 18 / 55.60 % / -0.14 % | 13 / 61.50 % / 1.33 % |
| F2 | bajista/alta | 43 | 1.67 % | 0 / — / — | 0 / — / — |
| F2 | bajista/normal | 290 | 0.19 % | 0 / — / — | 2 / 0.00 % / -0.82 % |
| F2 | lateral/alta | 29 | 0.60 % | 0 / — / — | 0 / — / — |
| F2 | lateral/normal | 147 | 0.43 % | 11 / 81.80 % / 4.08 % | 5 / 80.00 % / 11.73 % |
| F3 | alcista/alta | 300 | 0.25 % | 0 / — / — | 0 / — / — |
| F3 | alcista/normal | 297 | 1.09 % | 1 / 0.00 % / -1.09 % | 1 / 100.00 % / 15.22 % |
| F3 | bajista/alta | 5 | 1.56 % | 0 / — / — | 0 / — / — |
| F3 | bajista/normal | 235 | 0.08 % | 0 / — / — | 4 / 50.00 % / 3.01 % |
| F3 | lateral/alta | 33 | 1.02 % | 0 / — / — | 0 / — / — |
| F3 | lateral/normal | 86 | 0.53 % | 4 / 0.00 % / -2.08 % | 5 / 40.00 % / -0.28 % |
| F4 | alcista/alta | 33 | 2.28 % | 0 / — / — | 0 / — / — |
| F4 | alcista/normal | 287 | 0.07 % | 1 / 0.00 % / -3.74 % | 2 / 0.00 % / -7.46 % |
| F4 | bajista/alta | 83 | 0.75 % | 0 / — / — | 0 / — / — |
| F4 | bajista/normal | 324 | 0.06 % | 0 / — / — | 0 / — / — |
| F4 | lateral/alta | 39 | 0.04 % | 0 / — / — | 1 / 0.00 % / -0.54 % |
| F4 | lateral/normal | 190 | 0.17 % | 7 / 42.90 % / -0.54 % | 0 / — / — |
<!-- LINEAS_BASE:FIN -->

**Lectura (las cifras están en las tablas de arriba, generadas por código):**

- **El modelo actual no supera la línea base según el criterio pre-registrado en ningún periodo** (tabla
  «Criterio pre-registrado»). Gana a comprar y mantener solo en los periodos bajistas (VA y F1), y lo hace por quedarse
  casi todo el tiempo en efectivo, no por acertar: en esos periodos su rendimiento sigue siendo negativo. En los
  periodos alcistas (F2, F3, F4) queda muy por debajo.
- **Frente al azar** el modelo no es distinguible (ningún percentil llega a 95). En VA queda por debajo de casi todas
  las corridas al azar.
- **La exposición es muy baja** (riesgo fijo del 1 % por operación con SL a 1.5·ATR y filtros de tendencia), así que
  la diferencia de rendimiento frente a comprar y mantener mide sobre todo cuánto capital está invertido. Por eso el
  pre-registro también exige Sharpe y percentil frente al azar, que no dependen del tamaño.
- **Costos:** los tres perfiles dan casi lo mismo, porque las posiciones son pequeñas. Los costos no explican el
  resultado: falta señal.
- **Régimen:** las pocas operaciones del modelo caen en regímenes laterales o alcistas, como pide la tesis del WP-7.
  El cruce de medias (sin filtros) pierde en casi todos los regímenes de VA y F1, y sus peores operaciones en VA
  están en volatilidad alta y en mercado lateral, como predice la tesis (cruces falsos).
- **Qué sigue:** el WP-9 entrena con la etiqueta `tp_antes_que_sl` y las 28 variables. La selección del WP-9 y la de
  `p_min` y la estrategia (WP-10) siguen las reglas 7 y 8 del pre-registro. Si el modelo elegido tampoco cumple, el
  informe final lo dirá.

## Comparación de modelos (WP-9)

<!-- MODELOS:INICIO -->
Generado por `scripts/train_models.py` el 2026-11-30 (commit `6cc7814 + cambios locales sin commitear`). Modelo apilado de los 4 pares, etiqueta `tp_antes_que_sl`, 28 variables. PnL: backtest en VA con el mismo `Agent`, perfil `academico`, `p_min` = 0.3. Redes: pendientes (Colab T4).

| Modelo | Semillas | Brier medio ± SE (4 pliegues + VA) | Brier VA | Log-loss VA | AUC VA | AUC medio pliegues | Exactitud VA | PnL neto VA ± SE | Sharpe VA | Operaciones VA | Parámetros | Entrenamiento (s) | Latencia (ms) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| tasa_base | 1 | 0.1437 ± 0.0214 | 0.1255 | 0.4199 | 0.500 | — | 0.856 | 0.00 % ± 0.00 | — | 0 | 1 | 0.01 | 0.003 |
| logistica | 1 | 0.1380 ± 0.0193 | 0.1217 | 0.4010 | 0.647 | 0.609 | 0.856 | -0.19 % ± 0.25 | -0.43 | 7 | 29 | 0.11 | 0.220 |
| hgb | 1 | 0.1428 ± 0.0201 | 0.1305 | 0.4227 | 0.611 | 0.584 | 0.838 | 0.42 % ± 1.05 | 0.44 | 20 | 2674 | 1.08 | 3.994 |

**Regla de selección (pre-registro 7 + enmienda 1):** elegibles = logistica; dentro de 1 SE del mejor en Brier y PnL = logistica. **Elegido: logistica** (el más simple dentro de 1 error estándar del mejor en Brier medio y en PnL neto de VA).

**Provisional:** faltan la MLP y la LSTM (Colab T4, `notebooks/03_dl_colab.ipynb`). La selección se vuelve a calcular al agregar `outputs/wp9_colab.json`.
<!-- MODELOS:FIN -->

**Lectura (cifras en la tabla de arriba, generada por código):**

- Solo la **regresión logística** mejora el Brier de la tasa base en VA. Esa mejora es pequeña, y su AUC en VA
  (≈ 0.65) indica que ordena algo mejor que el azar, pero con poca separación. El *gradient boosting*, con unas 100
  veces más parámetros, queda peor que la tasa base en VA (se sobreajusta a TR) y no es elegible.
- **El PnL en VA es casi nulo para todos los candidatos** y queda dentro de su error estándar: una mejora de
  probabilidad tan pequeña no se convierte todavía en ganancia neta. El umbral definitivo y la calibración son del
  WP-10, y el veredicto frente a las líneas base, con bootstrap y TE, es del WP-11B.
- **Costo:** la logística entrena en una fracción de segundo y responde en menos de 1 ms, con 29 parámetros. Si las
  redes de Colab no la superan por más de 1 error estándar, la regla elige la logística. No hace falta el modelo más
  complejo.
- El modelo elegido se exporta en `models/clasificador/` (`model.pkl` y `contract.json` con su sha256). Todavía no
  reemplaza al modelo del protocolo en el bot. Esa integración, con calibración y verificación de hash, es el WP-10.

## Calibración, `p_min` y estrategia congelada (WP-10)

<!-- CALIBRACION:INICIO -->
Generado por `scripts/calibrate.py` el 2026-11-30 (commit `5e7b00d`), modelo `logistica`. Calibrador ajustado con TR desde 2024-02-11 hasta 2024-12-05 (1196 filas); el modelo usa TR hasta 2024-01-21. Gráfica: `docs/evidencia/calibracion_va.png`.

![Confiabilidad en VA](evidencia/calibracion_va.png)

| Probabilidades en VA | Brier | ECE |
|---|---|---|
| Sin calibrar | 0.1217 | 0.0448 |
| Platt (la que se usa) | 0.1205 | 0.0384 |
| Isotónica (solo comparación) | 0.1220 | 0.0456 |

| Decil | p media (Platt) | Frecuencia real | Filas |
|---|---|---|---|
| 1 | 0.062 | 0.038 | 130 |
| 2 | 0.100 | 0.092 | 130 |
| 3 | 0.117 | 0.077 | 130 |
| 4 | 0.132 | 0.092 | 130 |
| 5 | 0.147 | 0.108 | 130 |
| 6 | 0.162 | 0.208 | 130 |
| 7 | 0.180 | 0.146 | 130 |
| 8 | 0.201 | 0.238 | 130 |
| 9 | 0.233 | 0.246 | 130 |
| 10 | 0.296 | 0.192 | 130 |

Probabilidad de equilibrio de la operación de partida: p* ≈ 0.346 (SL/TP por ATR con ATR/precio mediano de VA 0.058 y costo de ida y vuelta 0.340 %; no incluye las salidas por tiempo).

### `p_min` en VA (estrategia de partida)

| p_min | Rend. neto | Sharpe | Operaciones | Acierto | Elegible (≥ 5 op.) |
|---|---|---|---|---|---|
| 0.20 | -0.51 % | -1.07 | 4 | 25.00 % | no |
| 0.25 | -0.67 % | -1.50 | 4 | 0.00 % | no |
| 0.30 | -0.19 % | -0.42 | 7 | 28.57 % | sí |
| 0.35 | -0.13 % | -0.35 | 6 | 16.67 % | sí |
| 0.40 | -0.21 % | -0.85 | 2 | 50.00 % | no |

**`p_min` congelado = 0.35** (mayor Sharpe neto en VA entre los candidatos con ≥ 5 operaciones). Queda en el contrato (`models/clasificador/features.json`), no en el código.

### Estrategia (regla 8, con `p_min` = 0.35): Sharpe neto

| SL/TP (ATR) | Filtros WP-7 | Entrada | VA | F1 | F2 | F3 | F4 | Gana en VA | Pliegues ganados | Reemplaza |
|---|---|---|---|---|---|---|---|---|---|---|
| 1.5/3 (partida) | sí | market | -0.35 (6) | — (0) | — (0) | — (0) | -0.68 (15) | no | 0 | no |
| 1.5/3 | sí | limit | 1.06 (5) | — (0) | — (0) | — (0) | -1.40 (3) | sí | 0 | no |
| 1.5/3 | no | market | -0.35 (6) | — (0) | — (0) | — (0) | -1.22 (8) | no | 0 | no |
| 1.5/3 | no | limit | 1.06 (5) | — (0) | — (0) | — (0) | -1.40 (3) | sí | 0 | no |
| 2/4 | sí | market | -0.35 (6) | — (0) | — (0) | — (0) | -0.65 (15) | sí | 1 | no |
| 2/4 | sí | limit | 1.06 (5) | — (0) | — (0) | — (0) | -1.40 (3) | sí | 0 | no |
| 2/4 | no | market | -0.35 (6) | — (0) | — (0) | — (0) | -1.22 (8) | sí | 0 | no |
| 2/4 | no | limit | 1.06 (5) | — (0) | — (0) | — (0) | -1.40 (3) | sí | 0 | no |
| 1/2 | sí | market | -0.20 (6) | — (0) | — (0) | — (0) | -0.61 (15) | sí | 1 | no |
| 1/2 | sí | limit | 1.21 (5) | — (0) | — (0) | — (0) | -1.39 (3) | sí | 0 | no |
| 1/2 | no | market | -0.20 (6) | — (0) | — (0) | — (0) | -1.38 (8) | sí | 0 | no |
| 1/2 | no | limit | 1.21 (5) | — (0) | — (0) | — (0) | -1.39 (3) | sí | 0 | no |

Entre paréntesis, las operaciones cerradas. **Ninguna alternativa cumple la regla: se congelan los valores de partida** (1.5/3 ATR, filtros, mercado).
<!-- CALIBRACION:FIN -->

**Lectura (cifras en las tablas de arriba, generadas por código):**

- **Calibración:** Platt baja ligeramente el Brier y el ECE en VA. El diagrama muestra probabilidades bien ordenadas
  hasta ≈ 0.25. El decil más alto está sobreestimado: predice ≈ 0.30 y en la realidad ocurre ≈ 0.19. La isotónica
  no mejora a Platt (se reporta solo como comparación).
- **El umbral queda por encima de casi todas las predicciones:** la probabilidad de equilibrio de la operación
  (≈ 0.35) es mayor que la frecuencia real de TP de cualquier decil de VA. El modelo no identifica días en los que
  la operación tenga esperanza positiva. Con `p_min` = 0.35 se opera muy poco (6 operaciones en VA) y en los
  pliegues F1–F3 no se opera nada.
- **`p_min` = 0.35** se eligió con la regla de la enmienda 2. Su resultado en VA sigue siendo negativo.
- **Estrategia:** ninguna alternativa gana en VA y en 3 de 4 pliegues, así que se congelan los valores de partida.
- **Hallazgo (sin aplicar):** con el modelo v2 congelado, las 6 operaciones de VA terminan por **señal contraria**
  a los 1–2 días: la probabilidad del día siguiente baja de `p_min` y la regla «si el modelo deja de dar señal, se
  vende» cierra la posición. Por eso cambiar SL/TP casi no mueve el resultado. Esa salida no está alineada con la
  etiqueta, que supone mantener la operación hasta SL, TP o 10 días. Corregirla ahora sería cambiar la estrategia
  después de ver VA, fuera de la grilla pre-registrada. Queda como decisión del usuario: una enmienda 3 que lo
  justifique antes de cualquier corrida nueva, o dejarlo así y reportarlo.
- **Verificación de integración:** el modelo cargado desde `models/clasificador/` (que calcula sus variables con las
  velas y comprueba sus hashes) reproduce exactamente el backtest con las probabilidades precalculadas: −0.13 %,
  Sharpe −0.35, 6 operaciones.
