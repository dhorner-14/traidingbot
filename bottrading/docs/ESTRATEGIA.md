# Estrategia: tesis, entrada, salida y ejecución

Código: `backend/app/strategy.py` (condiciones y régimen), `backend/app/execution.py` (órdenes), `sizing.py`
(tamaño) y `risk.py` (límites). Parámetros: `config/strategy.yaml` y `config/risk.yaml`. Pruebas:
`backend/tests/test_strategy.py`, `test_execution.py`, `test_sizing.py`, `test_risk_v2.py`. Las mismas reglas se
aplican en vivo (Paper), en la repetición y en el backtest.

## Tesis

**Seguimiento de tendencia con confirmación, solo long.** El modelo estima el rendimiento del día siguiente; una
señal suya solo se opera cuando el mercado ya está en una tendencia alcista ordenada y la volatilidad no está en un
pico. La idea es que el modelo, por sí solo, tiene poca capacidad predictiva (en VA la regresión lineal es un poco
peor que pronosticar cero), y que su ventaja, si existe, se concentra en tendencias, donde los movimientos siguientes
tienden a continuar.

| Régimen | ¿Funciona? | Por qué |
|---|---|---|
| Tendencia alcista con volatilidad normal | Es donde se espera ventaja | Las continuaciones son más probables y el SL por ATR queda a una distancia razonable. |
| Mercado lateral | No: cruces falsos (*whipsaw*) | El precio cruza las medias una y otra vez; cada cruce paga costos. El filtro de tendencia lo evita en parte. |
| Picos de volatilidad | No | El SL por ATR queda muy lejos (tamaño pequeño por la regla de riesgo) y los huecos atraviesan el SL. Se filtra. |
| Tendencia bajista | No se opera | Solo long: la estrategia queda en efectivo. |

**Evidencia por régimen:** el clasificador (`strategy.regime`) se guarda en cada decisión (`decisions.regime`) y el
backtest del WP-11A genera la tabla de rendimiento por régimen en VA. Con los valores de partida, en VA (26 dic 2024 –
5 dic 2025, un año bajista: comprar y mantener −24.5 %) la estrategia completa hizo **solo 4 operaciones** y terminó
en −0.72 % (`docs/COSTOS.md`). Eso confirma que el filtro deja al bot en efectivo en tendencia bajista, pero **4
operaciones no bastan para afirmar que la estrategia tiene ventaja**. La tabla por régimen en VA y en los 4 pliegues
walk-forward de TR (WP-11A) está en `docs/MODELO.md` («Resultados de las líneas base»). Con el modelo lineal actual
la estrategia no cumple el criterio pre-registrado en ningún periodo.

## Entry (condiciones objetivas)

Se entra largo solo si se cumplen **todas** (`strategy.entry_conditions`, guardadas en cada decisión como
cumplidas/incumplidas):

1. Señal del modelo: con el contrato v2 (WP-10, `modelo: clasificador` en `strategy.yaml`), probabilidad calibrada
   de «TP antes que SL» ≥ `p_min` = 0.30, que se lee del contrato (`models/clasificador/features.json`). Con el modelo
   del protocolo (`modelo: protocolo`), pronóstico > `delta` del par.
2. Cierre > SMA20 y cierre > SMA50 (tendencia de fondo alcista).
3. Volatilidad relativa (ATR14/precio) por debajo de su **percentil 80** de las últimas 100 velas.
4. Sin posición ni entrada pendiente en el par; límites de riesgo sin bloqueo; RR neto ≥ 1 (WP-4).

**Zona y tipo de orden:** orden de mercado al precio actual (≈ apertura de la vela siguiente) por defecto, o límite
en `cierre − 0.25·ATR` con vencimiento de 24 h (ver «Tipo de orden de entrada» más abajo). **Invalidación de la
entrada pendiente:** un cierre diario bajo el nivel del SL antes de llenarse la cancela.

