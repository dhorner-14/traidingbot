# API del bot (Paper)

Backend FastAPI en `backend/app/main.py`. Todas las rutas `/api/*`, salvo `/api/health`, exigen la cabecera
`X-API-Key`. No existe ninguna ruta de órdenes reales (prueba `test_no_real_order_routes_exist`).

<!-- La tabla de rutas REST, los reintentos y los errores se completan en el WP-21. -->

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
