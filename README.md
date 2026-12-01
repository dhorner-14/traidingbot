# Bot de trading en modo Paper (MEXC · Ollama local)

[![CI](https://github.com/dhorner-14/traidingbot/actions/workflows/ci.yml/badge.svg)](https://github.com/dhorner-14/traidingbot/actions/workflows/ci.yml)
![Modo](https://img.shields.io/badge/modo-paper%20(sin%20%C3%B3rdenes%20reales)-orange)
![FastAPI](https://img.shields.io/badge/FastAPI-%E2%89%A50.110-009688?logo=fastapi&logoColor=white)
![Uvicorn](https://img.shields.io/badge/Uvicorn-%E2%89%A50.29-499848)
![Pydantic](https://img.shields.io/badge/Pydantic-%E2%89%A52.6-E92063?logo=pydantic&logoColor=white)
![scikit-learn](https://img.shields.io/badge/scikit--learn-%E2%89%A51.4-F7931E?logo=scikitlearn&logoColor=white)
![NumPy](https://img.shields.io/badge/NumPy-%E2%89%A51.26-013243?logo=numpy&logoColor=white)
![pytest](https://img.shields.io/badge/pytest-%E2%89%A58.0-0A9EDC?logo=pytest&logoColor=white)
![React](https://img.shields.io/badge/React-%5E18.3.1-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-%5E5.5.4-3178C6?logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-%5E5.4.2-646CFF?logo=vite&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-llama3.1%3A8b-000000?logo=ollama&logoColor=white)

Proyecto final de *Deep Learning para Finanzas*. Un agente que observa velas diarias **cerradas** de MEXC y estima,
con un clasificador calibrado, la probabilidad de que una operación larga toque el take profit antes que el stop
loss. Aplica reglas de estrategia y un riesgo determinista con veto, y deja que un consejo de agentes LLM locales
(Ollama) **solo confirme o vete** las entradas. Simula la ejecución con dinero virtual y registra todo en una bitácora
con hash encadenado. Tiene interfaz React + TypeScript en tiempo real.

> **Solo simulación (Paper).** Se usan únicamente datos públicos de MEXC (no requieren clave) y las órdenes existen
> solo en el simulador propio. **No hay ninguna ruta de órdenes reales**: el cliente de MEXC bloquea cualquier ruta
> fuera de una lista blanca de lectura y una prueba automática lo verifica. Finalidad académica; no es una
> recomendación de inversión.

## Arranque rápido (demo sin claves, sin MEXC y sin Ollama)

```bash
git clone https://github.com/dhorner-14/traidingbot.git && cd traidingbot/bottrading
make demo                     # Windows: start-demo.bat   ·   o: DEMO_MODE=1 ./scripts/start.sh
# abre http://127.0.0.1:8000 y entra con la API_KEY temporal que aparece en la consola
```

La demo usa velas reales de muestra (anteriores al periodo de prueba, con fechas desplazadas; `data/demo/`), el
clasificador congelado y un consejo simulado por reglas. **Sigue exigiendo la API key.** Para ver ciclos de inmediato,
pulsa «Repetir últimos 20 días».

**Bot real (Paper con datos de MEXC y Ollama):**

1. `cp .env.example .env` y pon una `API_KEY` de 16 caracteres o más.
2. `ollama pull llama3.1:8b`. En Windows con RTX 3050, define `OLLAMA_LLM_LIBRARY=cuda_v12`.
3. `./scripts/start.sh` (Windows: `start-bot.bat`).

El bot siempre arranca en pausa.

## Versiones de las herramientas

Las versiones de las bibliotecas son los **mínimos declarados** en `requirements.txt` y `package.json` (`≥` y `^`); la versión exacta instalada se comprueba con el comando de la última columna.

| Componente | Versión | Cómo comprobarla |
|---|---|---|
| Python | _completar_ | `python --version` |
| Node.js / npm | _completar_ | `node --version && npm --version` |
| FastAPI | ≥ 0.110 | `pip show fastapi` |
| Uvicorn (`[standard]`) | ≥ 0.29 | `pip show uvicorn` |
| Pydantic | ≥ 2.6 | `pip show pydantic` |
| PyYAML | ≥ 6.0 | `pip show pyyaml` |
| python-dotenv | ≥ 1.0 | `pip show python-dotenv` |
| requests | ≥ 2.31 | `pip show requests` |
| NumPy | ≥ 1.26 | `pip show numpy` |
| scikit-learn | ≥ 1.4 | `pip show scikit-learn` |
| joblib | ≥ 1.3 | `pip show joblib` |
| pytest | ≥ 8.0 | `pip show pytest` |
| httpx | ≥ 0.27 | `pip show httpx` |
| Keras / TensorFlow (opcional, solo si el modelo final es `model.keras`) | ≥ 3 / ≥ 2.16 | `pip show keras tensorflow` |
| React / React DOM | ^18.3.1 | `npm ls react react-dom` |
| TypeScript | ^5.5.4 | `npx tsc --version` |
| Vite | ^5.4.2 | `npx vite --version` |
| @vitejs/plugin-react | ^4.3.1 | `npm ls @vitejs/plugin-react` |
| @types/react / @types/react-dom | ^18.3.3 / ^18.3.0 | `npm ls @types/react @types/react-dom` |
| Ollama | _completar_ | `ollama --version` |
| Modelo LLM local | `llama3.1:8b` | `ollama list` |
| Biblioteca CUDA de Ollama (Windows, RTX 3050) | `cuda_v12` (`OLLAMA_LLM_LIBRARY`) | `.env` |

## Capturas de la interfaz

Interfaz en tiempo real (modo Paper, vela cerrada del 2026-11-30).

**Panel principal: patrimonio, señal del día y estado por par**

![Panel principal con patrimonio total, señal «Mantener BTCUSDT» y lista de pares](docs/img/01_panel_principal.png)

**Riesgo en vivo (límites deterministas, kill switch) y desempeño del portafolio**

![Tabla de límites de riesgo y métricas de desempeño del portafolio](docs/img/02_riesgo_desempeno.png)

**Explicación de la decisión («¿Cómo se decidió?») paso a paso**

![Métricas de costos y trazabilidad de la decisión: modelo, estrategia, riesgo, consejo y ejecución](docs/img/03_como_se_decidio.png)

**Velas de BTCUSDT con indicadores (SMA20, Bollinger, VWAP, SL/TP, RSI)**

![Gráfico de velas diarias de BTCUSDT con indicadores y líneas SL/TP](docs/img/04_velas_indicadores.png)

**Patrimonio por símbolo y últimas decisiones**

![Curva de patrimonio de BTCUSDT y tabla de las últimas decisiones](docs/img/05_patrimonio_decisiones.png)

## Documentación

| Tema | Documento |
|---|---|
| Arquitectura y flujo de decisión (diagramas Mermaid REST + WebSocket) | [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md) |
| API: rutas, errores, reintentos, WebSocket, validación de órdenes | [docs/API.md](docs/API.md) |
| Estrategia: tesis, Entry, Long, solo long, salidas, bracket/OCO | [docs/ESTRATEGIA.md](docs/ESTRATEGIA.md) |
| Riesgo y tamaño de posición | [docs/RIESGO.md](docs/RIESGO.md), [docs/TAMANO.md](docs/TAMANO.md) |
| Costos, indicadores y métricas | [docs/COSTOS.md](docs/COSTOS.md), [docs/INDICADORES.md](docs/INDICADORES.md), [docs/METRICAS.md](docs/METRICAS.md) |
| Modelo: datos, etiqueta, walk-forward, pre-registro, líneas base, calibración | [docs/MODELO.md](docs/MODELO.md) |
| Agentes LLM: prompts versionados, consejo, vetos, respaldo, pesos | [docs/AGENTES.md](docs/AGENTES.md) |
| Bitácora inmutable y reconstrucción de decisiones | [docs/BITACORA.md](docs/BITACORA.md) |
| Ejecución realista y consistencia backtest ↔ Paper | [docs/EJECUCION.md](docs/EJECUCION.md) |
| Registro de accesos al periodo de prueba (TE) | [docs/REGISTRO_TE.md](docs/REGISTRO_TE.md) |
| **Informe de la estrategia** (entregable nº 3, métricas generadas por código) | [docs/INFORME_ESTRATEGIA.md](docs/INFORME_ESTRATEGIA.md) |
| **Guion de la demo de 10 minutos** (entregable nº 5) | [docs/DEMO.md](docs/DEMO.md) |
| **Matriz de evidencia de la rúbrica** y verificación previa a la entrega | [docs/evidencia/MATRIZ_RUBRICA.md](docs/evidencia/MATRIZ_RUBRICA.md), [docs/evidencia/pre_delivery_check.md](docs/evidencia/pre_delivery_check.md) |
| Datos, temporalidades, zona horaria y huecos | [docs/DATOS.md](docs/DATOS.md) |
| Historial por paquete de trabajo | [docs/CHANGELOG.md](docs/CHANGELOG.md) |

## Cómo decide (resumen)

Una decisión por vela diaria cerrada y por par (BTC, ETH, SOL, ADA contra USDT; 4 bolsas de 12 500 USDT):

1. Las velas cerradas se validan. Se descartan la vela en curso y los datos atrasados.
2. Se calculan 28 variables, todas con datos del pasado, y la probabilidad calibrada de «TP antes que SL». El
   umbral es `p_min` = 0.30, que viene del contrato del modelo.
3. Condiciones de entrada: tendencia (cierre sobre SMA20 y SMA50) y volatilidad bajo su percentil 80.
4. Plan **antes** de la orden: SL 1.5·ATR, TP 3·ATR, RR neto ≥ 1, tamaño por riesgo fijo del 1 % (Kelly
   fraccional desde 30 operaciones) e invalidación.
5. **Riesgo determinista con veto vinculante:** pérdida y drawdown diarios, drawdown máximo, posiciones, racha,
   kill switch.
6. Consejo de 4 agentes de rol único (técnico, riesgo, régimen y sentimiento) con voto JSON validado y un coordinador
   determinista. **Solo confirma o veta entradas.** Las salidas (SL, TP, tiempo, riesgo) nunca pasan por el LLM. Si
   Ollama falla, entra un respaldo determinista y el bot no se detiene.
7. Orden Paper con bracket OCO, y una sola transacción en la base, más un registro en la bitácora encadenada.

## Pruebas y calidad

```bash
cd backend && ../.venv/Scripts/python -m pytest -q     # 310 pruebas (Linux/macOS: ../.venv/bin/python)
cd frontend && npm run build && npm test               # TypeScript estricto + build + pruebas del cliente WebSocket
python scripts/scan_secrets.py                         # sin secretos ni rutas de órdenes reales
python scripts/pre_delivery_check.py                   # lista de la rúbrica + matriz de evidencia + entregables
```

El CI (`.github/workflows/ci.yml`) corre `ruff`, `mypy` (no estricto), `pytest`, el build del frontend con tipos
estrictos, `npm test` y `gitleaks`.

**Los 9 escenarios de error del protocolo:**

| # | Escenario | Prueba |
|---|---|---|
| 1 | API sin respuesta / límite (429) | `test_agent::test_01…`, `test_mexc` (reintentos 1 s y 2 s, luego pausa) |
| 2 | Dato atrasado | `test_agent::test_02…` |
| 3 | Ollama detenido | `test_agent::test_03…` (modo `pause`) y `test_03b…` (modo `fallback`, por defecto) |
| 4 | JSON inválido del LLM | `test_agent::test_04…`, `test_council` (8 respuestas inválidas) |
| 5 | Clave incorrecta o ausente | `test_api::test_05…` (todas las rutas, 401; la clave no se registra), `test_realtime` (WebSocket 4401) |
| 6 | Saldo insuficiente | `test_agent::test_06…` |
| 7 | Evento duplicado | `test_agent::test_07…` (clave única por par + vela) |
| 8 | Reinicio del backend | `test_agent::test_08…` (recupera estado, queda en pausa, sin duplicados) |
| 9 | Botón de detención | `test_agent::test_09…` |

## Resultados (cifras generadas por código, sin maquillar)

| Medición | Valor | Fuente |
|---|---|---|
| Clasificador elegido (regla pre-registrada) | Regresión logística L2, calibrada con Platt | `docs/MODELO.md` («Comparación de modelos») |
| Brier en VA: tasa base / logística | 0.1255 / 0.1217 (AUC 0.647) | `outputs/comparacion_modelos.csv` |
| VA (26 dic 2024 – 5 dic 2025), estrategia completa | +0.71 %, 11 operaciones, Sharpe 0.57 | `docs/MODELO.md` («Calibración») |
| Comprar y mantener, mismo periodo | −24.5 % | `docs/MODELO.md` («Líneas base») |
| Pliegues walk-forward de TR | F2 y F3 sin operaciones; F4 con Sharpe negativo | `docs/evidencia/calibracion.json` |
| Deslizamiento medido frente al supuesto (7 pb por lado) | BTC, ETH y SOL por debajo; ADA por encima | `docs/EJECUCION.md` |

**Lectura honesta:**

- El modelo ordena algo mejor que la tasa base, pero ningún grupo de días alcanza la probabilidad de equilibrio de la
  operación (≈ 0.35). Se opera poco y el resultado positivo en VA se apoya en 11 operaciones: no es evidencia de
  ventaja.
- Ganarle a comprar y mantener en un año bajista refleja sobre todo el tiempo en efectivo.
- Con el modelo lineal anterior, la estrategia **no cumplía** el criterio pre-registrado en ningún periodo.
- La evaluación única en TE, con bootstrap y significancia, está pendiente (WP-11B). Se reportará sea cual sea el
  resultado.

## Ejecución: deslizamiento supuesto contra medido (WP-22)

En vivo (Paper), cada ejecución a mercado se anota con el precio medio, el VWAP del libro público de MEXC para su
monto y el deslizamiento real (`orders.slip_real_bps`), consultable en `GET /api/execution/report`. Muestreo del
libro con los montos que usa el bot:

<!-- DESLIZAMIENTO:INICIO -->
Medido el 2026-11-30 con `scripts/measure_slippage.py` (12 muestras del libro público por par, cada 5 s). Deslizamiento sobre el precio medio, en puntos básicos por lado.

| Par | Monto | Supuesto (medio spread + deslizamiento) | Medido: media | p50 | p95 |
|---|---|---|---|---|---|
| BTCUSDT | 2,500 USDT | 7 | 0.036 | 0.009 | 0.138 |
| BTCUSDT | 12,500 USDT | 7 | 0.246 | 0.012 | 0.42 |
| ETHUSDT | 2,500 USDT | 7 | 0.438 | 0.03 | 1.616 |
| ETHUSDT | 12,500 USDT | 7 | 0.563 | 0.188 | 1.997 |
| SOLUSDT | 2,500 USDT | 7 | 1.536 | 0.694 | 6.606 |
| SOLUSDT | 12,500 USDT | 7 | 2.224 | 1.561 | 7.073 |
| ADAUSDT | 2,500 USDT | 7 | 6.899 | 4.296 | 10.336 |
| ADAUSDT | 12,500 USDT | 7 | 13.095 | 12.316 | 17.62 |

p75 de la entrada típica (todos los pares) = **3.447 pb**. Regla: el deslizamiento fijo del backtest es el máximo entre el supuesto (5 pb) y el p75 medido menos el medio spread → **5.00 pb**: el supuesto actual ya es más conservador que lo medido, se conserva.
<!-- DESLIZAMIENTO:FIN -->

## Seguridad

- **Secretos:** viven solo en `.env` (ignorado por git). `.env.example` está completo y sin valores, y una prueba lo
  verifica.
- **Autenticación:** todas las rutas `/api/*`, salvo `/api/health`, exigen `X-API-Key` (comparación en tiempo
  constante). El WebSocket exige la clave en el primer mensaje, nunca en la URL.
- **Sin órdenes reales:** el cliente de MEXC solo permite `GET` a cuatro rutas públicas. El backend no arranca si
  `TRADING_MODE` no es `paper`, si hay claves de MEXC en el entorno o si `MEXC_BASE_URL` no es el host público.
- **Endurecimiento:** CORS con lista blanca, 10 intentos fallidos por IP y minuto (luego 429 o 4429), cabeceras de
  seguridad.
- **LLM:** es local (se avisa si `OLLAMA_URL` no es loopback o red privada) y tiene temperatura 0. Sus prompts están
  versionados con sha256 y verificados al arrancar. El texto externo pasa por un filtro de inyección. No recibe
  herramientas ni puede crear órdenes ni cambiar tamaños.
- **Artefactos del modelo:** sus hashes se verifican **antes** de abrir cualquier `.pkl`.

## Limitaciones conocidas

- **Evaluación final y redes:** la evaluación única en TE (WP-11B) y la MLP/LSTM de Colab T4 (WP-9) están
  pendientes. Hasta entonces, la elección de modelo es provisional.
- **β, θ y pesos del consejo:** se dejaron neutros porque en VA hay muy pocas entradas candidatas para elegirlos. Los
  pesos se ajustan solos tras 20 resultados.
- **Deslizamiento de ADA:** se usa un solo valor de deslizamiento para todos los pares, y ADA es más caro de lo
  supuesto (ver tabla).
- **CI:** el flujo de CI está definido, pero solo corre en GitHub al hacer push.