Las condiciones son reglas deterministas: aunque el LLM proponga comprar, si alguna no se cumple no hay entrada
(prueba `test_agent_stores_conditions_and_llm_cannot_skip_them`).

**Umbrales:** SMA20/SMA50, percentil 80, 1.5/3 ATR y `delta` son **puntos de partida**. Se eligen entre candidatos
predefinidos con VA y los pliegues walk-forward de TR, con la regla 8 del pre-registro (`docs/MODELO.md`): solo
cambian si una alternativa gana en Sharpe neto en VA y en al menos 3 de 4 pliegues. La selección se hace una vez,
con el modelo elegido en el WP-9 (WP-10), se congela y se documenta aquí con la tabla que la respalda. TE no
interviene (`docs/REGISTRO_TE.md`). **Resultado del WP-10:** ninguna de las 12 combinaciones cumple la regla, así que
quedan congelados los valores de partida (tabla en `docs/MODELO.md`, «Calibración, `p_min` y estrategia
congelada»).

## Long (operación completa)

| Elemento | Regla |
|---|---|
| Señal | Pronóstico del modelo > `delta` |
| Confirmación | Tendencia (SMA20, SMA50) y volatilidad bajo su percentil 80 |
| Stop loss | 1.5·ATR14 bajo la entrada (o mínimo de 10 velas − 1 tick): es el **invalidador** de la tesis |
| Take profit | 3·ATR14 sobre la entrada (RR bruto 2; neto ≥ 1 exigido) |
| Tamaño | Riesgo fijo 1 % del patrimonio de la bolsa; Kelly fraccional desde 30 operaciones (`docs/TAMANO.md`) |
| Tiempo máximo | 10 días |
| Salida por señal | Con el clasificador **no** hay salida por señal contraria (enmienda 3): la operación termina por SL, TP, tiempo o riesgo. Con el modelo del protocolo, si deja de dar señal se vende a mercado (`contrary_signal_exit`). |

## Short: por qué solo long

El bot **no vende en corto**, y es una decisión de diseño, no una omisión:

- **Mercado:** opera el spot de MEXC, donde vender en corto no es posible sin pedir prestado el activo (margen) o usar
  futuros, que son otro producto.
- **Protocolo del curso:** prohíbe apalancamiento y ventas en corto en el agente.
- **Costos y riesgos que tendría un corto:** interés del préstamo o *funding* de los perpetuos (puede ser alto y
  cambia cada 8 h), riesgo de liquidación por margen, pérdida teóricamente ilimitada y *short squeeze* en criptos de
  menor capitalización (ADA, SOL). Nada de eso está en el modelo de costos, así que un backtest de cortos con estos
  datos sería optimista.
- **Consecuencia aceptada:** en tendencias bajistas la estrategia solo puede quedar en efectivo (preservar capital).

El código no tiene ruta de venta en corto: vender sin posición se rechaza en el riesgo y en el simulador (prueba
`test_no_short_selling_path_exists`).

## Antes de entrar: plan completo o no hay orden

Cuando el riesgo aprueba una compra, `execution.plan_entry` calcula **antes de crear cualquier orden**:

| Campo | Regla (valores de partida de `strategy.yaml`) |
|---|---|
| Precio de entrada | Mercado: precio actual. Límite: `cierre − 0.25·ATR14`, redondeado hacia abajo al tick. |
| Stop loss (SL) | `entrada − 1.5·ATR14` (modo `atr`) o mínimo de los últimos 10 lows − 1 tick (modo `swing`), redondeado hacia abajo al tick. |
| Take profit (TP) | `entrada + 3.0·ATR14`, redondeado hacia abajo al tick (conservador). |
| RR neto | `(dist_TP − c·entrada) / (dist_SL + c·entrada)`, con `c` = costo de ida y vuelta (salida supuesta a mercado). Si es **< 1**, el riesgo rechaza la entrada con el motivo «RR neto insuficiente». |
| Tamaño | Monto aprobado por el riesgo (el WP-5 lo reemplaza por riesgo fijo y Kelly fraccional). |
| Riesgo en USDT | `monto × (dist_SL/entrada + c)`: lo que se pierde si se toca el SL. |
| Invalidación | Entrada pendiente: se cancela si un **cierre diario** cae bajo el nivel del SL antes de llenarse (`status = canceled`, motivo «invalidada», distinto de vencida). Posición abierta: su invalidación es el propio SL. |

