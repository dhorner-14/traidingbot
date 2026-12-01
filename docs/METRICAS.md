# Métricas de desempeño

Implementación única en `backend/app/metrics.py` (funciones puras). Las usan el backtest
(`backtest._metrics`), los scripts y `GET /api/metrics?mode=live|replay&symbol=`; el panel «Desempeño» de la UI solo
formatea lo que devuelve la API. Pruebas: `backend/tests/test_metrics.py`.

| Métrica | Definición | Notas |
|---|---|---|
| Operación | Venta ejecutada (cierra la posición); su resultado es el `pnl` **neto** de comisiones, spread y deslizamiento. | Las liquidaciones manuales cuentan. |
| Acierto (win rate) | operaciones con pnl > 0 / operaciones | Sin operaciones: **no definido** (no 0 %). |
| Intervalo de Wilson (95 %) | centro = (p + z²/2n)/(1 + z²/n); margen = z·√(p(1−p)/n + z²/4n²)/(1 + z²/n), z = 1.96 | Prueba: 8 de 10 → [0.4902, 0.9433]. |
| Expectativa | pnl neto medio por operación (USDT); en múltiplos de R cuando hay SL (WP-4) | |
| Profit factor | ganancia bruta / pérdida bruta de las operaciones | Sin pérdidas: no definido. |
| RR neto | ganancia neta media / pérdida neta media | |
| Drawdown máximo | máx. (pico − valor)/pico del patrimonio, con su duración en velas (del pico a la recuperación o al final) | |
| Sharpe | media/desv. de los rendimientos diarios del patrimonio × √365, tasa libre 0 | √365 porque cripto opera todos los días. |
| Exposición | fracción de velas con posición abierta | |
| Costos totales | comisiones + spread + deslizamiento de todas las ejecuciones | Desglose por componente (WP-1). |
| Acierto de equilibrio | p* = (L + c)/(W + L) con W y L brutos y c de ida y vuelta | Ver `docs/COSTOS.md`. |

**Muestra pequeña:** con menos de 30 operaciones la API devuelve `muestra_pequena: true` y la UI muestra una
advertencia; en ese caso hay que leer el intervalo de Wilson, no el valor puntual.
