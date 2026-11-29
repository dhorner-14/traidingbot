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
