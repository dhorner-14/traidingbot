# Verificación previa a la entrega

Generado por `scripts/pre_delivery_check.py` el 2026-11-30T04:08:41+00:00 (commit `328784a`). Resultado: **sin fallos**.

## 1. Matriz de evidencia

| Estado | Comprobación |
|---|---|
| ✅ | 35 indicadores en la matriz (hay 35) |
| ✅ | 1 App · Arquitectura (diagrama REST + WebSocket) (nivel 4): 1 archivos, 1 pruebas |
| ✅ | 1 App · FrontEnd (velas con indicadores, estados de carga y error) (nivel 4): 5 archivos, 1 pruebas |
| ✅ | 1 App · BackEnd/API (tabla de rutas, validación, reintentos) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 1 App · Tiempo real (WebSocket + reconexión + sondeo) (nivel 4): 3 archivos, 3 pruebas |
| ✅ | 1 App · Seguridad (endpoint real bloqueado, CORS, límite de intentos) (nivel 4): 2 archivos, 4 pruebas |
| ✅ | 1 App · Persistencia y trazabilidad (bitácora inmutable) (nivel 4): 3 archivos, 3 pruebas |
| ✅ | 1 App · Calidad y entrega (1 comando, modo sin claves, `.env.example`, CI) (nivel 3): 5 archivos, 2 pruebas |
| ✅ | 2 Financieras · Velas y datos (por temporalidad) (nivel 4): 2 archivos, 3 pruebas |
| ✅ | 2 Financieras · Análisis técnico (RSI, MACD, Bollinger, VWAP probados) (nivel 4): 2 archivos, 2 pruebas |
| ✅ | 2 Financieras · Métricas (Sharpe, profit factor, Wilson…) (nivel 4): 2 archivos, 3 pruebas |
| ✅ | 2 Financieras · Costos (maker/taker, spread, deslizamiento, equilibrio) (nivel 4): 3 archivos, 2 pruebas |
| ✅ | 2 Financieras · Stop Loss y Take Profit (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 2 Financieras · Tamaño de posición (Kelly fraccional) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 2 Financieras · Gestión de riesgo (pérdida y drawdown diarios, rachas, kill switch) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 3 ML/DL · Problema y objetivo alineado a la regla (nivel 4): 2 archivos, 2 pruebas |
| ✅ | 3 ML/DL · Datos y features (limpios, escaladas por pliegue) (nivel 4): 2 archivos, 3 pruebas |
| ✅ | 3 ML/DL · Validación (walk-forward con días de separación) (nivel 4): 1 archivos, 2 pruebas |
| ✅ | 3 ML/DL · Comparación con línea base (3 estrategias simples) (nivel 3): 2 archivos, 2 pruebas |
| ✅ | 3 ML/DL · Modelos (ML clásico + DL comparados) (nivel 3): 3 archivos, 2 pruebas |
| ✅ | 3 ML/DL · Calibración y probabilidad (nivel 4): 3 archivos, 3 pruebas |
| ✅ | 3 ML/DL · Del modelo al PnL (backtest largo + deriva) (nivel 3): 2 archivos, 1 pruebas |
| ✅ | 4 IA cerebro · Arquitectura de agentes + coordinador (nivel 4): 2 archivos, 2 pruebas |
| ✅ | 4 IA cerebro · Salida estructurada (confianza 0–1) (nivel 4): 1 archivos, 2 pruebas |
| ✅ | 4 IA cerebro · Jerarquía y vetos (el LLM solo confirma o veta) (nivel 4): 1 archivos, 5 pruebas |
| ✅ | 4 IA cerebro · Robustez (tiempo máximo, abstención, respaldo) (nivel 4): 1 archivos, 4 pruebas |
| ✅ | 4 IA cerebro · Trazabilidad por agente (nivel 4): 2 archivos, 2 pruebas |
| ✅ | 4 IA cerebro · Aprendizaje de pesos (nivel 3): 3 archivos, 3 pruebas |
| ✅ | 4 IA cerebro · Seguridad del prompt (versionado + filtro) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 5 Trading · Tesis de la estrategia (nivel 4): 2 archivos, 2 pruebas |
| ✅ | 5 Trading · Entry (condiciones, tipo de orden, expiración, invalidación) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 5 Trading · Long (señal, confirmación, SL, TP, tiempo máximo) (nivel 4): 1 archivos, 2 pruebas |
| ✅ | 5 Trading · Short (reglas o justificación de solo long) (nivel 4): 1 archivos, 1 pruebas |
| ✅ | 5 Trading · Salidas (TP, SL, tiempo, señal contraria, prioridad) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 5 Trading · Ejecución (OCO, tick, parciales, expiración) (nivel 4): 1 archivos, 3 pruebas |
| ✅ | 5 Trading · Consistencia backtest ↔ paper (deslizamiento medido) (nivel 4): 2 archivos, 2 pruebas |

## 2. Lista de verificación de la rúbrica (sección 5)

| Estado | Punto |
|---|---|
| ✅ | Las claves no aparecen en el repositorio ni en el navegador (3 pruebas; scan_secrets ok) |
| ✅ | La app rechaza el endpoint real (3 pruebas) |
| ✅ | Ninguna decisión usa la vela en curso ni datos futuros (4 pruebas) |
| ✅ | Toda operación tiene SL, TP y tamaño calculado antes de entrar, con su invalidación escrita (2 pruebas) |
| ✅ | Las métricas incluyen comisiones y deslizamiento (2 pruebas; informe con comisiones y deslizamiento) |
| ✅ | El modelo supera a una línea base fuera de muestra (si no, el informe lo declara con cifras) (declarado con cifras: NO está demostrado que el modelo supere a la línea base (el modelo lineal no cumplía el criterio en ningún periodo; el clasificador opera 11 veces en VA y pierde en F4); bootstrap y TE pendientes (WP-11B)) |
| ✅ | La IA no puede enviar órdenes ni saltar el riesgo (4 pruebas) |
| ✅ | Cada decisión se puede reconstruir desde la bitácora (1 pruebas; reconstrucción de una decisión real en verde) |

## 3. Entregables

| Estado | Entregable |
|---|---|
| ✅ | 1. Repositorio con README, .env.example y CI |
| ✅ | 2. Diagrama de arquitectura y del flujo de decisión |
| ✅ | 3. Informe de la estrategia |
| ✅ | 4. Reporte del modelo: validación temporal, línea base y calibración |
| ✅ | 5. Guion de la demo de 10 minutos |

## 4. Suites

| Estado | Suite |
|---|---|
| ✅ | backend: `pytest -q` → 310 passed, 2 warnings in 16.04s |
| ✅ | escaneo de secretos y rutas de trading real (`scripts/scan_secrets.py`) |
| ✅ | frontend: `npm run build` (tsc estricto + vite) |
| ✅ | frontend: `npm test` (cliente WebSocket) |

Pendientes declarados (no son fallos: la matriz los reclama como nivel 3): CI verde en GitHub tras push, WP-11B (bootstrap, deriva y TE una sola vez), MLP/LSTM en Colab T4, 20 resultados para auditar pesos.
