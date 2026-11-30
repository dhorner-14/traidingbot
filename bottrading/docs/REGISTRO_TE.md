# Registro de accesos al conjunto TE

Regla del proyecto: TE (emisión del 6 dic 2025 al 16 nov 2026, según `outputs/tabla_particiones.csv`) **no** se
usa para elegir modelo, umbral ni parámetros. Se evalúa **una sola vez**, al final, con todo congelado (WP-11B).
Este archivo registra cualquier contacto con ese periodo, incluidos los accidentales, para que la evaluación final
se pueda auditar.

| Fecha | Qué pasó | ¿Se eligió algo con ese resultado? | Acción |
|---|---|---|---|
| 2026-11-17 a 2026-11-26 | Operación del bot en vivo (Paper) y repeticiones de los «últimos 20 días» (29 oct–17 nov y 6–25 nov 2026). Son demostraciones del sistema funcionando, y esas fechas caen dentro de TE o después de él. | No. El modelo (regresión lineal ajustada solo con TR) y `delta` (valor de ejemplo) estaban fijados antes. Las correcciones de código de ese periodo (riesgo, hilo del agente, prompt) arreglan errores, no ajustan parámetros a resultados. | Se reportan en el README como demostración, no como evaluación del modelo. |
| 2026-11-29 | Por error, la primera corrida de sensibilidad de costos (WP-1) usó las últimas 120 velas del CSV (21 jul–17 nov 2026), que están dentro de TE. | No. El perfil de costos lo eligió el autor antes de la corrida (`docs/DECISIONES.md`) y la corrida no elige parámetros. | Resultado descartado y sobrescrito. El script ahora usa VA por defecto y **rechaza** `--periodo te` (prueba en `tests/test_costs.py`). |
| 2026-11-30 | Para las capturas del WP-18 y la evidencia de reconstrucción del WP-20 se corrieron repeticiones de los últimos 60 y 90 días (sep–nov 2026, dentro de TE) en bases temporales, con el clasificador y el consejo **ya congelados**. | No. No se calcularon ni se miraron métricas de rendimiento: solo se usaron para mostrar el gráfico y reconstruir una decisión. La corrida sí reveló un error (el sentimiento usaba el índice de hoy en fechas pasadas, es decir, datos futuros), que se corrigió por coherencia temporal, no por resultados. | Las salidas quedan solo como evidencia de funcionamiento (`docs/evidencia/reconstruccion_decision.txt`), no como evaluación del modelo. |
