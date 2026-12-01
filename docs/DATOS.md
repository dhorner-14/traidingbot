# Datos: velas, temporalidades, zona horaria y huecos (WP-24)

## Fuente

Datos públicos de MEXC Spot: `/api/v3/klines`, `/api/v3/ticker/price`, `/api/v3/depth` y `/api/v3/exchangeInfo`
(lista blanca de `backend/app/mexc.py`; cualquier otra ruta se bloquea antes de salir a la red). No requieren clave.

## Temporalidades

| Uso | Intervalo | Configuración |
|---|---|---|
| **Decisiones** | `1d`: el clasificador se entrenó con velas diarias | `decision_interval: 1d` en `config/strategy.yaml`. Otro valor no arranca. |
| Gráfico y VWAP intradía | `1d`, `4h`, `60m`, `15m` | `display_intervals` |

- **Intervalos de MEXC:** verificados contra la API el 2026-11-30. `1d`, `4h`, `60m` y `15m` responden; **`1h` no
  existe** (MEXC usa `60m` y responde «Invalid interval», código −1121).
- **Paso de cada vela:** `mexc.INTERVAL_MS` da la duración de cada intervalo. Se usa para separar las velas cerradas
  y para validar la serie.
- **El gráfico no decide:** cambiar la temporalidad del gráfico (`GET /api/candles?interval=`) no toca decisiones ni
  la base (prueba `test_chart_interval_changes_without_affecting_decisions`). Con velas intradía, el gráfico agrega
  un **VWAP de un día** (6 velas de 4 h, 24 de 60 min o 96 de 15 min).
- **Fuentes solo diarias:** la demo y los CSV del backtest solo tienen velas diarias. En ellas, el gráfico intradía
  responde 503 con un mensaje claro.
- **Idempotencia:** la clave incluye el intervalo: `processed_v2(mode, symbol, interval, open_time)`, migración 12.
  Las marcas anteriores se copiaron como `1d` y la tabla `processed` original se conserva sin uso: las migraciones
  nunca borran.

## Zona horaria

Todo en **UTC**: `open_time` y `close_time` en milisegundos UTC, y fechas de vela (`candle_date`) en UTC. Una vela
diaria va de 00:00 a 24:00 UTC. La UI indica «UTC» en las temporalidades intradía.

**Nota histórica:** en BTC y ETH, MEXC abría las velas diarias a las **16:00 UTC hasta el 2018-08-22** y a las
**00:00 UTC desde el 2018-08-23** (las primeras 302 velas). Es anterior a TR (que empieza en 2020-07-28), así que no
afecta a modelos ni backtests. Queda documentado en la tabla de limpieza (`outputs/limpieza.csv`,
`docs/MODELO.md`).

## Solo velas cerradas

- `MexcClient.closed_candles` descarta cualquier vela con `open_time + paso > ahora`, es decir, la vela en curso.
- El agente decide con la última vela **cerrada** y se niega a operar con datos de más de `max_data_age_hours`
  (evento `stale_data`).
- La prueba de mutación del futuro (`tests/test_consistency.py`) altera las velas posteriores, agrega una vela
  abierta y comprueba que la decisión no cambia.

## Huecos y velas inválidas

**Política: no se rellenan.** `validate_candles` rechaza cualquiera de estos casos, con el paso del intervalo:

- velas duplicadas o desordenadas;
- OHLC incoherente;
- precios no finitos o no positivos, o volumen negativo;
- **cualquier hueco** (la serie debe avanzar exactamente un intervalo por vela).

Entonces se registra el evento `invalid_candles` y ese par no decide en ese ciclo: se omite la vela y el bot espera
datos completos. En la repetición, la falta de historia detiene el replay con un mensaje. En los datos históricos
del notebook, los dos huecos de 1 día (BTC 2019-03-20, ETH 2019-03-13) son anteriores a TR y quedan en la tabla de
limpieza.

Pruebas con velas de 4 h (`tests/test_timeframes.py`): vela abierta excluida, hueco, duplicado, intervalo no
soportado, idempotencia por intervalo y migración.
