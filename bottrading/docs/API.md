# API del bot (Paper)

Backend FastAPI en `backend/app/main.py`. Todas las rutas `/api/*`, salvo `/api/health`, exigen la cabecera
`X-API-Key`. No existe ninguna ruta de órdenes reales (prueba `test_no_real_order_routes_exist`).

## Rutas REST

Autenticación: «clave» = cabecera `X-API-Key` (401 si falta o es incorrecta; 429 tras `AUTH_FAIL_LIMIT` fallos por
IP y minuto). Todas las rutas validan parámetros y cuerpos con Pydantic (422). La prueba
`tests/test_api_docs.py` compara esta tabla con `app.openapi()` y **falla si falta o sobra una ruta**.

| Método | Ruta | Autenticación | Parámetros / cuerpo | Respuesta | Errores |
|---|---|---|---|---|---|
| GET | `/api/health` | no | — | `{ok, status, trading_mode: "paper"}` | — |
| GET | `/api/status` | clave | `mode=live\|replay` | estado, patrimonio, bolsas, riesgo, LLM y modelos | 401, 422, 429 |
| POST | `/api/start` | clave | — | estado del bot | 401, 429, 503 |
| POST | `/api/pause` | clave | — | estado del bot | 401, 429 |
| POST | `/api/stop` | clave | — | estado del bot | 401, 429 |
| POST | `/api/kill` | clave | `mode`; cuerpo `{reason}` (≤ 200) | bloqueos activos; cancela entradas pendientes, deja SL/TP | 401, 422, 429 |
| POST | `/api/rearm` | clave | `mode`; cuerpo `{confirm: "REARMAR"}` | bloqueos reiniciados | 401, 422 (sin confirmación), 429 |
| GET | `/api/candles` | clave | `symbol`, `interval=1d`, `limit` 30–500, `mode` | OHLCV + SMA20, Bollinger, RSI, MACD, ATR + marcadores + SL/TP | 401, 422, 429, 503 |
| GET | `/api/risk/status` | clave | `mode` | límites, valores actuales, bloqueos, kill switch, racha | 401, 422, 429 |
| POST | `/api/liquidate` | clave | `mode` | ventas Paper de todas las posiciones | 401, 422, 429, 503 |
| POST | `/api/cycle/run` | clave | — | un ciclo de decisión ahora (velas cerradas) | 401, 429, 503 |
| POST | `/api/replay/run` | clave | cuerpo `{steps 1–120, use_llm, reset, symbols}` | repetición histórica (modo `replay`) | 401, 422, 429, 503 |
| GET | `/api/decisions` | clave | `mode`, `symbol`, `limit` 1–1000 | decisiones (más recientes primero) | 401, 422, 429 |
| GET | `/api/decisions/{decision_id}` | clave | — | decisión + `agent_trace` + condiciones + prompts + órdenes | 401, 404, 429, 500 (JSON corrupto) |
| GET | `/api/execution/report` | clave | `mode` | deslizamiento supuesto vs medido con el libro (n, media, p50, p75, p95 por lado) | 401, 422, 429 |
| GET | `/api/audit/verify` | clave | — | `{ok, n, ultimo_hash}` o `{ok: false, primer_id_roto, motivo}` | 401, 429 |
| GET | `/api/audit/export` | clave | `format=jsonl\|csv`, `from`, `to` | bitácora con el hash final | 401, 422, 429 |
| GET | `/api/orders` | clave | `mode`, `symbol`, `limit` | ejecuciones Paper | 401, 422, 429 |
| GET | `/api/equity` | clave | `mode`, `symbol`, `limit` | serie de patrimonio | 401, 422, 429 |
| GET | `/api/metrics` | clave | `mode`, `symbol` | métricas con costos (WP-3) | 401, 422, 429 |
| GET | `/api/events` | clave | `limit` | eventos y errores recientes | 401, 422, 429 |
| PUT | `/api/config/risk` | clave | cuerpo `RiskUpdate` (límites con rangos validados, `cost_profile`) | configuración guardada; evento `risk_config_changed` | 401, 422, 429 |
| GET | `/api/llm/health` | clave | — | `{disponible, modelo_descargado, latencia_ms, failure_mode, …}` | 401, 429 |
| POST | `/api/llm/chat` | clave | cuerpo `{messages}` (1–10, roles system/user/assistant) | texto del LLM. **Deshabilitado por defecto** (404). | 401, 404, 422, 429, 503 |
| WS | `/ws` | primer mensaje `auth` | ver «Tiempo real» | canales `status`, `price`, `decision`, `order`, `event` | cierre 4401, 4429 |

Formato de error: `{"detail": "<mensaje en español con la causa y cómo resolverlo>"}` (modelo `ErrorOut` en OpenAPI).
La documentación interactiva está en `http://127.0.0.1:8000/docs`.

## Reintentos y errores

| Dependencia | Política | Si se agota |
|---|---|---|
| MEXC (REST público) | 3 intentos: espera de 1 s y luego 2 s (`mexc.MexcClient`). Un HTTP 429 de MEXC se registra como límite. | `MexcUnavailable` → el ciclo pausa las decisiones nuevas (evento `dependency_failure`); la API responde 503 |
| Ollama | `timeout_s` = 20 por llamada y `deadline_s` = 60 en total por decisión, con reintentos y esperas incluidos (WP-15) | `fallback` (por defecto): respaldo conservador, el bot sigue; `pause`: pausa decisiones nuevas. Las salidas proceden siempre. |
| Autenticación | 10 fallos por IP y minuto (`AUTH_FAIL_LIMIT`), compartido con `/ws` | 429 (REST) o cierre 4429 (WebSocket) |
| Datos atrasados | velas con más de `max_data_age_hours` | no se opera ese par; evento `stale_data` |
| Velas inválidas | duplicadas, desordenadas, OHLC incoherente, vela abierta | evento `invalid_candles`; no se decide con ellas |

