# Ejecución realista y consistencia backtest ↔ Paper (WP-22)

## Mismas reglas en el backtest y en Paper

El backtest (`backtest.py`, `CsvMexc`/`StaticMexc`) y el camino en vivo usan el **mismo** `Agent.process_candle`, el
mismo motor de órdenes (`execution.py`), el mismo tamaño, el mismo riesgo y los mismos costos.

- **Ventana de velas:** la repetición pasa ahora exactamente las mismas `MIN_HISTORY` = 120 velas que el camino en
  vivo. Antes pasaba una ventana creciente; los indicadores con semilla (EMA, Wilder) podían diferir en decimales.
- **Prueba dorada** (`tests/test_consistency.py::test_golden_backtest_and_live_paths_are_identical`): una misma
  secuencia de velas recorre dos caminos:
  - (a) la repetición;
  - (b) el camino en vivo, con un `FakeMexc` que entrega las velas una a una, el ticker igual a la apertura
    siguiente y el reloj justo después de cada cierre.

  Los dos producen **decisiones, ejecuciones y PnL idénticos**, con compras y ventas.
- **Sin datos futuros ni vela en curso** (`test_future_mutation_does_not_change_the_decision_at_t`): con el
  clasificador congelado y velas reales de BTC, tras decidir la vela *t* se alteran todas las velas posteriores. Solo
  se conserva la apertura de *t+1*, que es el precio de ejecución conocido al decidir. También se agrega una vela
  «abierta» al final. La decisión de *t* no cambia en ninguno de estos datos:
  - la decisión, la probabilidad y las 28 variables;
  - el hash de las velas;
  - SL, TP, tamaño, riesgo, RR, condiciones, régimen e invalidación.

  En vivo, `MexcClient.closed_candles` excluye además la vela del día en curso (`test_mexc.py`).

## Deslizamiento supuesto contra medido

- **Supuesto (modelo de costos, `config/risk.yaml`):** medio spread de 2 pb + deslizamiento fijo de 5 pb = 7 pb por
  lado en cada ejecución a mercado.
- **Medido en vivo:**
  - Cada ejecución a mercado en Paper consulta el libro público (`/api/v3/depth`, verificado: responde hasta 2 000
    niveles por lado) y calcula el VWAP de llenado para su monto.
  - Se guardan `ref_mid`, `vwap_fill`, `slip_real_bps` y `slip_assumed_bps` (migración 11).
  - El backtest no consulta el libro (`test_backtest_does_not_measure_the_book`).
- **`slippage_model`:**
  - `fixed` (por defecto): el costo es el supuesto y el real solo se mide.
  - `book` (solo en vivo): el costo de mercado de la entrada sale del libro (VWAP contra medio) en lugar del fijo
    (`test_live_fills_record_measured_slippage`).
- **Reporte:** `GET /api/execution/report` da, por lado y en total, n, media, p50, p75 y p95 del medido junto al
  supuesto.
- **Muestreo con montos reales:** `scripts/measure_slippage.py` produce `docs/evidencia/deslizamiento_libro.json`
  y la tabla del README. Con 12 muestras por par:
  - el p75 de la entrada típica de los cuatro pares es 3.4 pb;
  - en BTC, ETH y SOL lo medido queda muy por debajo del supuesto;
  - **ADA es la excepción:** con la entrada típica su p95 es 10.3 pb, por encima del supuesto, y con la bolsa
    completa la media llega a 13 pb.
- **Calibración del backtest:**
  - Regla: deslizamiento fijo = **máximo entre el supuesto actual y el p75 medido menos el medio spread**. Nunca más
    optimista que lo supuesto.
  - Con la medición actual el resultado es 5 pb, así que `config/risk.yaml` no cambia y el backtest sigue siendo
    conservador para BTC, ETH y SOL.
  - Limitación declarada: el deslizamiento es uno solo para todos los pares. Un valor por par (más alto en ADA)
    queda como mejora futura, y no se hace antes de TE para no reabrir la configuración congelada.
- **Ejecuciones Paper en vivo medidas hasta hoy:** 0. El bot en vivo tenía una sola posición, abierta antes de esta
  medición. El reporte se llena con cada ejecución nueva.
