# Indicadores técnicos

Implementación: `backend/app/indicators.py` (funciones puras, sin E/S). Verificación: `backend/tests/test_indicators.py`
compara cada indicador con una **biblioteca independiente** sobre una serie sintética fija de 300 velas, con
tolerancia **1e-6** (la diferencia real observada es del orden de 1e-12). Las referencias se generan una sola vez con
`scripts/make_indicator_fixtures.py` (TA-Lib 0.8.3 y `ta`) y se versionan en `tests/fixtures/`, así que el CI no
necesita esas bibliotecas.

Reglas comunes: salida de la misma longitud que la entrada; NaN donde no hay historia suficiente; cada valor en *t*
usa solo datos hasta *t* (prueba de «mutación del futuro» incluida para los siete indicadores).

| Indicador | Fórmula y parámetros | Referencia | Por qué se usa | Dónde sirve | Limitación |
|---|---|---|---|---|---|
| **SMA(n)** | media simple de los últimos n cierres (n = 20, 50) | TA-Lib `SMA` | Tendencia de fondo y filtro de régimen (cierre sobre SMA20 y SMA50). | Tendencias ordenadas. | Rezago de n/2 velas; da señales falsas en mercados laterales. |
| **EMA(n)** | semilla = SMA de los primeros n; luego α = 2/(n+1) | TA-Lib `EMA` | Base del MACD; reacciona antes que la SMA. | Tendencias con aceleración. | Más sensible al ruido. |
| **RSI de Wilder (14)** | ganancias y pérdidas suavizadas con Wilder (semilla SMA, luego (prev·13 + x)/14); RSI = 100 − 100/(1 + G/P) | TA-Lib `RSI` | Mide la fuerza del movimiento reciente: evita entrar largo en sobrecompra extrema. | Laterales (reversión) y para filtrar entradas tardías en tendencia. | En tendencias fuertes permanece en sobrecompra mucho tiempo. **Casos límite:** sin pérdidas = 100; sin ganancias ni pérdidas = 50 (definido así para un mercado plano). |
| **MACD (12, 26, 9)** | línea = EMA12 − EMA26; señal = EMA9 de la línea; histograma = línea − señal | EMAs de TA-Lib (exacto) y `MACDEXT` de TA-Lib (converge desde la vela 150) | Confirma el impulso y el cambio de tendencia. | Tendencias de semanas. | Rezago doble; muchos cruces en laterales. **Nota:** `MACDEXT` de TA-Lib siembra la EMA rápida en la vela 25 y la definición estándar en la 11; la diferencia es solo de semilla y desaparece (prueba de convergencia). |
| **Bandas de Bollinger (20, 2)** | media = SMA20; bandas = media ± 2·σ con σ **poblacional** (ddof = 0, como TA-Lib); ancho = 4σ/media | TA-Lib `BBANDS` | Mide la volatilidad relativa; el ancho sirve para detectar compresión o expansión. | Detectar régimen de volatilidad. | Supone una distribución aproximadamente simétrica; las criptos tienen colas gruesas. |
| **ATR de Wilder (14)** | rango verdadero TR = máx(H − L, \|H − C₋₁\|, \|L − C₋₁\|) desde la segunda vela; Wilder con semilla SMA | TA-Lib `ATR` | Escala el stop loss y el take profit a la volatilidad del par (WP-4) y el tamaño de la posición (WP-5). | Todos los regímenes. | Es simétrico: no distingue entre volatilidad al alza y a la baja. |
| **VWAP móvil (20)** | Σ(precio típico × volumen) / Σ volumen en 20 velas; precio típico = (H + L + C)/3 | `ta.volume.VolumeWeightedAveragePrice` | Precio «justo» ponderado por volumen: referencia para la zona de entrada. | Mercados con volumen fiable. | Con velas **diarias** solo aproxima al VWAP de sesión (que es intradía); el WP-24 permite uno con velas de 1 h. Sin volumen en la ventana devuelve NaN. |

## Uso en el modelo

`features.py` **no cambia**: el contrato del modelo vigente (`models/<SIMBOLO>/features.json`) sigue usando los 20
rendimientos rezagados. Agregar estos indicadores al vector del modelo exige actualizar el contrato y reentrenar
(Avance 5 del curso, WP-8/WP-9). Por ahora los indicadores alimentan la estrategia (WP-4, WP-7), la interfaz (WP-18)
y la instantánea que reciben los agentes (WP-13).
