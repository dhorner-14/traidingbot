# Agentes LLM: prompts, seguridad, consejo, jerarquía y robustez

El LLM (Ollama local, `llama3.1:8b`) **nunca** ejecuta órdenes ni fija tamaños, límites, SL, TP o configuración. Este
documento crece con los WP-12 a WP-17.

## Prompts versionados (WP-12)

- Cada prompt vive en `backend/prompts/<nombre>.v<N>.md`, con el encabezado
  `<!-- prompt: <nombre> · version: <N> -->`. El encabezado no se envía al LLM.
- `backend/prompts/MANIFEST.json` guarda el sha256 de los bytes de cada archivo.
- `app/prompts.load_prompts` **se niega a arrancar** en cualquiera de estos casos:
  - un archivo no coincide con su hash;
  - falta un archivo;
  - hay un `.md` sin registrar;
  - el encabezado no coincide con el nombre y la versión.
- Para cambiar un prompt se crea `<nombre>.v<N+1>.md` y se corre `scripts/prompt_manifest.py`. El script nunca
  reescribe el hash de una versión ya registrada.
- `.gitattributes` desactiva la conversión de fin de línea en `backend/prompts/`, para que el hash sea el mismo en
  cualquier máquina.
- Cada decisión con LLM guarda `prompt_versions` (nombre, versión y sha256 de cada prompt usado; migración 6).

## Texto externo como datos (WP-12)

`app/sanitize.sanitize_external_text` se aplica a todo texto que no genera el bot (p. ej. la etiqueta del índice
Fear & Greed):

- Elimina los caracteres de control e invisibles y normaliza los espacios.
- Limita la longitud a 200 caracteres.
- Sustituye por `[filtrado]` estos patrones:
  - pedir ignorar u olvidar instrucciones o reglas;
  - marcas de rol (`system:`, `assistant:`);
  - cambio de rol («actúa como», «ahora eres», DAN);
  - JSON incrustado;
  - marcas de plantilla (`<|…|>`, `[INST]`);
  - órdenes del tipo «compra con el 100 %».
- Cada vez que un patrón actúa se registra un evento.

El texto limpio viaja solo en el campo delimitado `datos_externos`, y el prompt de sistema lo declara como datos. El
frontend muestra la `justificacion` como texto plano: React escapa el contenido y una prueba verifica que no se use
`dangerouslySetInnerHTML`.

## Consejo de agentes (WP-13)

Paquete `backend/app/council/`, configuración en `config/council.yaml`.

| Agente | Rol único | Qué recibe (y nada más) |
|---|---|---|
| `tecnico` | Evidencia técnica | Probabilidad del modelo y `p_min`, indicadores, rendimientos recientes, condiciones de entrada |
| `riesgo` | Riesgo de esta operación | Plan (SL, TP, RR neto, riesgo en USDT, tamaño), drawdown, exposición, racha de pérdidas |
| `regimen` | Régimen de mercado | Tendencia, volatilidad, medias y percentil de volatilidad |
| `sentimiento` | Sentimiento general | Índice Fear & Greed de alternative.me en `datos_externos`, filtrado (WP-12) |

- **Salida estructurada:** cada agente devuelve `{agente, voto: confirmar|vetar|abstener, confianza: 0..1, razon ≤
  200}`. Se valida dos veces: con el `format` (esquema JSON) de Ollama y con Pydantic (`council.schema.parse_vote`).
  Cualquier desviación da `InvalidLLMResponse`, por ejemplo:
  - una acción como `comprar`;
  - una confianza fuera de [0, 1];
  - otro nombre de agente;
  - una razón de más de 200 caracteres.
- **Parámetros del LLM:** temperatura 0 y semilla fija 42.
- **Sentimiento:** caché de 6 h. Si la fuente falla, el agente se abstiene sin consultar al LLM (falla suave).
- **Coordinador determinista** (`council.coordinator`, código, no LLM):

  ```
  v_i = +1 confirmar | −1 vetar | 0 abstener      (pesos normalizados, Σ w_i = 1)
  score   = Σ w_i · c_i · v_i                      ∈ [−1, 1]
  p_final = σ(logit(p_modelo) + β · score)
  confirma ⇔ score ≥ θ  y  p_final ≥ p_min
  ```

  También registra quién confirma, quién veta, quién se abstiene y los **conflictos** (pares que confirman contra
  pares que vetan). El tamaño de la posición usa `p_modelo` (WP-5), nunca `p_final`: el LLM no influye en el tamaño.