Todos estos campos se guardan en la decisión (`decisions`) y en la orden de entrada (`paper_orders`) en la misma
transacción. Si falta alguno, no hay orden (prueba `test_agent_never_creates_entry_without_full_plan`).

**Por qué ATR:** escala el SL y el TP a la volatilidad de cada par: un mismo porcentaje fijo sería demasiado estrecho
para SOL o ADA y demasiado amplio para BTC. 1.5·ATR deja el SL fuera del ruido diario típico; 3·ATR da un RR bruto
de 2, que con los costos del perfil académico queda cerca de 1.9 neto (> 1). Son puntos de partida: se ajustan solo
con VA o walk-forward en TR y se congelan (regla 4).

## Tipo de orden de entrada

`entry_order_type: market` (valor actual). Justificación: el modelo decide una vez al día; perder la entrada por no
llenarse cuesta más que el ahorro de una orden límite (en el perfil académico maker y taker cuestan lo mismo, así que
el ahorro sería solo el spread y el deslizamiento: ≈ 0.07 % por lado). Además, una orden límite bajo el precio se
llena con más probabilidad justo cuando el precio cae (selección adversa). La alternativa `limit` está implementada
y probada (maker, vencimiento a 24 h e invalidación) y se compara en el WP-11A antes de congelar la elección.

## Después de entrar: bracket/OCO

Al llenarse la entrada se crean dos órdenes enlazadas por `oco_id`: un **stop** en el SL (se ejecuta a mercado:
taker + spread + deslizamiento) y un **take profit** límite en el TP (maker). Al llenarse una, la otra se cancela.

| Situación | Regla |
|---|---|
| La vela toca SL y TP | Gana el **SL** (criterio conservador: no se sabe el orden dentro de la vela). |
| La vela abre más allá del SL (hueco) | Llenado a la **apertura**, no al SL. |
| La vela abre por encima del TP | Llenado a la apertura (mejor precio para una orden límite de venta). |
| Una entrada límite se llena y la misma vela perfora el SL | Se asume la salida por SL en esa vela (conservador). |
| Orden creada después del cierre de una vela | No puede llenarse con esa vela (evita llenados ficticios; aplica también a posiciones heredadas). |
| Llenados parciales | Una entrada se llena como máximo con el 10 % (`fill_participation`) del volumen de la vela; el resto sigue pendiente hasta su vencimiento y el bracket sigue a la cantidad llenada. Precio medio de entrada = costo de entrada / cantidad. |
| Vencimiento | Una entrada límite vence a las 24 h; si vence antes del cierre de una vela, ya no se evalúa con ella (`status = expired`). |

**Cuándo se evalúan:** las entradas pendientes solo con velas cerradas (así el camino en vivo y el backtest dan lo
mismo, WP-22). Las salidas por SL/TP además se revisan en vivo cada 5 minutos con el precio del ticker.

## Prioridad de salidas

1. Salida forzada por riesgo o kill switch (WP-6).
2. Stop loss.
3. Take profit.
4. Señal contraria del modelo.
5. Tiempo máximo (10 días).

Los cierres por SL, TP, tiempo y riesgo no consultan al LLM y están permitidos aunque haya un bloqueo de riesgo
activo (reducen el riesgo).

## Posiciones heredadas

Una posición abierta antes de que existiera este motor (sin SL/TP) recibe un bracket con el ATR vigente alrededor de
su precio medio de entrada en la siguiente vela, y queda registrado el evento `legacy_position_protected`.