Códigos: **401** sin clave o clave incorrecta · **404** recurso inexistente o proxy deshabilitado · **422** validación ·
**429** demasiados intentos · **500** dato corrupto en la base · **503** dependencia externa caída.

## Validación de órdenes

**No existe ningún endpoint de órdenes.** La única forma de crear una orden es el ciclo del agente, y ninguna ruta
apunta a órdenes reales de MEXC: `mexc.py` usa una lista blanca de rutas públicas y bloquea cualquier otra antes de
enviarla (WP-0B). Cada orden Paper se valida en dos capas:

| Capa | Qué valida | Pruebas |
|---|---|---|
| `risk.py` (veto vinculante) | Bot activo, bloqueos y kill switch, datos frescos, exposición total y por par, pérdida diaria, drawdown diario y máximo, posiciones abiertas, racha de pérdidas, sin ventas sin posición (solo long) | `test_risk_v2.py`, `test_core.py`, `test_strategy.py::test_no_short_selling_path_exists` |
| `execution.plan_entry` | SL, TP e invalidación antes de crear la orden; RR neto ≥ 1 con costos; tick de precio (`price_tick`); tamaño (WP-5) | `test_execution.py`, `test_sizing.py` |
| `paper.PaperBroker` | Saldo suficiente, monto mínimo (`min_notional`), paso de cantidad (`qty_step`), costos maker/taker + spread + deslizamiento | `test_core.py`, `test_costs.py`, `test_agent.py::test_06_insufficient_balance_is_rejected_and_logged` |
| Consejo LLM | Solo confirma o veta entradas; no puede crear órdenes ni cambiar tamaños | `test_hierarchy.py` |

## Tiempo real: WebSocket `/ws` (WP-19)

**Autenticación:** la clave **no va en la URL**, porque quedaría en los logs del servidor y del proxy. El primer
mensaje del cliente debe ser:

```json
{"type": "auth", "key": "<API_KEY>"}
```

| Situación | Resultado |
|---|---|
| El primer mensaje no llega en 5 s | Cierre con código **4401** |
| El primer mensaje no es `auth` o la clave es incorrecta | Cierre con código **4401** y evento `ws_auth_failed` (sin la clave) |
| Clave en la URL (`/ws?key=…`) | Se ignora: igual exige el mensaje `auth` |
| Demasiados intentos fallidos desde la IP | Cierre con código **4429**. El límite (`AUTH_FAIL_LIMIT` por minuto) es compartido con la API REST. |

Tras autenticar, el servidor envía `{"type": "hello", "data": {"channels": [...], "heartbeat_s": 20}}` y el estado
actual. Después, cada mensaje tiene la forma `{"type": <canal>, "ts": <epoch s>, "data": {...}}`.

| Canal | Cuándo | `data` |
|---|---|---|
| `status` | Iniciar, pausar, detener o pausa automática | `status`, `pause_reason` |
| `price` | Cada `PRICE_POLL_SECONDS` (10 s por defecto) | `{SIMBOLO: precio}` del ticker público |
| `decision` | Cada vela procesada | símbolo, fecha, acción final, salida del modelo, umbral, origen, estado de riesgo |
| `order` | Cada ejecución Paper | lado, estado, precio, cantidad, motivo, PnL |
| `event` | Cada evento de la bitácora de eventos | nivel, componente, tipo, mensaje |
| `ping` | Si no hubo mensajes en 20 s | latido |

- **Publicación desde el agente:** el agente corre en su propio hilo y publica con `Hub.publish`, que usa
  `loop.call_soon_threadsafe`. Cada cliente tiene una cola de 200 mensajes; un cliente lento pierde los más viejos
  y no frena al bot.
- **Fuente de precios:** `PriceFeed` tiene una sola implementación, `PollingPriceFeed`, que consulta
  `/api/v3/ticker/price` (ya en la lista blanca de `mexc.py`) cada 10 s, holgado frente a los límites de MEXC. No se
  implementó el WebSocket público de MEXC: no se verificó su formato vigente (posible protobuf) y el sondeo REST
  basta para una decisión diaria.
- **Cliente** (`frontend/src/liveSocket.ts` + `useLiveSocket.ts`):
  - Reconexión exponencial: 1, 2, 4, 8… s, hasta 30 s, con jitter de ±20 %.
  - Estados `conectado | reconectando | sondeo`, con el indicador «En vivo / Reconectando / Sondeo» en la cabecera.
  - Tras 2 fallos seguidos pasa a «sondeo»: la app consulta la API REST cada 5 s y el socket sigue intentando de
    fondo. Con el socket conectado, el sondeo baja a 30 s y la vista se actualiza al recibir `decision`, `order` o
    `status`.
  - Con un 4401 (clave rechazada) no insiste.
- **Pruebas:** `backend/tests/test_realtime.py` cubre:
  - El rechazo sin clave, con clave incorrecta o con la clave en la URL.
  - El plazo de 5 s.
  - Los canales tras autenticar.
  - El latido.
  - El límite compartido de intentos fallidos.
  - El hub seguro entre hilos y acotado.
  - La fuente de precios que sobrevive a errores.

  `frontend/tests/liveSocket.test.ts` (`npm test`) cubre la espera exponencial con tope y jitter, la clave en el
  primer mensaje, el paso a sondeo y la vuelta, y el 4401.
