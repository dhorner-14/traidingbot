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
