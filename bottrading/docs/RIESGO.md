# Gestión de riesgo

Código: `backend/app/risk.py` (reglas puras) y `Agent` (estado). Parámetros: `config/risk.yaml`. Pruebas:
`backend/tests/test_risk_v2.py`, `test_core.py` y `test_agent.py`. El LLM no puede leer ni cambiar estos límites.

| Límite | Tope | Alcance | Efecto |
|---|---|---|---|
| Pérdida de la vela diaria de un par | 5 % | **por símbolo** | bloquea las compras de ese par |
| Pérdida diaria del portafolio | 3 % | global | bloquea las compras de todos los pares |
| Drawdown diario (desde el máximo del día) | 4 % | global | ídem |
| Drawdown desde el máximo histórico | 15 % | global | ídem |
| Pérdidas consecutivas | 3 | global | ídem |
| Posiciones abiertas (o entradas pendientes) | 3 | global | limita entradas nuevas, no bloquea |
| Exposición total | 90 % del patrimonio | global | limita el tamaño |
| Antigüedad del dato | 36 h | por símbolo | no se opera con datos atrasados |

**Bloquear compras, nunca ventas.** Cualquier bloqueo (por símbolo, global o kill switch) impide aumentar el riesgo,
pero las ventas por señal, SL, TP y tiempo siguen permitidas: un bloqueo que también impidiera vender dejaría la
posición atrapada mientras cae (fue un error real del bot, corregido antes del WP-0).

**Sin falsas pérdidas diarias.** La pérdida del día se mide contra el cierre anterior de cada par, no contra la
última vela procesada: si el bot estuvo apagado varios días, esa caída no cuenta como «pérdida diaria».

**Kill switch y rearme.** `POST /api/kill` bloquea todas las entradas y cancela las entradas pendientes; los SL/TP
protectores siguen activos. Para quitar cualquier bloqueo hay que **rearmar** explícitamente: `POST /api/rearm` con
`{"confirm": "REARMAR"}` (en la UI hay que escribir la palabra). Rearmar reinicia los bloqueos y la racha.
**Iniciar ya no desbloquea.** Cada bloqueo guarda su motivo y su fecha, y todo queda en los eventos.

`GET /api/risk/status` devuelve cada límite con su valor actual y su tope; la UI lo muestra en el panel de riesgo.
