"""API del bot. Ejecutar:  uvicorn app.main:create_app --factory --port 8000   (desde backend/)

TODOS los endpoints /api/* (salvo /api/health) exigen la cabecera X-API-Key. No existe ninguna ruta de órdenes reales.
"""
from __future__ import annotations

import json

import asyncio
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .agent import Agent
from .config import ROOT, load_council, load_strategy, MODES, Settings, load_risk, load_settings, save_risk
from .db import Database
from .errors import ConfigError, InvalidCandleData, MexcUnavailable, OllamaUnavailable
from . import realtime
from .llm import OllamaClient, is_local_or_private
from .realtime import Hub, PollingPriceFeed
from .mexc import MexcClient
from .model import load_models


class ReplayBody(BaseModel):
    steps: int = Field(20, ge=1, le=120)          # 120: repetición controlada de la demo (docs/DEMO.md)
    use_llm: bool | None = None
    reset: bool = True
    symbols: list[str] | None = None


class RiskUpdate(BaseModel):
    max_total_exposure: float | None = Field(None, gt=0, le=1)
    max_position_fraction: float | None = Field(None, gt=0, le=1)
    max_daily_loss: float | None = Field(None, gt=0, le=1)
    max_data_age_hours: float | None = Field(None, gt=0, le=240)
    slippage_bps: float | None = Field(None, ge=0, le=500)
    spread_bps: float | None = Field(None, ge=0, le=500)
    cost_profile: Literal["protocolo", "academico", "mexc_verificar"] | None = None


class RearmBody(BaseModel):
    confirm: str = Field(description='Debe ser exactamente "REARMAR" (confirmación explícita)')


class KillBody(BaseModel):
    reason: str = Field("kill switch manual", max_length=200)


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=4000)


class ChatBody(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=10)


class ErrorOut(BaseModel):
    detail: str = Field(description="Mensaje en español que explica qué pasó y cómo resolverlo")


class HealthOut(BaseModel):
    ok: bool
    status: str
    trading_mode: Literal["paper"]


class AuditVerifyOut(BaseModel):
    ok: bool
    n: int
    ultimo_hash: str | None = None
    primer_id_roto: int | None = None
    motivo: str | None = None


class LlmHealthOut(BaseModel):
    disponible: bool
    url: str | None = None
    modelo: str | None = None
    modelo_descargado: bool | None = None
    latencia_ms: float | None = None
    error: str | None = None
    failure_mode: str | None = None
    fallback_policy: str | None = None
    timeout_s: float | None = None
    deadline_s: float | None = None
    url_local_o_privada: bool | None = None


# Errores documentados en OpenAPI (docs/API.md, «Reintentos y errores»)
ERR_AUTH: dict[int | str, dict[str, Any]] = {401: {"model": ErrorOut, "description": "Falta X-API-Key o es incorrecta"},
            429: {"model": ErrorOut, "description": "Demasiados intentos fallidos de autenticación (por IP y minuto)"},
            422: {"description": "Parámetros o cuerpo inválidos (validación Pydantic)"}}
ERR_DEP: dict[int | str, dict[str, Any]] = {**ERR_AUTH, 503: {"model": ErrorOut, "description": "MEXC u Ollama no disponibles (tras sus reintentos)"}}



