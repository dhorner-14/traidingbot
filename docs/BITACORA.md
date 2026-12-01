# Bitácora inmutable con hash encadenado (WP-20)

Código en `backend/app/db.py` (`append_audit`, `verify_chain`, migración 10). Pruebas en
`backend/tests/test_audit.py`.

## Formato

Tabla `audit_log(id, ts, kind, payload_json, prev_hash, hash)`:

```
hash = sha256( prev_hash ‖ json_canónico({"ts": ts, "kind": kind, "payload": payload}) )
```

- El JSON canónico tiene las claves ordenadas, no lleva espacios y está en UTF-8.
- El primer registro enlaza con un hash génesis constante: `sha256("bot-trading-paper:audit_log:genesis")`.

## Qué se registra (siempre en la MISMA transacción que su registro original)

| `kind` | Origen | Contenido |
|---|---|---|
| `decision` | `Database.record_step` (cada vela procesada) | `decision_id`, la fila de la decisión completa, las ejecuciones y las órdenes de trabajo creadas o modificadas. También las **velas usadas** (n, rango y sha256 del OHLCV, más la última vela), las **variables** del modelo v2 y la descripción del modelo. |
| `ordenes` | `record_order_changes` (revisión por ticker, liquidación) | Órdenes de trabajo y ejecuciones |
| `orden_manual` | `record_manual_order` | La ejecución |
| `evento` | `Database.log_event` | Cada evento: bloqueos por límite, kill switch y rearme, rutas reales bloqueadas (`real_trading_blocked`), cambios de configuración (`risk_config_changed`), actualizaciones de pesos (`weights_updated`), fallas del LLM, inyecciones filtradas, autenticación fallida (sin la clave) |

El `payload` nunca contiene secretos: la prueba `test_no_secrets_in_audit` busca la clave y los intentos fallidos
en toda la bitácora.

## Inmutabilidad

- Los triggers `BEFORE UPDATE` y `BEFORE DELETE` abortan cualquier modificación por SQL (prueba
  `test_sql_update_and_delete_are_blocked_by_triggers`).
- `reset_mode` y las demás limpiezas no tocan `audit_log`.
- Si alguien quita un trigger y altera una fila, `verify` señala el **primer registro roto** (prueba
  `test_verify_detects_first_tampered_record`).

## Verificar, exportar y reconstruir

- `GET /api/audit/verify` → `{"ok": true, "n": …, "ultimo_hash": …}` o `{"ok": false, "primer_id_roto": id, "motivo": …}`.
- `GET /api/audit/export?format=jsonl|csv&from=&to=`: la última línea trae el **hash final**. Con
  `Database.verify_chain` sobre la copia exportada se obtiene el mismo hash
  (`test_api_verify_and_export_rebuild_the_same_hash`).
- La UI tiene los botones «Verificar bitácora» y «Exportar».
- `scripts/reconstruct_decision.py <id> [--db]` abre la base en solo lectura y lee **únicamente** `audit_log`:
  1. verifica la cadena hasta el registro;
  2. imprime el recorrido: velas con su hash → variables → probabilidad → condiciones → riesgo → plan (SL, TP,
     tamaño, invalidación) → votos del consejo → orden resultante;
  3. comprueba la coherencia entre pasos: la señal frente al umbral; que una compra tenga el riesgo aprobado, el
     plan completo con RR ≥ 1, las condiciones cumplidas, la confirmación del consejo y la orden de entrada; y que un
     veto no deje compras.

  La prueba `test_reconstruct_decision_uses_only_the_audit_log` lo corre sobre una base que **solo** tiene
  `audit_log`.

**Alcance:** la cadena empieza con la migración 10. Las decisiones anteriores siguen en sus tablas, pero no están en
la bitácora.
