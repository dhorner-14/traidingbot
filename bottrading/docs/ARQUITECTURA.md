# Arquitectura

El sistema tiene tres partes separadas: **frontend** (React), **backend/gateway** (FastAPI) y **broker Paper**
(simulador local). Las dos dependencias externas son de solo lectura (MEXC público) o locales (Ollama). Ninguna
ruta envía órdenes reales: el cliente de MEXC usa una lista blanca de rutas públicas y el backend no arranca con
claves de trading en el entorno.

## 1. Componentes y flujos REST y WebSocket

```mermaid
flowchart LR
    subgraph Navegador
        UI["Frontend React<br/>(clave solo en memoria)"]
    end
    subgraph Backend["Backend / gateway — FastAPI (127.0.0.1:8000)"]
        API["API REST /api/*<br/>X-API-Key · CORS · límite 429"]
        WS["WebSocket /ws<br/>auth en el 1.er mensaje · latido 20 s"]
        HUB["Hub de tiempo real<br/>(call_soon_threadsafe)"]
        AG["Agente (hilo propio)<br/>modelo → estrategia → riesgo → consejo"]
        RISK["Riesgo determinista<br/>(veto vinculante)"]
        COUNCIL["Consejo de agentes<br/>técnico · riesgo · régimen · sentimiento"]
        BROKER["Broker Paper<br/>execution.py + paper.py"]
        DB[("SQLite<br/>decisiones · órdenes · audit_log encadenado")]
        FEED["PriceFeed<br/>sondeo del ticker"]
    end
    MEXC["MEXC REST público<br/>klines · ticker · depth · exchangeInfo"]
    OLL["Ollama local<br/>llama3.1:8b (loopback)"]
    FNG["alternative.me<br/>Fear & Greed (histórico)"]

    UI -- "REST (JSON) + X-API-Key" --> API
    UI <-- "WebSocket: status · price · decision · order · event" --> WS
    API --> AG
    API --> DB
    WS --> HUB
    AG --> RISK
    AG --> COUNCIL
    AG --> BROKER
    AG -- "una transacción por vela" --> DB
    AG -- publica --> HUB
    FEED -- publica --> HUB
    AG -- "velas cerradas (GET)" --> MEXC
    FEED -- "ticker (GET)" --> MEXC
    COUNCIL -- "voto JSON (temperatura 0)" --> OLL
    COUNCIL -- "texto filtrado" --> FNG
```

## 2. Flujo de decisión (entregable nº 2)

Una decisión por vela diaria **cerrada** y por par. El LLM solo interviene en el paso 6, y solo para confirmar o
vetar una entrada ya aprobada por el riesgo.

```mermaid
flowchart TD
    A["1. Velas cerradas de MEXC<br/>(sin la vela en curso; validadas; datos frescos)"] --> B["2. Gestión de órdenes abiertas<br/>SL / TP / entradas pendientes con la vela"]
    B --> C["3. Variables (28, solo pasado)<br/>→ probabilidad calibrada «TP antes que SL»"]
    C --> D{"4. ¿prob ≥ p_min?<br/>¿condiciones de entrada?<br/>(tendencia, volatilidad)"}
    D -- no --> H0["Sin entrada<br/>(las salidas siguen su curso)"]
    D -- sí --> E["5. Plan antes de la orden<br/>entrada · SL · TP · RR neto ≥ 1 · tamaño (riesgo fijo / Kelly) · invalidación"]
    E --> F{"Riesgo determinista<br/>(veto vinculante)"}
    F -- bloquea --> H1["Sin entrada<br/>(no se consulta al LLM)"]
    F -- aprueba --> G{"6. Consejo de agentes<br/>confirmar / vetar / abstener<br/>coordinador: score = Σ w·c·v"}
    G -- veta --> H2["Sin entrada<br/>(resultado en sombra para los pesos)"]
    G -- "Ollama caído / plazo / JSON inválido" --> R["Respaldo: conservative o rules<br/>(decision_source = fallback)"]
    G -- confirma --> I["7. Orden Paper<br/>entrada + bracket OCO (SL/TP)"]
    R -- rules --> I
    R -- conservative --> H3["Sin entrada"]
    I --> J["8. Una transacción: decisión + órdenes + estado<br/>+ registro en audit_log (hash encadenado)"]
    H0 --> J
    H1 --> J
    H2 --> J
    H3 --> J
    J --> K["Publicación por WebSocket"]
```

### Secuencia (vela con entrada candidata)

```mermaid
sequenceDiagram
    autonumber
    participant M as MEXC (público)
    participant A as Agente
    participant R as Riesgo
    participant C as Consejo
    participant O as Ollama local
    participant B as Broker Paper
    participant D as SQLite + audit_log
    participant U as UI (WebSocket)

    A->>M: GET klines (velas cerradas)
    M-->>A: OHLCV
    A->>B: on_bar: SL/TP y entradas pendientes con la vela
    A->>A: variables → probabilidad → condiciones → plan (SL, TP, tamaño, invalidación)
    A->>R: evaluate(contexto)
    alt el riesgo bloquea
        R-->>A: bloqueado (sin LLM)
    else aprueba
        R-->>A: ok, monto máximo
        loop técnico, riesgo, régimen (sentimiento: dato histórico o abstención)
            C->>O: voto JSON (temperatura 0, semilla 42, plazo total 60 s)
            O-->>C: {voto, confianza, razon}
        end
        C-->>A: confirma / veta (coordinador determinista)
        A->>B: orden de entrada + bracket OCO (si confirma)
    end
    A->>D: record_step en UNA transacción (+ hash encadenado)
    A-->>U: decision / order / status
```

## 3. Capas y archivos

| Capa | Archivos | Documentación |
|---|---|---|
| Frontend | `frontend/src/` (App, CandleChart, DecisionTrace, RiskPanel, liveSocket) | `docs/API.md` (tiempo real) |
| Backend/gateway | `backend/app/main.py`, `realtime.py`, `config.py` | `docs/API.md` |
| Decisión | `agent.py`, `model.py`, `dataset.py`, `strategy.py`, `sizing.py`, `risk.py` | `docs/ESTRATEGIA.md`, `docs/MODELO.md`, `docs/RIESGO.md`, `docs/TAMANO.md` |
| IA | `council/`, `llm.py`, `prompts.py`, `sanitize.py`, `backend/prompts/` | `docs/AGENTES.md` |
| Broker Paper | `execution.py`, `paper.py`, `costs.py` | `docs/ESTRATEGIA.md`, `docs/COSTOS.md` |
| Datos | `mexc.py` (lista blanca), `backtest.py` (`CsvMexc`) | `docs/DATOS.md` |
| Persistencia | `db.py` (migraciones, transacciones, `audit_log`) | `docs/BITACORA.md` |
