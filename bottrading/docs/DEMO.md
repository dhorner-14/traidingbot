# Guion de la demo en vivo (10 minutos, Paper)

Entregable nº 5: una demo en Paper con una decisión trazada de punta a punta. Todo lo que aparece en pantalla es
**Paper**: la etiqueta PAPER está siempre visible y no existe ninguna ruta de órdenes reales.

## Antes de empezar (preparación, fuera de los 10 minutos)

```powershell
cd bottrading
ollama pull llama3.1:8b                       # una vez
.\.venv\Scripts\python scripts\pre_delivery_check.py --skip-frontend   # todo en verde (docs/evidencia/pre_delivery_check.md)
```

- Ten el `.env` con `API_KEY` (no lo muestres en pantalla).
- Abre una terminal PowerShell en `bottrading/` y carga la clave **en memoria** (no se imprime):
  `$k = ((Get-Content .env | Select-String '^API_KEY=').Line -split '=', 2)[1]`.
- Sin Ollama ni MEXC disponibles, usa `start-demo.bat` (modo demo). El guion es el mismo, salvo el paso 6, porque
  allí el consejo ya está simulado.

## Minuto a minuto

| Minuto | Paso | Qué hacer | Qué se ve |
|---|---|---|---|
| 0:00–1:00 | **1. Arranque con un comando y etiqueta PAPER** | `start-bot.bat` (o `make demo`). Entra con la API key. | Etiqueta **PAPER**, bot en pausa, indicador «En vivo» del WebSocket, LLM «● disponible». `GET /api/health` → `trading_mode: "paper"`. |
| 1:00–2:00 | **2. Intento de usar la ruta real y su rechazo** | `cd backend; ..\.venv\Scripts\python -c "from app.mexc import MexcClient; MexcClient().request('POST', '/api/v3/order', {'symbol': 'BTCUSDT'})"` | `RealTradingBlocked`: el método y la ruta están fuera de la lista blanca y no salen a la red. Lo respalda la prueba `test_no_real_order_routes_exist`. |
| 2:00–3:00 | **3. Gráfico de velas y panel de riesgo** | En la UI, elige BTC, activa y desactiva SMA20, Bollinger, RSI y MACD, y cambia a 4 h. | Velas reales de MEXC con indicadores y VWAP intradía. El panel de riesgo muestra los límites, los valores actuales y el kill switch. |
| 3:00–5:00 | **4. Decisión «¿Cómo se decidió?» con votos y conflicto** | **Repetición controlada** (garantiza decisiones con consejo; queda marcada como *replay*): `Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/replay/run -Headers @{'X-API-Key'=$k} -ContentType 'application/json' -Body '{"steps":90,"use_llm":true}'` (≈ 2 min con Ollama; con la demo, segundos). En la UI pulsa «Repetición histórica». | Panel «¿Cómo se decidió?»: pipeline modelo → estrategia → riesgo → plan → consejo → ejecución. Muestra los votos de técnico, riesgo, régimen y sentimiento con confianza, peso, prompt v1 y razón, el score, `p_modelo` → `p_final`, y el **conflicto** (p. ej. el sentimiento veta con «Extreme Greed» y la entrada se confirma porque el score ≥ θ). |
| 5:00–6:00 | **5. Entrada con SL, TP, tamaño e invalidación calculados** | En la decisión de compra, lee la línea «Plan antes de entrar». Mira las líneas SL/TP en el gráfico. | SL 1.5·ATR, TP 3·ATR, RR neto ≥ 1, monto por riesgo fijo del 1 % (riesgo 125 USDT por bolsa) y la regla de invalidación escrita, todo **antes** de la orden. Bracket OCO creado. |
| 6:00–7:30 | **6. Apagar Ollama y ver el respaldo** | Cierra la ventana «Ollama» (o `Stop-Process -Name ollama`). Repite una repetición corta con LLM: `... -Body '{"steps":30,"use_llm":true}'`. | El indicador pasa a «● no disponible (respaldo: conservative)». El bot **no se pausa**: las entradas candidatas quedan con `decision_source = fallback` y «respaldo conservador»; las salidas por SL/TP siguen. |
| 7:30–8:30 | **7. Kill switch y rearme** | En el panel de riesgo: «Kill switch», luego «Rearmar» (escribe REARMAR). | Bloqueo con motivo y fecha; entradas pendientes canceladas y SL/TP intactos. Iniciar no desbloquea; solo el rearme explícito. |
| 8:30–10:00 | **8. Verificar la bitácora y reconstruir la decisión** | Botón «Verificar bitácora» (y «Exportar»). Toma el id de la decisión del paso 4: `(Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/decisions?mode=replay&limit=1000' -Headers @{'X-API-Key'=$k}) \| ? llm_action \| select -First 1 id, symbol, candle_date`. Luego: `..\.venv\Scripts\python ..\scripts\reconstruct_decision.py <id>`. | «Bitácora íntegra: N registros encadenados». La reconstrucción usa **solo `audit_log`**: velas con su sha256, 28 variables, probabilidad, condiciones, riesgo, plan, votos, orden. Todas las comprobaciones en `[ok]`. Ejemplo real: `docs/evidencia/reconstruccion_decision.txt`. |

## Notas para el evaluador

- **La repetición no es una evaluación del modelo:** los últimos 90 días se solapan con el periodo de prueba (TE).
  La repetición se usa solo para mostrar el sistema funcionando, y queda registrada en `docs/REGISTRO_TE.md`. La
  evaluación única en TE es el WP-11B.
- **Plan de respaldo si MEXC no responde durante la demo:** el bot pausa las decisiones nuevas con un mensaje claro
  (escenario de error nº 1). Para continuar, reinicia con `start-demo.bat`, que usa velas de muestra sin red.
- **Tiempos medidos el 2026-11-30:** cada consulta al consejo con Ollama tarda entre 17 y 43 s (3 agentes LLM; el de
  sentimiento usa el índice histórico). La repetición de 90 días × 4 pares con consejo tardó 78 s.