def create_app(settings: Settings | None = None, agent: Agent | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    if agent is None:
        risk = load_risk(settings.risk_path)
        db = db or Database(settings.db_path)
        assert db is not None
        store: Database = db
        strategy = load_strategy()
        models = load_models(settings.models_dir, risk.symbols, strategy.modelo)
        council_cfg = load_council()
        llm: Any
        mexc: Any
        if settings.demo_mode:                          # WP-23: sin MEXC, sin Ollama, sin claves reales
            from .demo import DemoLLM, DemoMexc
            llm, mexc = DemoLLM(), DemoMexc(risk.symbols, ROOT / "data" / "demo")
            store.log_event("info", "demo", "demo_mode", "Modo demo: velas de muestra (fechas desplazadas) y "
                            "consejo simulado por reglas. Sigue siendo Paper y exige la API key.")
        else:
            llm = OllamaClient(settings.ollama_url, settings.ollama_model, timeout=council_cfg.timeout_s)
            mexc = MexcClient(settings.mexc_base_url,
                              on_blocked=lambda msg: store.log_event("error", "security", "real_trading_blocked", msg))
        from .council import Council
        from .council.sentiment import FearGreed
        sentiment = None
        if council_cfg.sentiment.get("enabled", True) and not settings.demo_mode:
            sentiment = FearGreed(cache_hours=council_cfg.sentiment.get("cache_hours", 6),
                                  timeout_s=council_cfg.sentiment.get("timeout_s", 5),
                                  on_filtered=lambda o, c: db.log_event("warn", "llm", "prompt_injection_filtered", c),
                                  on_error=lambda msg: db.log_event("warn", "sentiment", "source_unavailable", msg))
        council = Council(llm, council_cfg, sentiment=sentiment)
        agent = Agent(risk, db, mexc, llm, models, poll_seconds=settings.poll_seconds, strategy=strategy,
                      council=council)
    db = agent.db
    if not is_local_or_private(settings.ollama_url):    # el LLM debe ser local o de red privada
        db.log_event("warn", "security", "ollama_not_private",
                     f"OLLAMA_URL={settings.ollama_url} no es loopback ni red privada: los datos de la decisión "
                     "saldrían del equipo. Usa un Ollama local.")
    if getattr(agent.mexc, "on_blocked", "absent") is None:     # cliente inyectado: registrar igual los bloqueos
        agent.mexc.on_blocked = lambda msg: db.log_event("error", "security", "real_trading_blocked", msg)

    hub = Hub()
    agent.publish = hub.publish  # type: ignore[method-assign]
    db.on_event = lambda e: hub.publish("event", e)  # type: ignore[assignment]
    feed = PollingPriceFeed(agent.mexc, agent.risk.symbols, hub.publish, settings.price_poll_seconds)

    @asynccontextmanager
    async def lifespan(app):
        hub.attach(asyncio.get_running_loop())
        feed.start()
        yield
        feed.stop()
        agent.shutdown()

    app = FastAPI(title="Bot de trading Paper (MEXC datos públicos)", version="1.0", lifespan=lifespan)
    app.state.agent = agent
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["X-API-Key", "Content-Type"])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # Límite de intentos fallidos de autenticación: ventana deslizante de 60 s por IP. La clave nunca se registra.
    failures: dict[str, deque] = defaultdict(deque)
    fail_lock = threading.Lock()

    def _recent_failures(ip: str, now: float) -> deque:
        q = failures[ip]
        while q and now - q[0] > 60:
            q.popleft()
        return q

    def require_key(request: Request, x_api_key: str | None = Header(default=None)):
        ip = request.client.host if request.client else "desconocida"
        now = time.monotonic()
        with fail_lock:
            if len(_recent_failures(ip, now)) >= settings.auth_fail_limit:
                db.log_event("warn", "auth", "rate_limited", f"Demasiados intentos fallidos desde {ip}; se responde 429")
                raise HTTPException(429, "Demasiados intentos fallidos de autenticación. Espera un minuto.")
        if not x_api_key:
            with fail_lock:
                failures[ip].append(now)
            db.log_event("warn", "auth", "missing_key", "Solicitud sin X-API-Key rechazada")
            raise HTTPException(401, "Falta la cabecera X-API-Key.")
        if not secrets.compare_digest(x_api_key.encode(), settings.api_key.encode()):
            with fail_lock:
                failures[ip].append(now)
            db.log_event("warn", "auth", "bad_key", "Solicitud con API key incorrecta rechazada")
            raise HTTPException(401, "API key incorrecta.")

    auth = [Depends(require_key)]

    def check_mode(mode: str) -> str:
        if mode not in MODES:
            raise HTTPException(422, f"mode debe ser uno de {MODES}.")
        return mode

    app.state.hub = hub

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        """Tiempo real (WP-19). La clave NO va en la URL: el primer mensaje debe ser {"type":"auth","key":...}
        dentro de 5 s; si no, se cierra con 4401. Mismo límite de intentos fallidos que la API REST (4429)."""
        ip = websocket.client.host if websocket.client else "?"
        await websocket.accept()
        now = time.monotonic()                               # mismo reloj que el límite de la API REST
        with fail_lock:
            limited = len(_recent_failures(ip, now)) >= settings.auth_fail_limit
        if limited:
            db.log_event("warn", "auth", "rate_limited", f"WebSocket: demasiados intentos fallidos desde {ip}")
            await websocket.close(code=4429)
            return
        try:
            msg = await asyncio.wait_for(websocket.receive_json(), realtime.AUTH_TIMEOUT_S)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError, KeyError):
            msg = None
        key = msg.get("key") if isinstance(msg, dict) and msg.get("type") == "auth" else None
        if not isinstance(key, str) or not secrets.compare_digest(key.encode(), settings.api_key.encode()):
            with fail_lock:
                failures[ip].append(now)
            db.log_event("warn", "auth", "ws_auth_failed", f"WebSocket sin clave válida desde {ip}")
            try:
                await websocket.close(code=4401)
            except RuntimeError:
                pass
            return
        q = hub.subscribe()
        try:
            await websocket.send_json({"type": "hello", "data": {"channels": list(realtime.CHANNELS),
                                                                 "heartbeat_s": realtime.HEARTBEAT_S}})
            await websocket.send_json({"type": "status", "data": {"status": agent.status,
                                                                  "pause_reason": agent.pause_reason}})

            async def sender():
                while True:
                    try:
                        m = await asyncio.wait_for(q.get(), realtime.HEARTBEAT_S)
                    except asyncio.TimeoutError:
                        m = {"type": "ping", "ts": time.time()}
                    await websocket.send_json(m)

            async def receiver():
                while True:
                    await websocket.receive_text()           # solo para detectar el cierre; se ignora el contenido

            tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for x in pending:
                x.cancel()
        except WebSocketDisconnect:
            pass
        finally:
            hub.unsubscribe(q)

    @app.get("/api/health", response_model=HealthOut)
    def health():
        return {"ok": True, "status": agent.status, "trading_mode": settings.trading_mode}

    @app.get("/api/status", dependencies=auth, responses=ERR_AUTH)
    def status(mode: str = "live"):
        snap = agent.snapshot(check_mode(mode))
        snap["trading_mode"] = settings.trading_mode
        snap["risk"] = {k: v for k, v in agent.risk.to_dict().items() if k != "symbol_rules"}
        snap["risk"]["delta"] = {s: r.delta for s, r in agent.risk.symbol_rules.items()}
        snap["llm"] = ({"model": "demo-reglas (simulado)", "url": "demo"} if settings.demo_mode else
                       {"model": settings.ollama_model, "url": settings.ollama_url})
        snap["demo_mode"] = settings.demo_mode
        return snap

    @app.post("/api/start", dependencies=auth, responses=ERR_DEP)
    def start():
        agent.start()
        return {"status": agent.status}

    @app.post("/api/pause", dependencies=auth, responses=ERR_AUTH)
    def pause():
        agent.pause("pausa manual")
        return {"status": agent.status}

    @app.post("/api/stop", dependencies=auth, responses=ERR_AUTH)
    def stop():
        agent.stop()
        return {"status": agent.status, "nota": "Detener NO liquida posiciones; usa /api/liquidate si quieres cerrarlas."}

    @app.post("/api/kill", dependencies=auth, responses=ERR_AUTH)
    def kill(mode: str = "live", body: KillBody | None = None):
        """Bloquea todas las entradas y cancela las pendientes; los SL/TP protectores siguen activos."""
        return agent.kill(check_mode(mode), body.reason if body else "kill switch manual")

    @app.post("/api/rearm", dependencies=auth, responses=ERR_AUTH)
    def rearm(body: RearmBody, mode: str = "live"):
        if body.confirm != "REARMAR":
            raise HTTPException(422, 'Para rearmar envía {"confirm": "REARMAR"}: es una acción explícita.')
        return agent.rearm(check_mode(mode))

    @app.get("/api/candles", dependencies=auth, responses=ERR_DEP)
    def candles(symbol: str, interval: str = "1d", limit: int = Query(200, ge=30, le=500), mode: str = "live"):
        """Velas cerradas + indicadores + marcadores de operaciones + niveles SL/TP (WP-18). Solo lectura."""
        from .chart import chart_payload
        mode = check_mode(mode)
        if symbol not in agent.risk.symbols:
            raise HTTPException(422, f"Símbolo no configurado: {symbol!r}. Opciones: {agent.risk.symbols}.")
        allowed = list(agent.strategy.display_intervals)
        if interval not in allowed:
            raise HTTPException(422, f"Intervalo no soportado: {interval!r}. Opciones: {allowed}.")
        try:
            cs = agent.chart_candles(symbol, interval, limit)
        except (MexcUnavailable, InvalidCandleData) as exc:
            raise HTTPException(503, str(exc))
        return chart_payload(symbol, interval, cs, db.orders(mode, symbol, 100000), db.get_sleeve(mode, symbol),
                             db.open_paper_orders(mode, symbol))

    @app.get("/api/risk/status", dependencies=auth, responses=ERR_AUTH)
    def risk_status(mode: str = "live"):
        return agent.risk_status(check_mode(mode))

    @app.post("/api/liquidate", dependencies=auth, responses=ERR_DEP)
    def liquidate(mode: str = "live"):
        try:
            return {"liquidadas": agent.liquidate(check_mode(mode))}
        except (MexcUnavailable, InvalidCandleData) as exc:
            raise HTTPException(503, str(exc))

    @app.post("/api/cycle/run", dependencies=auth, responses=ERR_DEP)
    def run_cycle():
        if agent.status != "running":
            raise HTTPException(409, f"El agente está en '{agent.status}'. Pulsa Iniciar antes de ejecutar un ciclo.")
        return agent.run_live_cycle()

    @app.post("/api/replay/run", dependencies=auth, responses=ERR_DEP)
    def replay(body: ReplayBody):
        bad = [s for s in (body.symbols or []) if s not in agent.risk.symbols]
        if bad:
            raise HTTPException(422, f"Símbolos no permitidos: {bad}.")
        try:
            return agent.replay(body.steps, body.symbols, body.use_llm, body.reset)
        except (MexcUnavailable, InvalidCandleData) as exc:
            raise HTTPException(503, str(exc))

    @app.get("/api/decisions", dependencies=auth, responses=ERR_AUTH)
    def decisions(mode: str = "live", symbol: str | None = None, limit: int = Query(100, ge=1, le=1000)):
        return db.decisions(check_mode(mode), symbol, limit)

    @app.get("/api/decisions/{decision_id}", dependencies=auth, responses=ERR_AUTH)
    def decision_detail(decision_id: int):
        """Decisión completa (WP-16): fila, traza por agente, condiciones, prompts y órdenes creadas en esa vela."""
        d = db.decision(decision_id)
        if d is None:
            raise HTTPException(404, f"No existe la decisión {decision_id}.")
        for k in ("agent_trace", "entry_conditions", "prompt_versions", "sizing_detail"):
            if d.get(k):
                try:
                    d[k] = json.loads(d[k])
                except ValueError:
                    raise HTTPException(500, f"La columna {k} de la decisión {decision_id} no es JSON válido.")
        d["ordenes"] = db.paper_orders_for_decision(decision_id)
        return d

    @app.get("/api/execution/report", dependencies=auth, responses=ERR_AUTH)
    def execution_report(mode: str = "live"):
        """Deslizamiento supuesto contra medido con el libro público (WP-22), por lado y total."""
        from .slippage import summary
        rows = [o for o in db.orders(check_mode(mode), None, 1_000_000) if o.get("slip_real_bps") is not None]
        out = {"modo": mode, "modelo_deslizamiento": agent.risk.slippage_model,
               "supuesto_bps": agent.risk.spread_bps + agent.risk.slippage_bps,
               "medido_total": summary(o["slip_real_bps"] for o in rows)}
        for side in ("buy", "sell"):
            out[f"medido_{side}"] = summary(o["slip_real_bps"] for o in rows if o["side"] == side)
        out["nota"] = ("Solo ejecuciones a mercado en vivo (Paper). Muestreo del libro con montos reales: "
                       "scripts/measure_slippage.py → docs/evidencia/deslizamiento_libro.json.")
        return out

    @app.get("/api/audit/verify", dependencies=auth, responses=ERR_AUTH, response_model=AuditVerifyOut)
    def audit_verify():
        """Recorre la cadena de hashes (WP-20): «ok» o el primer id roto."""
        return db.verify_audit()

    @app.get("/api/audit/export", dependencies=auth, responses=ERR_AUTH)
    def audit_export(format: str = Query("jsonl", pattern="^(jsonl|csv)$"), from_id: int | None = Query(None, alias="from"),
                     to_id: int | None = Query(None, alias="to")):
        """Exporta la bitácora (jsonl o csv). Incluye el hash final para verificar la copia."""
        from fastapi.responses import PlainTextResponse
        rows = db.audit_rows(from_id, to_id)
        start_prev = rows[0]["prev_hash"] if rows else None
        final = rows[-1]["hash"] if rows else None
        if format == "jsonl":
            lines = [json.dumps({"id": r["id"], "ts": r["ts"], "kind": r["kind"], "payload": json.loads(r["payload_json"]),
                                 "prev_hash": r["prev_hash"], "hash": r["hash"]}, ensure_ascii=False) for r in rows]
            lines.append(json.dumps({"tipo": "cierre", "registros": len(rows), "hash_inicial_previo": start_prev,
                                     "hash_final": final}, ensure_ascii=False))
            return PlainTextResponse("\n".join(lines) + "\n", media_type="application/x-ndjson",
                                     headers={"Content-Disposition": "attachment; filename=bitacora.jsonl"})
        import csv as _csv
        import io
        buf = io.StringIO()
        w = _csv.writer(buf)
        w.writerow(["id", "ts", "kind", "payload_json", "prev_hash", "hash"])
        for r in rows:
            w.writerow([r["id"], r["ts"], r["kind"], r["payload_json"], r["prev_hash"], r["hash"]])
        w.writerow(["# hash_final", final, len(rows), "", start_prev, ""])
        return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=bitacora.csv"})

    @app.get("/api/orders", dependencies=auth, responses=ERR_AUTH)
    def orders(mode: str = "live", symbol: str | None = None, limit: int = Query(100, ge=1, le=1000)):
        return db.orders(check_mode(mode), symbol, limit)

    @app.get("/api/equity", dependencies=auth, responses=ERR_AUTH)
    def equity(mode: str = "live", symbol: str | None = None, limit: int = Query(500, ge=1, le=5000)):
        return db.equity_series(check_mode(mode), symbol, limit)

    @app.get("/api/metrics", dependencies=auth, responses=ERR_AUTH)
    def metrics_endpoint(mode: str = "live", symbol: str | None = None):
        if symbol is not None and symbol not in agent.risk.symbols:
            raise HTTPException(422, f"Símbolo no permitido: {symbol}.")
        return agent.performance(check_mode(mode), symbol)

    @app.get("/api/events", dependencies=auth, responses=ERR_AUTH)
    def events(limit: int = Query(100, ge=1, le=1000)):
        return db.events(limit)

    @app.put("/api/config/risk", dependencies=auth, responses=ERR_AUTH)
    def update_risk(body: RiskUpdate):
        changes = body.model_dump(exclude_none=True)
        applied = dict(changes)
        if "cost_profile" in changes:                       # un perfil fija también maker y taker
            prof = agent.risk.with_profile(changes["cost_profile"])
            applied.update(maker_fee_rate=prof.maker_fee_rate, taker_fee_rate=prof.taker_fee_rate)
        old = {k: getattr(agent.risk, k) for k in applied}
        for k, v in applied.items():
            setattr(agent.risk, k, v)
        try:
            agent.risk.validate()
        except ConfigError as exc:
            for k, v in old.items():
                setattr(agent.risk, k, v)
            raise HTTPException(422, str(exc))
        save_risk(agent.risk, settings.risk_path)
        db.log_event("info", "audit", "risk_config_changed", f"{old} → {changes}")
        return {"actualizado": changes}

    @app.get("/api/llm/health", dependencies=auth, responses=ERR_AUTH, response_model=LlmHealthOut)
    def llm_health():
        """Salud de Ollama (WP-15) y modo de falla configurado. No expone datos del bot."""
        h = agent.llm.health() if hasattr(agent.llm, "health") else {"disponible": False, "error": "sin cliente"}
        cfg = agent.council.cfg if agent.council is not None else None
        h.update({"failure_mode": cfg.failure_mode if cfg else None, "fallback_policy": cfg.fallback_policy if cfg else None,
                  "timeout_s": cfg.timeout_s if cfg else None, "deadline_s": cfg.deadline_s if cfg else None,
                  "url_local_o_privada": is_local_or_private(settings.ollama_url)})
        return h

    @app.post("/api/llm/chat", dependencies=auth, responses=ERR_DEP)
    def llm_chat(body: ChatBody):
        """Proxy autenticado hacia Ollama local, DESHABILITADO por defecto (LLM_PROXY_ENABLED=1 para activarlo).

        Solo reenvía mensajes al LLM y devuelve texto: no tiene acceso a la base, a la configuración ni al estado del
        bot, y su respuesta no se interpreta como acción (prueba test_llm_proxy_cannot_affect_the_bot)."""
        if not settings.llm_proxy_enabled:
            raise HTTPException(404, "Proxy del LLM deshabilitado (LLM_PROXY_ENABLED=0). No forma parte de la decisión.")
        try:
            content = agent.llm.chat_raw([m.model_dump() for m in body.messages])
        except OllamaUnavailable as exc:
            raise HTTPException(503, str(exc))
        return {"model": settings.ollama_model, "content": content}

    # Interfaz compilada (frontend/dist), si existe: así `make demo` o start.sh sirven todo en un solo puerto.
    dist = ROOT / "frontend" / "dist"
    if (dist / "index.html").exists():
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app
