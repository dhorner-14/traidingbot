# Tamaño de posición

Código: `backend/app/sizing.py`; parámetros: sección `sizing` de `config/risk.yaml`; pruebas:
`backend/tests/test_sizing.py`. El LLM no interviene en el tamaño.

## Unidad de riesgo

El riesgo de una operación es lo que se pierde si se toca el SL, incluidos los costos de ida y vuelta, como fracción
del monto: **r = dist_SL/entrada + c**. Arriesgar una fracción **f** del patrimonio de la bolsa equivale a un monto
de **f · patrimonio / r**.

## Regla

1. **Riesgo fijo** mientras haya menos de **30** operaciones cerradas: f = 1 % del patrimonio de la bolsa.
   Con 30 o más ya hay muestra para estimar el acierto con un intervalo razonable (ver `docs/METRICAS.md`).
2. **Kelly fraccional** desde 30 operaciones:
   - p_inf = cota **inferior** del intervalo de Wilson al 95 % del acierto (no el acierto puntual: castiga la
     incertidumbre);
   - b = ganancia neta media / pérdida neta media;
   - f* = p_inf − (1 − p_inf)/b;
   - f = min(½ · f*, 2 %). **Si f* ≤ 0, la operación no se abre** («expectativa negativa»).
3. **Topes siempre:** el monto final es el mínimo entre el monto por riesgo, el efectivo, el margen de exposición
   total, `max_order_notional` (12 500 USDT), el monto con riesgo máximo en el SL (2 % del patrimonio de la bolsa) y
   el tope aprobado por el módulo de riesgo. La decisión guarda cuál fue el tope activo.
4. **Sin sesgo de futuro:** solo cuentan las operaciones cerradas en velas anteriores a la que se decide (prueba
   `test_agent_sizing_uses_only_past_trades`).

Cada decisión de entrada guarda `sizing_method` (`riesgo_fijo` o `kelly`) y `sizing_detail` (f, f*, p_inf, b,
número de operaciones y tope activo).

## Por qué ½ Kelly sobre la cota inferior

Kelly completo maximiza el crecimiento solo si p y b se conocen con exactitud; con estimaciones ruidosas produce
caídas muy grandes. Usar la mitad y, además, la cota inferior del acierto deja un margen doble frente al error de
estimación. El techo de 2 % evita que una racha corta dispare el tamaño.
