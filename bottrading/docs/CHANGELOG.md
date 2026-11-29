# Registro de cambios

Cada paquete de trabajo (WP) del plan de la rúbrica deja aquí qué cambió, qué pruebas lo respaldan y qué indicador
de la rúbrica sube.

## WP-0 · Migraciones, higiene y primer commit de la rama

- **Qué cambió:** `db.py` aplica migraciones versionadas con `PRAGMA user_version` en una sola transacción (solo
  `CREATE` y `ADD COLUMN`; nunca borra datos). `record_step` acepta varias ejecuciones y una función `extra` que corre
  dentro de la misma transacción (base para órdenes de trabajo y bitácora). `reset_mode` usa una lista explícita de
  tablas por modo, nunca toca la bitácora y registra un evento. README actualizado (bloqueo de riesgo = solo compras,
  sección «Resultados» con cifras reales). Decisiones abiertas registradas en `docs/DECISIONES.md`. Se sacaron de Git
  las salidas sueltas de una ejecución fallida del notebook (`notebooks/data`, `notebooks/outputs`).
- **Pruebas:** `tests/test_db.py` (migración de una base con el esquema original conservando datos, reversión total
  de una migración fallida, varias órdenes y operaciones extra en una transacción, reversión si `extra` falla,
  `reset_mode`). Verificado también sobre una copia de la base real (`data/bot.db`, 36 decisiones conservadas).
- **Rúbrica:** base para Persistencia y trazabilidad (criterio 1); no sube un indicador por sí solo.

## WP-0B · Bloqueo verificado del endpoint real y endurecimiento

- **Qué cambió:** `MexcClient` funciona con lista blanca (solo `GET` a `klines`, `ticker/price`, `depth`,
  `exchangeInfo`); otro método, ruta o parámetro de firma lanza `RealTradingBlocked` **antes** de salir a la red y se
  registra como evento `real_trading_blocked`. Guardia de arranque `assert_paper_only()`: el backend no arranca con
  `TRADING_MODE` distinto de `paper`, con claves de MEXC en el entorno o con un `MEXC_BASE_URL` que no sea el host
  público por HTTPS. `/api/health` y `/api/status` exponen `trading_mode: paper`; la UI muestra la etiqueta fija
  «PAPER». API: CORS con lista blanca, límite de 10 intentos fallidos de autenticación por IP y minuto (429, sin
  registrar la clave) y cabeceras de seguridad. Nuevo `scripts/scan_secrets.py` (archivos versionados y bundle).
- **Pruebas:** `tests/test_security.py` (8 rutas/métodos reales bloqueados sin tocar la red, solo lecturas públicas
  permitidas, intento registrado, guardia de arranque con 6 casos, CORS, límite de intentos, cabeceras, cadenas
  prohibidas en el backend, escáner que detecta una clave plantada, repositorio y bundle limpios); se reforzó
  `test_no_real_order_routes_exist`.
- **Rúbrica:** criterio 1, Seguridad → nivel 4 con evidencia automática; elimina el riesgo de la regla de tope de los
  criterios 2 y 5.