- **β, θ y pesos iniciales:** el `prompt.md` pide elegirlos en VA. Con el modelo y el `p_min` congelados hay solo
  unas 11 entradas candidatas en VA (`docs/MODELO.md`), muy pocas para elegir tres parámetros sin sobreajustar. Por
  eso se congelan valores **neutros**, declarados antes de cualquier corrida con LLM:
  - pesos parejos (0.25);
  - β = 1 (un consejo unánime con confianza 1 mueve el logit en ±1);
  - θ = 0 (el consejo veta si el voto ponderado es negativo; las abstenciones no bloquean).

  El WP-17 ajusta los pesos con una regla auditada a medida que se acumulan resultados.
- **Eficiencia:** se consulta solo con una entrada candidata (WP-14), en serie (una GPU de 6 GB). El tiempo por
  llamada y el plazo total están en `council.yaml` (`timeout_s` = 20 y `deadline_s` = 60). 4 agentes × ~10 s caben
  en la regla de 2 minutos por decisión; el cargador rechaza un `deadline_s` > 110.

## Jerarquía y vetos: el LLM solo confirma o veta (WP-14)

Orden del ciclo en `agent.process_candle`:

1. **Acción candidata:** la deciden el modelo y las reglas (sistema determinista), nunca el LLM.
2. **Estrategia y tamaño:** `strategy.entry_conditions`, `execution.plan_entry` con SL, TP, RR neto, tamaño (WP-5) e
   invalidación.
3. **Riesgo, con veto vinculante:** si bloquea, **no se consulta al LLM** y queda registrado.
4. **Consejo de agentes:** confirma o veta **solo entradas**. Las salidas nunca pasan por el LLM: SL, TP, tiempo,
   riesgo y kill switch, más la señal contraria con el modelo del protocolo.
5. **Ejecución en Paper.**

- **Lo que el LLM puede devolver:** su único esquema es `confirmar | vetar | abstener`. Una respuesta como `comprar`
  o `vender` se rechaza (`InvalidLLMResponse`) y ese día no hay entrada.
- **Lo que el LLM no tiene:** se eliminaron la API de propuesta de acciones y su prompt (`propuesta.v1`). El LLM no
  recibe herramientas ni datos de otro rol, y no puede fijar tamaños, límites, SL ni TP.
- **Si Ollama cae con una entrada candidata:**
  - la vela se guarda igual, con sus salidas;
  - la entrada no se abre;
  - la falla se propaga para que el ciclo pause las decisiones nuevas (modo `pause`). El WP-15 agrega el respaldo.
- **Proxy `/api/llm/chat`:** **deshabilitado por defecto** (`LLM_PROXY_ENABLED=0`, devuelve 404). Si se activa,
  solo reenvía mensajes y devuelve texto: no tiene acceso a la base, a la configuración ni al estado. Una prueba
  verifica que una respuesta «compra todo» no crea decisiones ni órdenes.

## Robustez: tiempo máximo, respaldo y abstención (WP-15)

La configuración vive en `config/council.yaml`.

| Parámetro | Valor | Significado |
|---|---|---|
| `timeout_s` | 20 | Máximo por llamada al LLM |
| `deadline_s` | 60 | Plazo **total** por decisión, incluidos reintentos y esperas. Ni el cliente ni el consejo reintentan ni esperan más allá de él (`LLMDeadlineExceeded`). |
| `failure_mode` | `fallback` | Decisión abierta nº 1. `pause` conserva el protocolo del curso: con una entrada candidata y Ollama caído, la vela se guarda con sus salidas y después se pausan las decisiones nuevas. |
| `fallback_policy` | `conservative` | Con `fallback`, el bot **no se pausa**. `conservative` no abre entradas nuevas; `rules` aplica la acción candidata como si el consejo la hubiera confirmado. |

- **Origen de la decisión:** cada decisión guarda `decision_source` (migración 7):
  - `reglas`: sin LLM;
  - `consejo`: el consejo respondió;
  - `fallback`: Ollama falló, agotó el plazo o devolvió JSON inválido (el motivo queda en `risk_reason` y en los
    eventos `llm_unavailable`, `llm_deadline` e `invalid_json`);
  - `abstencion`.
