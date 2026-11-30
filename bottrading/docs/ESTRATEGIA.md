# Estrategia: reglas de entrada, salida y ejecución

> Las secciones de tesis, condiciones de entrada por régimen y justificación de solo long se completan en el WP-7.
> Este documento ya describe las reglas de ejecución del WP-4, que el bot aplica igual en vivo, en la repetición y en
> el backtest. Código: `backend/app/execution.py`; parámetros: `config/strategy.yaml`; pruebas:
> `backend/tests/test_execution.py`.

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
