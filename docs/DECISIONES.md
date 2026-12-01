# Decisiones del proyecto

Decisiones abiertas del plan de mejora (sección 3 de `prompt.md`), tomadas por el autor el 29 de noviembre de 2026
**antes** de implementar los paquetes de trabajo afectados y antes de ver resultados del modelo.

| # | Tema | Decisión | Consecuencia |
|---|---|---|---|
| 1 | Falla de Ollama | `llm.failure_mode: fallback` por defecto | El bot no se detiene: no abre entradas nuevas y las salidas siguen. `pause` queda disponible y cumple el protocolo del curso («pausar nuevas decisiones»). |
| 2 | Comisiones | Perfil `academico` (0.10 % por lado) por defecto | Se suman spread y deslizamiento. Los perfiles `protocolo` (0 %) y `mexc_verificar` se reportan en la corrida de sensibilidad. |
| 3 | Agente de sentimiento | Incluido (Fear & Greed de alternative.me, sin clave) | Falla suave: si la fuente no responde, el agente se abstiene. |
| 4 | Variable objetivo | Se conservan ambas | Regresión `y_t = P_{t+1}/P_t − 1` (protocolo) y clasificación «TP antes que SL» (rúbrica). |
| 5 | Short | Solo long, justificado | Spot de MEXC; el protocolo prohíbe apalancamiento y ventas en corto. Ver `docs/ESTRATEGIA.md`. |
| 6 | Línea base principal | **Comprar y mantener** | Azar (Monte Carlo) y cruce de medias SMA10/SMA30 se reportan como secundarias. |
| 7 | Proxy `/api/llm/chat` | Deshabilitado por defecto (`LLM_PROXY_ENABLED=0`) | Si se habilita, sigue exigiendo la API key y no tiene efecto sobre el bot. |

## Archivos grandes

Si `models/<SIMBOLO>/model.keras` pesa más de 50 MB, no se sube a Git: se publica aparte (Drive del curso) junto con
su hash sha256, que queda registrado en `features.json` (`artifacts_sha256`). Los modelos actuales (`model.pkl`,
`scaler.pkl`) pesan pocos KB y sí se versionan.