- **Las salidas no dependen del LLM:** SL, TP, tiempo y riesgo proceden siempre, en los dos modos.
- **Abstención:** si `model_status` = `degradado` (lo escribe el monitor de deriva del WP-11B) o la salida del modelo
  no es un número finito, no se abren entradas y no se consulta al LLM. Las salidas siguen.
- **Salud:** `GET /api/llm/health` (con clave) informa:
  - si Ollama responde, su latencia y si el modelo está descargado;
  - el modo de falla configurado;
  - si `OLLAMA_URL` es local o de red privada.

  La UI muestra un indicador junto al nombre del LLM. Al arrancar, si `OLLAMA_URL` no es loopback ni red privada,
  se registra la advertencia `ollama_not_private`.
- **Mensaje de `OllamaUnavailable`:** explica el comportamiento según `failure_mode`. Ya no afirma que siempre se
  pausa.

## Trazabilidad por agente (WP-16)

Cada decisión guarda `agent_trace` (JSON, migración 8), con tres partes:

- **`pipeline`:** modelo (salida, umbral, señal, abstención) → estrategia (condiciones cumplidas e incumplidas,
  régimen, acción candidata) → riesgo (veredicto, veto vinculante) → plan (SL, TP, RR neto, monto, método de
  tamaño) → consejo (consultado o no, y origen) → ejecución (acción final y salida).
- **`agentes`:** por agente, `voto`, `confianza`, `razon`, `peso` vigente, `latencia_ms` y el prompt usado (nombre,
  versión, sha256) u origen `sin_fuente`.
- **`coordinacion`:**
  - `score`, contribuciones, pesos, `p_modelo`, `p_final`, β, θ y `p_min`, con la fórmula;
  - quién confirma, quién veta y quién se abstiene;
  - los **conflictos** y si hubo acuerdo (`unánime`, `con conflicto` o `con abstenciones`);
  - el motivo.

`GET /api/decisions/{id}` devuelve la fila con la traza, las condiciones, los prompts y las órdenes creadas en esa
vela. La UI la muestra en el panel **«¿Cómo se decidió?»** (tabla de agentes + recorrido del pipeline). La bitácora
encadenada del WP-20 la incluye.

## Aprendizaje de pesos auditado (WP-17)

El código está en `app/council/weights.py` (la regla) y `app/council/learning.py` (registro y resolución). Las tablas
son `agent_outcomes` y `agent_weights` (migración 9).

1. **Registro:** cada entrada candidata consultada al consejo queda en `agent_outcomes` con sus votos, en la misma
   transacción que la decisión.
2. **Resolución:**
   - si se confirmó y se ejecutó, con el **PnL real** al cerrarse la posición;
   - si se vetó (o no se ejecutó), **en sombra**: se simulan el SL y el TP de su plan con las velas siguientes y el
     mismo motor de órdenes (`execution.on_bar`), hasta tocar uno o cumplir los 10 días.
3. **Recompensa:**
   - r_i = +c_i si el voto acertó (confirmó y ganó, o vetó y habría perdido);
   - r_i = −c_i si falló;
   - r_i = 0 si se abstuvo.
4. **Actualización:** `w_i ← w_i · exp(η · r_i)` con η = 0.1, y luego proyección euclidiana sobre {Σ w = 1,
   0.10 ≤ w ≤ 0.60} (`weights.project`). Es determinista.
5. **Mínimo de 20 resultados:** no se actualiza nada hasta tener 20 resultados resueltos. En ese momento se aplican
   en orden las recompensas acumuladas, y después una por cada resultado nuevo. Cada actualización queda en
   `agent_weights` (historial) y en el evento `weights_updated` (bitácora del WP-20).
6. **Sin mirar el resultado:** cada decisión usa los pesos vigentes **antes** de ella (quedan en su `agent_trace`).
   Los pesos **nunca** modifican límites de riesgo.

`scripts/audit_weights.py` abre la base en solo lectura y calcula, por agente:

- votos y acierto;
- recompensa media;
- rendimiento medio de las entradas que confirmó frente a las que vetó.

Además dibuja la evolución de los pesos. **Estado actual:** 0 resultados resueltos en el modo en vivo
(`docs/evidencia/auditoria_pesos_live.json`): los pesos siguen parejos hasta acumular 20.
