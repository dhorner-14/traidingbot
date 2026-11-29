# Registro de accesos al conjunto TE

Regla del proyecto: TE (emisión del 6 dic 2025 al 16 nov 2026, según `outputs/tabla_particiones.csv`) **no** se
usa para elegir modelo, umbral ni parámetros. Se evalúa **una sola vez**, al final, con todo congelado (WP-11B).
Este archivo registra cualquier contacto con ese periodo, incluidos los accidentales, para que la evaluación final
se pueda auditar.

| Fecha | Qué pasó | ¿Se eligió algo con ese resultado? | Acción |
|---|---|---|---|
| 2026-11-17 a 2026-11-26 | Operación del bot en vivo (Paper) y repeticiones de los «últimos 20 días» (29 oct–17 nov y 6–25 nov 2026). Son demostraciones del sistema funcionando, y esas fechas caen dentro de TE o después de él. | No. El modelo (regresión lineal ajustada solo con TR) y `delta` (valor de ejemplo) estaban fijados antes. Las correcciones de código de ese periodo (riesgo, hilo del agente, prompt) arreglan errores, no ajustan parámetros a resultados. | Se reportan en el README como demostración, no como evaluación del modelo. |
| 2026-11-29 | Por error, la primera corrida de sensibilidad de costos (WP-1) usó las últimas 120 velas del CSV (21 jul–17 nov 2026), que están dentro de TE. | No. El perfil de costos lo eligió el autor antes de la corrida (`docs/DECISIONES.md`) y la corrida no elige parámetros. | Resultado descartado y sobrescrito. El script ahora usa VA por defecto y **rechaza** `--periodo te` (prueba en `tests/test_costs.py`). |
