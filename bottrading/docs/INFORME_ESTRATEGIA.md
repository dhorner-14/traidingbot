# Informe de la estrategia (entregable nº 3)

Generado por `scripts/build_strategy_report.py` el 2026-11-30 (commit `67d0e49`). Las tablas salen de la configuración congelada y de corridas con el mismo `Agent` del bot; no se escribieron a mano. Detalle y justificación: `docs/ESTRATEGIA.md`, `docs/RIESGO.md`, `docs/TAMANO.md`, `docs/COSTOS.md`, `docs/MODELO.md`.

## 1. Tesis

**Seguimiento de tendencia con confirmación, solo long.** Un clasificador calibrado estima la probabilidad de que una entrada larga toque el TP antes que el SL; solo se opera si además el mercado está en tendencia alcista ordenada y la volatilidad no está en un pico. Funciona (si funciona) en tendencias ordenadas; falla en mercados laterales (cruces falsos) y en picos de volatilidad, donde el SL por ATR queda lejos. En tendencia bajista el bot queda en efectivo.

## 2. Reglas (leídas de `config/strategy.yaml`, `config/risk.yaml` y del contrato del modelo)

| Elemento | Regla |
|---|---|
| Señal | Probabilidad calibrada «TP antes que SL» ≥ `p_min` = 0.3 (modelo `logistica-platt-2026-11-30`) |
| Confirmación | Cierre > SMA20 y > SMA50; ATR14/precio ≤ percentil 80% de 100 velas |
| Entrada | Orden `market` a la apertura siguiente (límite opcional a cierre − 0.25·ATR, vence en 24 h) |
| Stop loss | entrada − 1.5·ATR14 (redondeado al tick); es el invalidador de la tesis |
| Take profit | entrada + 3.0·ATR14; RR neto mínimo 1.0 con costos de ida y vuelta |
| Invalidación | Entrada pendiente: se cancela si un cierre diario cae bajo el SL antes de llenarse. Posición: el SL. |
| Tamaño | Riesgo fijo 1.0% del patrimonio de la bolsa hasta 30 operaciones; luego Kelly × 0.5 sobre la cota inferior de Wilson, tope 2% |
| Tiempo máximo | 10 días |
| Salida por señal contraria | no (enmienda 3: la operación termina por SL, TP, tiempo o riesgo) |
| Riesgo del portafolio | pérdida diaria 3%, drawdown diario 4%, drawdown máximo 15%, 3 posiciones, 3 pérdidas seguidas, kill switch |
| Short | No hay: spot de MEXC, el protocolo prohíbe cortos, y sus costos (préstamo, funding, liquidación) no están modelados (`docs/ESTRATEGIA.md`). |

## 3. Costos

Perfil principal `academico`: maker 0.10%, taker 0.10%, medio spread 2 pb y deslizamiento 5 pb por lado → costo de ida y vuelta a mercado 0.340%. Deslizamiento medido con el libro real: `docs/EJECUCION.md`.

## 4. Métricas en VA con comisiones, spread y deslizamiento (2024-12-26 a 2025-12-05, 345 días × 4 pares)

| Métrica | Estrategia congelada | Comprar y mantener |
|---|---|---|
| Rendimiento neto | 0.71 % | -24.54 % |
| Sharpe (diario, √365) | 0.56 | -0.06 |
| Drawdown máximo | 0.98 % | 48.57 % |
| Operaciones cerradas | 11 | 4 (una por par) |
| Acierto (IC 95 % de Wilson) | 54.5 % [28.0 %, 78.7 %] | — |
| Acierto de equilibrio | 38.4 % | — |
| Profit factor | 1.68 | — |
| Expectativa por operación | 32.16 USDT | — |
| Costos pagados | 71.42 USDT (comisiones 44.36, spread 7.73, deslizamiento 19.33) | 149.11 USDT |
| Muestra pequeña (< 30 operaciones) | sí | — |
| Salidas por motivo | stop_loss: 4, take_profit: 3, tiempo: 4 | — |

### Sensibilidad a los costos (misma estrategia y periodo)

| Perfil | Rend. neto estrategia | Costos | Comprar y mantener |
|---|---|---|---|
| `protocolo` | 0.82 % | 28.10 USDT | -24.39 % |
| `academico` | 0.71 % | 71.42 USDT | -24.54 % |
| `mexc_verificar` | 0.77 % | 47.27 USDT | -24.47 % |

## 5. Walk-forward en TR y selección (de `docs/evidencia/calibracion.json`)

`p_min` elegido en VA con la regla pre-registrada: **0.3** (mayor Sharpe neto en VA entre los candidatos con ≥ 5 operaciones).

| Periodo | Sharpe neto | Operaciones |
|---|---|---|
| VA | 0.56 | 11 |
| F1 | 1.30 | 2 |
| F2 | — | 0 |
| F3 | — | 0 |
| F4 | -2.34 | 8 |

### Acierto fuera de muestra (operaciones ganadoras, netas de costos)

VA y las pruebas de los 4 pliegues walk-forward de TR, con la estrategia congelada. Las ganadoras se derivan del acierto y del número de operaciones de cada periodo en `docs/evidencia/calibracion.json`.

| Periodo | Ganadoras / cerradas | Acierto | IC 95 % (Wilson) |
|---|---|---|---|
| VA | 6 / 11 | 54.5% | [28.0 %, 78.7 %] |
| F1 | 2 / 2 | 100.0% | [34.2 %, 100.0 %] |
| F2 | 0 / 0 | — | sin operaciones |
| F3 | 0 / 0 | — | sin operaciones |
| F4 | 2 / 8 | 25.0% | [7.1 %, 59.1 %] |
| **Total** | **10 / 21** | **47.6%** | **[28.3 %, 67.6 %]** |

La cota inferior del intervalo total (28.3%) indica el acierto mínimo plausible fuera de muestra. Ser rentable exige además superar el acierto de equilibrio (sección 4): en un pliegue con acierto inferior a ese umbral la estrategia pierde aunque gane una parte de sus operaciones.

## 6. Rendimiento por régimen (VA, modelo del protocolo; de `docs/evidencia/lineas_base.json`)

| Régimen | Días·par | Rend. diario medio del activo | Operaciones | Rend. medio por operación |
|---|---|---|---|---|
| alcista/alta | 63 | 0.043 % | 0 | — |
| alcista/normal | 411 | 0.078 % | 0 | — |
| bajista/alta | 290 | 0.048 % | 0 | — |
| bajista/normal | 370 | -0.197 % | 0 | — |
| lateral/alta | 60 | -0.149 % | 0 | — |
| lateral/normal | 186 | 0.184 % | 4 | -5.66 % |

## 7. Lectura honesta

- Con todos los costos incluidos, la estrategia congelada opera muy poco en VA y su resultado no es estadísticamente distinguible de cero: la muestra es pequeña (ver la fila «Muestra pequeña»).
- Ganarle a comprar y mantener en un año bajista refleja sobre todo el tiempo en efectivo, no una ventaja.
- En los pliegues walk-forward de TR la estrategia casi no opera o pierde (sección 5).
- La evaluación única en TE, con *block bootstrap* contra cada línea base, está pendiente (WP-11B) y se reportará sea cual sea el resultado. Hasta entonces **no se afirma rentabilidad**.
