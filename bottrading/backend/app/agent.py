"""Ciclo del agente (por vela diaria cerrada y por símbolo):

  velas cerradas → validar → variables → pronóstico → propuesta (LLM o regla) → riesgo → Paper → guardar → esperar

Estados del agente: stopped | running | paused. `stop` NO liquida: bloquea órdenes nuevas y deja la posición visible.
Liquidar es una acción explícita aparte (`liquidate`).
"""
from __future__ import annotations

import json
import math
import threading
import time
from time import perf_counter

from . import execution as X
from .config import RiskConfig, StrategyConfig, load_strategy
from .db import Database, now_iso
from .errors import (InvalidCandleData, InvalidLLMResponse, LLMDeadlineExceeded, MexcUnavailable,
                     ModelContractError, OllamaUnavailable, StaleDataError)
import numpy as np

from .features import indicators, returns
from .paper import PaperBroker
from .risk import RiskContext, evaluate, limit_breaches
from .strategy import entry_conditions

MIN_HISTORY = 120         # velas de historia por símbolo (SMA50 y percentil de volatilidad de 100 velas, WP-7)
HOUR_MS = 3_600_000


def candle_date(c) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(c.open_time / 1000))


class Agent:
    def __init__(self, risk: RiskConfig, db: Database, mexc, llm, models: dict, poll_seconds=300.0, use_llm=True,
                 clock=time.time, strategy: StrategyConfig | None = None, council=None):
        self.risk, self.db, self.mexc, self.llm, self.models = risk, db, mexc, llm, models
        self.strategy = strategy or load_strategy()
        if council is None and llm is not None:        # sin fuente de sentimiento: ese agente se abstiene
            from .config import load_council
            from .council import Council
            council = Council(llm, load_council())
        self.council = council
        self._last_book: dict = {}
        self.learner = None
        if council is not None:                        # WP-17: pesos auditados contra resultados reales y en sombra
            from .council.learning import WeightLearner
            self.learner = WeightLearner(db, council.cfg.weights, self.strategy, risk)
        self.poll_seconds, self.use_llm, self._clock = poll_seconds, use_llm, clock
        self._thread = None
        self._stop_evt = threading.Event()     # uno por hilo: al reiniciar se crea otro y el hilo viejo termina
        self._wake = threading.Event()         # despierta la espera entre ciclos (Iniciar revisa de inmediato)
        self._loop_lock = threading.Lock()     # decide de forma atómica si el hilo sigue o termina
        self._cycle_lock = threading.Lock()
        if self.db.get_state("status") == "running":      # reinicio del backend: no reanuda solo
            self.set_status("paused", "backend reiniciado: estado recuperado; pulsa Iniciar para reanudar")

    # ------------------------------------------------------------------ estado
    @property
    def status(self) -> str:
        return self.db.get_state("status", "stopped")

    @property
    def pause_reason(self) -> str:
        return self.db.get_state("pause_reason", "")

    @staticmethod
    def publish(channel: str, data) -> None:        # WP-19: main.py lo reemplaza por Hub.publish
        return None

    def _emit(self, channel: str, data):
        try:
            self.publish(channel, data)
        except Exception:                            # el tiempo real nunca debe afectar a la decisión
            pass

    def set_status(self, status: str, reason: str = ""):
        self.db.set_state("status", status)
        self.db.set_state("pause_reason", reason)
        self._emit("status", {"status": status, "pause_reason": reason})

    # ------------------------------------------------------------- riesgo (WP-6)
    def halted(self, mode="live", symbol: str | None = None) -> bool:
        """Bloqueo global (sin símbolo) o del símbolo indicado."""
        key = f"halted:{mode}" if symbol is None else f"halted:{mode}:{symbol}"
        return self.db.get_state(key, "0") == "1"

    def kill_switch_on(self, mode="live") -> bool:
        return self.db.get_state(f"kill:{mode}", "0") == "1"

    def _set_flag(self, key: str, on: bool, reason: str = ""):
        self.db.set_state(key, "1" if on else "0")
        self.db.set_state(f"{key}:reason", reason if on else "")
        self.db.set_state(f"{key}:ts", now_iso() if on else "")

    def _flag_info(self, key: str) -> dict:
        return {"activo": self.db.get_state(key, "0") == "1", "motivo": self.db.get_state(f"{key}:reason", ""),
                "desde": self.db.get_state(f"{key}:ts", "")}

    def loss_streak(self, mode="live") -> int:
        return int(self.db.get_state(f"loss_streak:{mode}", "0") or 0)

    def _update_streak(self, mode: str, pnls: list[float], symbol: str | None = None):
        """Racha de pérdidas consecutivas (operaciones cerradas en orden). Al alcanzar el límite: bloqueo global."""
        streak = self.loss_streak(mode)
        for pnl in pnls:
            streak = streak + 1 if pnl < 0 else 0
        self.db.set_state(f"loss_streak:{mode}", str(streak))
        if streak >= self.risk.max_consecutive_losses and not self.halted(mode):
            msg = f"racha de {streak} pérdidas consecutivas ≥ {self.risk.max_consecutive_losses}"
            self._set_flag(f"halted:{mode}", True, msg)
            self.db.log_event("error", "risk", "limit_reached", f"{msg}: compras bloqueadas en todos los símbolos",
                              symbol)

    def _portfolio_state(self, mode: str, symbol: str, total_now: float, candle_day: str, candle_pnl: float) -> dict:
        """Pérdida diaria del portafolio, drawdown diario y drawdown desde el máximo histórico.

        - Pérdida diaria: suma, en el día, del resultado de la vela de cada símbolo contra SU cierre anterior
          (`candle_pnl`), dividida por el patrimonio al inicio del día. Así, días sin el bot encendido no se
          convierten en una falsa «pérdida diaria».
        - Drawdown diario: caída desde el máximo del patrimonio total observado ese día (también con el ticker).
        - Drawdown: caída desde el máximo histórico del patrimonio total."""
        if self.db.get_state(f"day:{mode}") != candle_day:
            start = sum(self.sleeve(mode, s)["last_equity"] for s in self.risk.symbols)
            self.db.set_state(f"day:{mode}", candle_day)
            self.db.set_state(f"day_start:{mode}", repr(float(start)))
            self.db.set_state(f"day_pnl:{mode}", "0.0")
            self.db.set_state(f"day_peak:{mode}", "")
        start = float(self.db.get_state(f"day_start:{mode}") or total_now)
        day_pnl = float(self.db.get_state(f"day_pnl:{mode}") or 0.0) + float(candle_pnl)
        day_peak = max(float(self.db.get_state(f"day_peak:{mode}") or total_now), total_now)
        peak = max(float(self.db.get_state(f"peak_equity:{mode}") or self.risk.initial_capital), total_now)
        self.db.set_state(f"day_pnl:{mode}", repr(day_pnl))
        self.db.set_state(f"day_peak:{mode}", repr(float(day_peak)))
        self.db.set_state(f"peak_equity:{mode}", repr(float(peak)))
        return {"portfolio_day_loss": max(0.0, -day_pnl / start) if start > 0 else 0.0,
                "daily_drawdown": max(0.0, (day_peak - total_now) / day_peak) if day_peak > 0 else 0.0,
                "drawdown": max(0.0, (peak - total_now) / peak) if peak > 0 else 0.0}

    def _open_positions(self, mode: str, exclude: str) -> int:
        n = 0
        for s in self.risk.symbols:
            if s == exclude:
                continue
            busy = self.sleeve(mode, s)["qty"] > 0 or any(
                o["kind"] == "entry" for o in self.db.open_paper_orders(mode, s))
            n += 1 if busy else 0
        return n

    def kill(self, mode="live", reason="kill switch manual") -> dict:
        """Bloquea todas las entradas y cancela las entradas pendientes; los brackets protectores siguen activos."""
        self._set_flag(f"kill:{mode}", True, reason)
        now_ms = int(self._clock() * 1000)
        canceled = 0
        for symbol in self.risk.symbols:
            orders = self.db.open_paper_orders(mode, symbol)
            out = X.cancel_pending_entries(orders, "kill switch", now_ms)
            if out.changed:
                s = self.sleeve(mode, symbol)
                self.db.record_order_changes(mode, symbol, list(out.changed.values()), [], s, None, now_ms)
                canceled += len(out.changed)
        self.db.log_event("error", "risk", "kill_switch", f"Kill switch activado ({reason}); "
                          f"{canceled} entrada(s) pendiente(s) cancelada(s); SL/TP siguen activos")
        return {"kill": True, "entradas_canceladas": canceled}

    def rearm(self, mode="live") -> dict:
        """Rearme manual explícito: quita el kill switch, los bloqueos global y por símbolo, y reinicia la racha."""
        self._set_flag(f"kill:{mode}", False)
        self._set_flag(f"halted:{mode}", False)
        for s in self.risk.symbols:
            self._set_flag(f"halted:{mode}:{s}", False)
        self.db.set_state(f"loss_streak:{mode}", "0")
        self.db.log_event("info", "risk", "rearm", f"Rearme manual ({mode}): bloqueos y racha reiniciados")
        return {"rearmado": True}

    def risk_status(self, mode="live") -> dict:
        """Cada límite con su valor actual y su tope (GET /api/risk/status)."""
        total = sum(self.sleeve(mode, s)["cash"] + self.sleeve(mode, s)["qty"] * (self._mark(mode, s)
                    or self.sleeve(mode, s)["last_price"]) for s in self.risk.symbols)
        start = float(self.db.get_state(f"day_start:{mode}") or total)
        day_pnl = float(self.db.get_state(f"day_pnl:{mode}") or 0.0)
        day_peak = max(float(self.db.get_state(f"day_peak:{mode}") or total), total)
        peak = max(float(self.db.get_state(f"peak_equity:{mode}") or self.risk.initial_capital), total)
        r = self.risk
        lim = lambda v, cap: {"valor": v, "tope": cap, "alcanzado": v >= cap}
        return {
            "mode": mode,
            "kill_switch": self._flag_info(f"kill:{mode}"),
            "bloqueo_global": self._flag_info(f"halted:{mode}"),
            "bloqueo_por_simbolo": {s: self._flag_info(f"halted:{mode}:{s}") for s in r.symbols},
            "limites": {
                "perdida_diaria_portafolio": lim(max(0.0, -day_pnl / start) if start else 0.0,
                                                  r.max_daily_loss_portfolio),
                "drawdown_diario": lim(max(0.0, (day_peak - total) / day_peak) if day_peak else 0.0, r.max_daily_drawdown),
                "drawdown_maximo": lim(max(0.0, (peak - total) / peak) if peak else 0.0, r.max_drawdown),
                "racha_perdidas": lim(self.loss_streak(mode), r.max_consecutive_losses),
                "posiciones_abiertas": lim(self._open_positions(mode, exclude=""), r.max_open_positions),
                "perdida_diaria_simbolo": {"tope": r.max_daily_loss},
            },
            "patrimonio_total": total,
        }

    def start(self):
        # Iniciar NO desbloquea: un límite de riesgo o el kill switch solo se quitan con un rearme explícito (WP-6).
        self.set_status("running", "")
        self.db.log_event("info", "agent", "start", "Agente iniciado por el usuario")
        with self._loop_lock:
            if self._thread is not None and self._thread.is_alive() and not self._stop_evt.is_set():
                self._wake.set()                   # el hilo sigue vivo: que revise ahora, sin esperar el intervalo
            else:
                self._stop_evt = threading.Event()
                self._thread = threading.Thread(target=self._loop, args=(self._stop_evt,), name="agent-loop",
                                                daemon=True)
                self._thread.start()

    def pause(self, reason="pausa manual"):
        self.set_status("paused", reason)
        self.db.log_event("warn", "agent", "pause", reason)

    def stop(self):
        self.set_status("stopped", "detenido por el usuario (la posición NO se liquida)")
        self._stop_evt.set()
        self._wake.set()
        self.db.log_event("info", "agent", "stop", "Agente detenido: órdenes nuevas bloqueadas; posiciones intactas")

    def shutdown(self):
        """Apagado del proceso: detiene el hilo SIN cambiar el estado persistido (al reiniciar queda en pausa)."""
        self._stop_evt.set()
        self._wake.set()

    def _loop(self, stop_evt: threading.Event):
        while True:
            with self._loop_lock:                  # misma cerradura que start(): no hay carrera entre salir y reanudar
                if stop_evt.is_set() or self.status != "running":
                    if self._thread is threading.current_thread():
                        self._thread = None
                    return
            try:
                self.run_live_cycle()
            except Exception as exc:  # supervisor de último recurso: se registra y se pausa, nunca se silencia
                self.db.log_event("error", "agent", "unexpected", f"{type(exc).__name__}: {exc}")
                self.pause(f"error inesperado ({type(exc).__name__}); revisa los eventos")
            self._wake.wait(self.poll_seconds)
            self._wake.clear()

    # ----------------------------------------------------------------- sleeves
    def sleeve(self, mode: str, symbol: str) -> dict:
        s = self.db.get_sleeve(mode, symbol)
        if s is None:
            cap = self.risk.sleeve_capital
            s = dict(cash=cap, qty=0.0, entry_cost=0.0, last_equity=cap, last_price=0.0)
        for k in X.POSITION_FIELDS:
            s.setdefault(k, None)
        return s

    def _portfolio(self, mode: str, symbol: str, eq_now: float, exposure_now: float):
        total, expo = eq_now, exposure_now
        for sym in self.risk.symbols:
            if sym == symbol:
                continue
            s = self.sleeve(mode, sym)
            total += s["cash"] + s["qty"] * s["last_price"]
            expo += s["qty"] * s["last_price"]
        return total, expo

    def _broker(self, symbol: str, s: dict) -> PaperBroker:
        r = self.risk.symbol_rules[symbol]
        return PaperBroker(s["cash"], s["qty"], s["entry_cost"], qty_step=r.qty_step, min_notional=r.min_notional,
                           costs=self.risk.costs())

    # ------------------------------------------------------------ una vela
    def process_candle(self, mode: str, symbol: str, candles: list, exec_price: float, now_ms: int, strategy="llm"):
        """Una vela cerrada: (1) gestiona las órdenes abiertas con esa vela (SL, TP, entradas pendientes);
        (2) decide; (3) planifica la entrada con SL/TP/tamaño/invalidación ANTES de crear la orden; (4) salidas por
        señal contraria o tiempo. Todo se guarda en una sola transacción."""
        last = candles[-1]
        date = candle_date(last)
        if self.db.is_processed(mode, symbol, last.open_time, self.strategy.decision_interval):
            self.db.log_event("info", "agent", "duplicate", f"Vela {date} de {symbol} ya procesada ({mode}); se ignora", symbol)
            return {"symbol": symbol, "skipped": "duplicado"}

        s = self.sleeve(mode, symbol)
        pos = {k: s.get(k) for k in X.POSITION_FIELDS}
        broker = self._broker(symbol, s)
        orders = self.db.open_paper_orders(mode, symbol)
        changed: dict = {}
        fills: list = []

        def merge(outcome):
            changed.update(outcome.changed)
            fills.extend(outcome.fills)
            return outcome.exit_reason

        if broker.qty > 0 and pos.get("sl_price") is None:
            self._adopt_legacy_position(mode, symbol, candles, pos, broker, orders, changed, now_ms)
        exit_reason = merge(X.on_bar(pos, orders, last, broker, self.strategy, now_ms))   # prioridades 2 y 3
        has_pos = broker.qty > 0
        pending_entry = any(o["kind"] == "entry" and o["status"] in ("pending", "partial") for o in orders)

        closes = [c.close for c in candles]
        model = self.models[symbol]
        # Contrato v1: predict(cierres) → rendimiento, umbral `delta` del par. Clasificador (WP-9/10):
        # predict_candles(velas OHLCV) → probabilidad, umbral propio `threshold` (p_min).
        forecast = model.predict_candles(candles) if hasattr(model, "predict_candles") else model.predict(closes)
        delta = getattr(model, "threshold", None)
        is_prob = delta is not None
        if delta is None:
            delta = self.risk.symbol_rules[symbol].delta
        # Abstención (WP-15): sin entradas nuevas si la salida del modelo no es finita o el modelo está degradado.
        abstain = None
        if forecast is None or not math.isfinite(forecast):
            abstain, forecast = "la salida del modelo no es un número finito", None
        elif self.model_status() == "degradado":
            abstain = "modelo degradado (deriva, WP-11B): se reentrena antes de abrir entradas"
        above = abstain is None and (forecast >= delta if is_prob else forecast > delta)   # v2: prob ≥ p_min
        signal = "comprar" if above else ("abstencion" if abstain else "salir_o_efectivo")
        ind = indicators(closes)
        busy = has_pos or pending_entry
        entry_ok, met, unmet, reg = entry_conditions(candles, signal == "comprar", self.strategy.filters())
        cond = {"cumplidas": met, "incumplidas": unmet, "regimen": reg}
        wants_entry = signal == "comprar" and entry_ok
        rule_action = ("comprar" if not busy else "mantener") if wants_entry else \
            ("vender" if has_pos and signal == "salir_o_efectivo" and self.strategy.contrary_signal_exit else "mantener")

        llm_action = llm_reason = None
        latency = None
        prompt_refs = None
        llm_failure = None
        # (1) Acción candidata: la decide el sistema determinista (modelo + reglas), nunca el LLM (WP-14).
        proposed, forced_reason = rule_action, None
        if proposed == "comprar" and pending_entry:
            proposed = "mantener"                      # ya hay una entrada pendiente de esta operación
        strategy_block = None
        decision_source = "reglas"
        if signal == "comprar" and not entry_ok and not busy:   # (2) la estrategia es una regla determinista
            strategy_block = "condiciones de entrada incumplidas: " + ", ".join(unmet)
        if abstain and not busy:
            strategy_block, decision_source = f"abstención: {abstain}", "abstencion"

        # Pérdida de ESTA vela: contra el cierre anterior, con la posición que había al inicio de la vela.
        prev_close = candles[-2].close if len(candles) >= 2 else last.close
        eq_prev = s["cash"] + s["qty"] * prev_close
        eq_start_mark = s["cash"] + s["qty"] * last.close
        day_loss = max(0.0, (eq_prev - eq_start_mark) / eq_prev) if eq_prev > 0 else 0.0
        eq_mark = broker.equity(last.close)
        total_eq, expo = self._portfolio(mode, symbol, eq_mark, broker.qty * last.close)
        port = self._portfolio_state(mode, symbol, total_eq, date, eq_mark - eq_prev)
        ctx = RiskContext(symbol=symbol, action=proposed, running=(mode == "replay" or self.status == "running"),
                          halted=self.halted(mode), data_age_hours=(now_ms - last.close_time) / HOUR_MS,
                          has_position=has_pos, cash=broker.cash, total_equity=total_eq, total_exposure=expo,
                          day_loss=day_loss, symbol_halted=self.halted(mode, symbol),
                          kill_switch=self.kill_switch_on(mode), open_positions=self._open_positions(mode, symbol),
                          loss_streak=self.loss_streak(mode), **port)
        verdict = evaluate(self.risk, ctx)
        if verdict.trigger_halt:
            self._set_flag(f"halted:{mode}", True, "; ".join(limit_breaches(self.risk, ctx)[0]))
            self.db.log_event("error", "risk", "limit_reached", verdict.reason, symbol)
        if verdict.trigger_symbol_halt:
            self._set_flag(f"halted:{mode}:{symbol}", True, f"pérdida diaria de {symbol} {day_loss:.2%}")
            self.db.log_event("error", "risk", "limit_reached", verdict.reason, symbol)

        final_action, risk_status, risk_reason = verdict.action, verdict.status, verdict.reason
        if forced_reason:
            risk_status, risk_reason = "rechazado", forced_reason
        elif strategy_block and verdict.action == "mantener" and verdict.status == "ok":
            risk_status, risk_reason = "rechazado", f"estrategia: {strategy_block}"
        plan = None
        plan_vetoed = False
        council_out = None
        if verdict.action == "comprar":                                # (3) el riesgo ya aprobó (veto vinculante)
            size_fn = self._sizer(mode, last.open_time, eq_mark, broker.cash,
                                  self.risk.max_total_exposure * total_eq - expo, verdict.max_notional)
            plan, why = X.plan_entry(candles, exec_price, verdict.max_notional, self.strategy,
                                     self.risk.symbol_rules[symbol], self.risk.costs(), now_ms, size_fn=size_fn)
            if plan is not None and strategy == "llm" and self.council is not None:
                # (4) Consejo de agentes: SOLO confirma o veta esta entrada. Las salidas nunca pasan por el LLM.
                views = self._council_views(mode, symbol, date, candles, forecast, delta, is_prob, ind, met, reg,
                                            plan, total_eq, expo, port)
                t0 = perf_counter()
                try:
                    council_out = self.council.decide(views, forecast if is_prob else None, delta if is_prob else None,
                                                      weights=self.learner.current(mode) if self.learner else None)
                    decision_source = "consejo"
                    prompt_refs = council_out["prompts"]
                    coord = council_out["coordinacion"]
                    llm_action = "confirmar" if council_out["confirma"] else "vetar"
                    llm_reason = coord["motivo"] + " · " + ", ".join(
                        f"{x['agente']}: {x['voto']} ({x['confianza']:.2f})" for x in council_out["votos"])
                    if not council_out["confirma"]:
                        final_action, risk_status, risk_reason = "mantener", "rechazado", f"consejo: {coord['motivo']}"
                        plan_vetoed = True
                except (InvalidLLMResponse, OllamaUnavailable) as exc:
                    kind = ("invalid_json" if isinstance(exc, InvalidLLMResponse) else
                            "llm_deadline" if isinstance(exc, LLMDeadlineExceeded) else "llm_unavailable")
                    self.db.log_event("warn" if kind == "invalid_json" else "error", "llm", kind, str(exc), symbol)
                    cfg = self.council.cfg
                    if cfg.failure_mode == "pause":    # protocolo del curso: pausar decisiones nuevas
                        plan_vetoed = True
                        if kind != "invalid_json":
                            llm_failure = exc
                        label = "respuesta del LLM rechazada" if kind == "invalid_json" else "LLM no disponible"
                        final_action, risk_status, risk_reason = "mantener", "rechazado", f"{label}: {exc}"
                        llm_reason = risk_reason
                    else:                              # respaldo determinista: el bot no se pausa
                        decision_source = "fallback"
                        if cfg.fallback_policy == "rules":
                            llm_reason = f"respaldo «rules» ({kind}): se aplica la acción candidata. {exc}"
                        else:
                            plan_vetoed = True
                            final_action, risk_status, risk_reason = (
                                "mantener", "rechazado", f"respaldo conservador ({kind}): sin entradas nuevas")
                            llm_reason = f"{risk_reason}. {exc}"
                latency = (perf_counter() - t0) * 1000
            if plan is None:
                final_action, risk_status, risk_reason = "mantener", "rechazado", f"estrategia: {why}"
            elif plan_vetoed:
                pass
            else:
                ok, why = self._open_entry(mode, symbol, last, plan, exec_price, pos, broker, orders, changed, fills,
                                           now_ms)
                if not ok:
                    final_action, risk_status, risk_reason = "mantener", "rechazado", f"simulador: {why}"
                    self.db.log_event("warn", "paper", "order_rejected", why, symbol)
        elif verdict.action == "vender" and has_pos:                  # prioridad 4: señal contraria
            exit_reason = merge(X.exit_now(pos, orders, broker, exec_price, "senal_contraria", now_ms)) or exit_reason
        if signal != "comprar" and pending_entry:
            merge(X.cancel_pending_entries(orders, "señal contraria antes de llenarse", now_ms))
        if broker.qty > 0 and X.time_exit_due(pos, now_ms, self.strategy):   # prioridad 5: tiempo máximo
            exit_reason = merge(X.exit_now(pos, orders, broker, exec_price, "tiempo", now_ms)) or exit_reason
            if final_action == "mantener":
                final_action = "vender"

        new_sleeve = dict(cash=broker.cash, qty=broker.qty, entry_cost=broker.entry_cost,
                          last_equity=broker.equity(last.close), last_price=last.close, **pos)
        trace = self._trace(forecast, delta, is_prob, signal, abstain, met, unmet, reg, verdict, plan, council_out,
                            decision_source, llm_reason, final_action, risk_status, risk_reason, exit_reason, rule_action)
        decision = dict(candle_date=date, price=last.close, forecast=forecast, delta=delta, signal=signal, strategy=strategy,
                        llm_action=llm_action, llm_reason=llm_reason, final_action=final_action, risk_status=risk_status,
                        risk_reason=risk_reason, latency_ms=latency, exec_price=exec_price,
                        dist_sma20=ind["dist_sma20"], vol20=ind["vol20"],
                        sl_price=plan.sl_price if plan else None, tp_price=plan.tp_price if plan else None,
                        size_notional=plan.size_notional if plan else None,
                        risk_amount=plan.risk_amount if plan else None, rr_net=plan.rr_net if plan else None,
                        invalidation_rule=plan.invalidation_rule if plan else None,
                        entry_order_type=plan.order_type if plan else None, exit_reason=exit_reason,
                        sizing_method=(plan.sizing or {}).get("method") if plan else None,
                        sizing_detail=json.dumps(plan.sizing, ensure_ascii=False) if plan and plan.sizing else None,
                        entry_conditions=json.dumps(cond, ensure_ascii=False), regime=reg["tendencia"] + "/" + reg["volatilidad"],
                        prompt_versions=json.dumps(prompt_refs, ensure_ascii=False) if prompt_refs else None,
                        decision_source=decision_source,
                        agent_trace=json.dumps(trace, ensure_ascii=False, default=float))
        eq_row = dict(cash=broker.cash, qty=broker.qty, price=last.close, equity=new_sleeve["last_equity"])
        fill_rows = [self._fill_row(*f) for f in fills]
        self._annotate_fills(mode, symbol, fill_rows)

        opened = any(f[2] == "entrada" for f in fills) or any(o["kind"] == "entry" for o in changed.values()
                                                               if o.get("created_at") == now_ms)

        def persist_orders(conn, decision_id):
            for o in changed.values():
                self.db.upsert_paper_order(conn, o, decision_id)
            if council_out is not None and plan is not None and self.learner is not None:
                self.learner.record(conn, mode, symbol, decision_id, last.open_time, now_ms, council_out["votos"],
                                    council_out["confirma"] and opened, plan)

        from .db import canonical
        import hashlib
        used = [[c.open_time, c.open, c.high, c.low, c.close, c.volume] for c in candles]
        audit = {"velas": {"n": len(used), "desde": used[0][0], "hasta": used[-1][0],
                           "sha256": hashlib.sha256(canonical(used).encode()).hexdigest(), "ultima": used[-1]},
                 "variables": getattr(model, "last_features", None) if is_prob else None,
                 "modelo": model.info() if hasattr(model, "info") else None,
                 "ordenes_trabajo": list(changed.values())}
        if not self.db.record_step(mode, symbol, last.open_time, decision, None, eq_row, new_sleeve,
                                   orders=fill_rows, extra=persist_orders, audit=audit,
                                   interval=self.strategy.decision_interval):
            return {"symbol": symbol, "skipped": "duplicado"}
        self._update_streak(mode, [r["pnl"] for r in fill_rows if r["side"] == "sell" and r["status"] == "executed"
                                   and r.get("pnl") is not None], symbol)
        self._emit("decision", {"mode": mode, "symbol": symbol, "candle_date": date, "final_action": final_action,
                                "forecast": forecast, "delta": delta, "decision_source": decision_source,
                                "risk_status": risk_status, "exit_reason": exit_reason})
        for r in fill_rows:
            self._emit("order", {"mode": mode, "symbol": symbol, "side": r["side"], "status": r["status"],
                                 "price": r.get("price"), "qty": r.get("qty"), "reason": r.get("reason"),
                                 "pnl": r.get("pnl")})
        if self.learner is not None:                    # resolver resultados pendientes de este par (WP-17)
            closed = [r["pnl"] for r in fill_rows if r["side"] == "sell" and r["status"] == "executed"
                      and r.get("pnl") is not None and (r.get("qty_after") or 0) <= 0]
            self.learner.resolve(mode, symbol, candles, closed)
        if llm_failure is not None:                     # la vela (y sus salidas) ya quedó guardada
            raise llm_failure
        return {"symbol": symbol, **decision}

    @staticmethod
    def _trace(forecast, delta, is_prob, signal, abstain, met, unmet, reg, verdict, plan, council_out, source,
               llm_reason, final_action, risk_status, risk_reason, exit_reason, candidate) -> dict:
        """«¿Cómo se decidió?» (WP-16): recorrido del pipeline, evidencia por agente y coordinación."""
        pipeline = [
            {"paso": "modelo", "salida": forecast, "tipo": "probabilidad" if is_prob else "rendimiento",
             "umbral": delta, "senal": signal, "abstencion": abstain},
            {"paso": "estrategia", "cumplidas": met, "incumplidas": unmet,
             "regimen": f"{reg['tendencia']}/{reg['volatilidad']}", "accion_candidata": candidate},
            {"paso": "riesgo", "accion": verdict.action, "estado": verdict.status, "motivo": verdict.reason,
             "veto_vinculante": verdict.status == "bloqueado"},
        ]
        if plan is not None:
            pipeline.append({"paso": "plan", "entrada": plan.entry_price, "sl": plan.sl_price, "tp": plan.tp_price,
                             "rr_neto": plan.rr_net, "monto": plan.size_notional, "riesgo_usdt": plan.risk_amount,
                             "tamano": (plan.sizing or {}).get("method")})
        consulted = council_out is not None
        pipeline.append({"paso": "consejo", "consultado": consulted or source == "fallback",
                         "origen": source, "resultado": ("confirmar" if council_out["confirma"] else "vetar")
                         if consulted else None, "nota": llm_reason})
        pipeline.append({"paso": "ejecucion", "accion_final": final_action, "estado": risk_status,
                         "motivo": risk_reason, "salida": exit_reason})
        out = {"version": 1, "origen": source, "pipeline": pipeline, "agentes": [], "coordinacion": None}
        if consulted:
            c = council_out["coordinacion"]
            out["agentes"] = council_out["votos"]
            out["coordinacion"] = {k: c[k] for k in ("score", "contribuciones", "pesos", "p_modelo", "p_final", "beta",
                                                     "theta", "p_min", "confirma", "confirman", "vetan", "abstienen",
                                                     "conflictos", "motivo", "formula")}
            out["coordinacion"]["acuerdo"] = (
                "unánime" if not c["vetan"] and not c["abstienen"] else
                "con conflicto" if c["conflictos"] else "con abstenciones")
            out["latencia_consejo_ms"] = council_out["latencia_ms"]
        return out

    def chart_candles(self, symbol: str, interval: str = "1d", limit: int = 200) -> list:
        """Velas cerradas para el gráfico (no intervienen en la decisión)."""
        if interval == self.strategy.decision_interval:
            return self.mexc.closed_candles(symbol, limit=limit)
        try:
            return self.mexc.closed_candles(symbol, limit=limit, interval=interval)
        except TypeError as exc:                        # fuentes sin intradía (demo, CSV del backtest)
            from .errors import InvalidCandleData
            raise InvalidCandleData(f"Esta fuente de datos solo tiene velas diarias; {interval} no disponible.") from exc

    def _book(self, mode: str, symbol: str, side: str, notional: float | None = None, qty: float | None = None):
        """Deslizamiento medido con el libro público (WP-22). Solo en vivo; si el libro no responde, None."""
        if mode != "live" or not hasattr(self.mexc, "depth"):
            return None
        from .slippage import book_fill
        try:
            return book_fill(self.mexc.depth(symbol), side, self.risk.spread_bps + self.risk.slippage_bps,
                             notional=notional, qty=qty)
        except Exception as exc:                       # medir nunca debe impedir la operación
            self.db.log_event("warn", "execution", "book_unavailable", f"{symbol}: {type(exc).__name__}", symbol)
            return None

    def _annotate_fills(self, mode: str, symbol: str, rows: list[dict]):
        """Agrega a las ejecuciones a mercado en vivo el precio medio, el VWAP y el deslizamiento real y supuesto."""
        if mode != "live":
            return
        for r in rows:
            if r.get("status") != "executed" or r.get("order_type") != "market":
                continue
            b = self._last_book.pop((symbol, r["side"]), None) or self._book(mode, symbol, r["side"], qty=r.get("qty"))
            if b is not None:
                r.update(ref_mid=b.ref_mid, vwap_fill=b.vwap_fill, slip_real_bps=b.slip_real_bps,
                         slip_assumed_bps=b.slip_assumed_bps)

    def model_status(self) -> str:
        """`ok` | `degradado`. Lo escribe el monitor de deriva (WP-11B, scripts/retrain_check.py)."""
        return self.db.get_state("model_status", "ok") or "ok"

    def _council_views(self, mode, symbol, date, candles, forecast, delta, is_prob, ind, met, reg, plan, total_eq,
                       expo, port) -> dict:
        """Datos de cada rol, y solo de su rol. El LLM no recibe herramientas ni puede fijar tamaños, SL o TP."""
        from .indicators import bollinger, macd, rsi_wilder
        closes = np.array([c.close for c in candles], dtype=float)

        def r4(x):
            return None if x is None or not np.isfinite(x) else round(float(x), 4)

        bb = bollinger(closes, 20, 2.0)
        width = bb["upper"][-1] - bb["lower"][-1]
        base = {"simbolo": symbol, "fecha_vela": date, "accion_candidata": "comprar"}
        prob = ({"probabilidad_tp_antes_que_sl": round(forecast, 4), "umbral_p_min": delta} if is_prob
                else {"pronostico_rendimiento": round(forecast, 6), "umbral_delta": delta})
        tecnico = {**base, **prob, "condiciones_cumplidas": met,
                   "indicadores": {"dist_sma20": r4(ind["dist_sma20"]), "vol20": r4(ind["vol20"]),
                                   "rsi14": r4(rsi_wilder(closes, 14)[-1]),
                                   "macd_hist_rel": r4(macd(closes)["hist"][-1] / closes[-1]),
                                   "bb_pctb": r4((closes[-1] - bb["lower"][-1]) / width) if width else None},
                   "rendimientos_recientes": [round(float(x), 5) for x in returns(closes)[-5:]]}
        riesgo = {**base, "plan": {"entrada": plan.entry_price, "sl": plan.sl_price, "tp": plan.tp_price,
                                   "rr_neto": round(plan.rr_net, 3), "riesgo_usdt": round(plan.risk_amount, 2),
                                   "monto_pct_patrimonio": round(plan.size_notional / total_eq, 4) if total_eq else None},
                  "drawdown": r4(port.get("drawdown")), "drawdown_diario": r4(port.get("daily_drawdown")),
                  "perdida_diaria_portafolio": r4(port.get("portfolio_day_loss")),
                  "exposicion_pct": round(expo / total_eq, 4) if total_eq else None,
                  "racha_perdidas": self.loss_streak(mode), "posiciones_abiertas": self._open_positions(mode, symbol)}
        regimen = {**base, "tendencia": reg["tendencia"], "volatilidad": reg["volatilidad"],
                   "sma_rapida": r4(reg["sma_rapida"]), "sma_lenta": r4(reg["sma_lenta"]),
                   "atr_rel": r4(reg["atr_rel"]), "percentil_vol": r4(reg["percentil_vol"]),
                   "rend_20d": r4(closes[-1] / closes[-21] - 1) if len(closes) > 21 else None,
                   "rend_50d": r4(closes[-1] / closes[-51] - 1) if len(closes) > 51 else None}
        return {"tecnico": tecnico, "riesgo": riesgo, "regimen": regimen,
                "sentimiento": {**base, "as_of_ms": candles[-1].close_time}}   # índice publicado hasta este cierre

    def _sizer(self, mode, before_open_time, equity, cash, exposure_room, approved_cap):
        """Función de tamaño para esta vela. Solo usa operaciones cerradas ANTES de la vela que se decide."""
        from .sizing import size_position
        past = [o["pnl"] for o in self.db.orders(mode, None, 1_000_000)
                if o["side"] == "sell" and o["status"] == "executed" and o.get("pnl") is not None
                and (o.get("candle_time") or 0) < before_open_time]
        cfg = self.risk.sizing_config()
        return lambda entry, sl, c: size_position(cfg, equity, cash, entry, sl, c, past, exposure_room, approved_cap)

    @staticmethod
    def _fill_row(fill, order_id, reason, cash_after, qty_after) -> dict:
        row = fill.as_order(cash_after=cash_after, qty_after=qty_after, paper_order_id=order_id)
        row["reason"] = reason
        return row

    def _open_entry(self, mode, symbol, bar, plan, exec_price, pos, broker, orders, changed, fills, now_ms):
        """Crea la orden de entrada a partir de un plan YA completo (SL, TP, tamaño, riesgo, invalidación)."""
        eid = f"{mode}:{symbol}:{bar.open_time}:entry"
        planned_qty = broker._floor_qty(plan.size_notional / plan.entry_price)
        entry = X.new_order(mode, symbol, eid, "entry", plan.order_type, "buy", planned_qty, now_ms,
                            limit_price=plan.entry_price if plan.order_type == "limit" else None,
                            expires_at=plan.expires_at, oco_id=f"{mode}:{symbol}:{bar.open_time}:oco",
                            invalidation_price=plan.invalidation_price, invalidation_rule=plan.invalidation_rule,
                            sl_price=plan.sl_price, tp_price=plan.tp_price, atr=plan.atr)
        if plan.order_type == "limit":                 # queda pendiente: se evalúa con las velas siguientes
            changed[eid] = entry
            return True, ""
        cap = self.strategy.fill_participation * bar.volume
        book = self._book(mode, symbol, "buy", notional=plan.size_notional)
        if book is not None and self.risk.slippage_model == "book" and book.complete:
            # Modo book (solo en vivo): el costo de mercado sale del libro real (VWAP vs medio) en lugar del fijo.
            from dataclasses import replace as _replace
            broker.costs = _replace(broker.costs, spread_bps=0.0, slippage_bps=max(0.0, book.slip_real_bps))
        fill = broker.buy(exec_price, plan.size_notional, "market", max_qty=cap)
        if book is not None:
            self._last_book[(symbol, "buy")] = book
        if fill.status != "executed":
            entry.update(status="rejected", reason=fill.reason)
            changed[eid] = entry
            fills.append((fill, eid, fill.reason, broker.cash, broker.qty))     # el intento rechazado también se registra
            return False, fill.reason
        partial = fill.qty < planned_qty - broker.qty_step
        entry.update(status="filled", filled_qty=fill.qty, avg_fill_price=fill.price,
                     reason="parcial por participación; resto cancelado (orden de mercado)" if partial else "llenada")
        changed[eid] = entry
        X._open_position(pos, entry, now_ms)
        pos["entry_price"] = fill.price
        fills.append((fill, eid, "entrada", broker.cash, broker.qty))
        for b in X.make_bracket(mode, symbol, eid, entry["oco_id"], broker.qty, plan.sl_price, plan.tp_price, now_ms):
            orders.append(b)
            changed[b["order_id"]] = b
        return True, ""

    def _adopt_legacy_position(self, mode, symbol, candles, pos, broker, orders, changed, now_ms):
        """Posición abierta antes del WP-4 (sin SL/TP): se le crea un bracket con el ATR actual alrededor del precio
        medio de entrada, para que ninguna posición quede sin protección. Queda registrado como evento."""
        entry = broker.avg_entry_price or candles[-1].close
        plan, why = X.plan_entry(candles, entry, broker.qty * entry, self.strategy, self.risk.symbol_rules[symbol],
                                 self.risk.costs(), now_ms)
        atr = X.atr_wilder([c.high for c in candles], [c.low for c in candles], [c.close for c in candles],
                           self.strategy.atr_period)[-1]
        tick = self.risk.symbol_rules[symbol].price_tick
        sl = plan.sl_price if plan else X.round_down(entry - self.strategy.sl_atr_mult * atr, tick)
        tp = plan.tp_price if plan else X.round_down(entry + self.strategy.tp_atr_mult * atr, tick)
        pid = f"{mode}:{symbol}:legacy:{candles[-1].open_time}"
        pos.update(sl_price=sl, tp_price=tp, entry_time=pos.get("entry_time") or now_ms, entry_atr=float(atr),
                   oco_id=f"{pid}:oco", invalidation_price=sl, entry_price=entry)
        for b in X.make_bracket(mode, symbol, pid, pos["oco_id"], broker.qty, sl, tp, now_ms):
            orders.append(b)
            changed[b["order_id"]] = b
        self.db.log_event("warn", "paper", "legacy_position_protected",
                          f"{symbol}: posición sin SL/TP (anterior al WP-4) protegida con SL {sl} y TP {tp}", symbol)

    def manage_on_price(self, mode: str, symbol: str, price: float, now_ms: int) -> str | None:
        """Revisión intermedia (cada 5 min en vivo): salidas por SL/TP con el precio del ticker."""
        orders = self.db.open_paper_orders(mode, symbol)
        if not orders:
            return None
        s = self.sleeve(mode, symbol)
        pos = {k: s.get(k) for k in X.POSITION_FIELDS}
        broker = self._broker(symbol, s)
        out = X.on_price(pos, orders, price, broker, now_ms)
        if not out.changed:
            return None
        ns = dict(cash=broker.cash, qty=broker.qty, entry_cost=broker.entry_cost, last_equity=s["last_equity"],
                  last_price=s["last_price"], **pos)
        eq = dict(cash=broker.cash, qty=broker.qty, price=price, equity=broker.equity(price))
        rows = [self._fill_row(*f) for f in out.fills]
        self.db.record_order_changes(mode, symbol, list(out.changed.values()), rows, ns, eq, now_ms)
        self._update_streak(mode, [r["pnl"] for r in rows if r["side"] == "sell" and r.get("pnl") is not None], symbol)
        msg = (f"{symbol}: salida por {out.exit_reason} a {out.fills[0][0].price:.6g}" if out.fills
               else f"{symbol}: órdenes actualizadas")
        self.db.log_event("info", "paper", out.exit_reason or "order_update", msg, symbol)
        return out.exit_reason

    # -------------------------------------------------------------- ciclo vivo
    def run_live_cycle(self) -> dict:
        with self._cycle_lock:
            if self.status != "running":
                return {"skipped": f"agente en estado {self.status}"}
            out = {}
            strategy = "llm" if self.use_llm else "model"
            for symbol in self.risk.symbols:
                try:
                    candles = self.mexc.closed_candles(symbol, limit=MIN_HISTORY)
                    last = candles[-1]
                    if self.db.is_processed("live", symbol, last.open_time, self.strategy.decision_interval):
                        # Sin vela nueva no se decide nada, pero se actualiza el precio de mercado para mostrar
                        # el patrimonio al momento (solo visual: no cambia el riesgo ni las decisiones).
                        px = self.mexc.price(symbol)
                        self._set_mark("live", symbol, px)
                        why = self.manage_on_price("live", symbol, px, int(self._clock() * 1000))
                        out[symbol] = {"skipped": "sin vela nueva", **({"salida": why} if why else {})}
                        continue
                    now_ms = int(self._clock() * 1000)
                    age_h = (now_ms - last.close_time) / HOUR_MS
                    if age_h > self.risk.max_data_age_hours:
                        raise StaleDataError(f"{symbol}: última vela cerrada con {age_h:.1f} h (máx. {self.risk.max_data_age_hours:g} h). "
                                             "No se opera con datos atrasados; revisa la fuente.")
                    exec_price = self.mexc.price(symbol)
                    out[symbol] = self.process_candle("live", symbol, candles, exec_price, now_ms, strategy)
                    self._set_mark("live", symbol, exec_price)
                except StaleDataError as exc:
                    self.db.log_event("warn", "data", "stale_data", str(exc), symbol)
                    out[symbol] = {"error": str(exc)}
                except InvalidCandleData as exc:
                    self.db.log_event("error", "data", "invalid_candles", str(exc), symbol)
                    out[symbol] = {"error": str(exc)}
                except (MexcUnavailable, OllamaUnavailable, ModelContractError) as exc:
                    self.db.log_event("error", type(exc).__name__, "dependency_failure", str(exc), symbol)
                    self.pause(str(exc))
                    out[symbol] = {"error": str(exc)}
                    break
            self.db.set_state("last_check:live", now_iso())
            return out

    # -------------------------------------------------- precio de mercado (visual)
    def _set_mark(self, mode: str, symbol: str, price: float):
        self.db.set_state(f"mark:{mode}:{symbol}", repr(float(price)))

    def _mark(self, mode: str, symbol: str) -> float | None:
        v = self.db.get_state(f"mark:{mode}:{symbol}")
        return float(v) if v else None

    # ----------------------------------------------------------------- replay
    def replay(self, steps=20, symbols=None, use_llm=None, reset=True) -> dict:
        """Repetición histórica (modo 'replay'): NO es la conexión en vivo. Usa los mismos controles y simulador."""
        mode = "replay"
        use_llm = self.use_llm if use_llm is None else use_llm
        syms = symbols or self.risk.symbols
        if reset:
            self.db.reset_mode(mode)
            self.rearm(mode)                           # el replay empieza limpio (modo separado del vivo)
            for k in ("day", "day_start", "day_peak", "peak_equity"):
                self.db.set_state(f"{k}:{mode}", "")
        data = {s: self.mexc.closed_candles(s, limit=steps + MIN_HISTORY) for s in syms}
        records, error = [], None
        n = min(len(v) for v in data.values())
        if n < MIN_HISTORY + 1:
            raise InvalidCandleData(f"Replay: historia insuficiente ({n} velas); se necesitan ≥{MIN_HISTORY + 1}.")
        steps = min(steps, n - MIN_HISTORY)
        try:
            for step in range(steps):
                for s in syms:
                    cs = data[s]
                    idx = len(cs) - steps + step
                    exec_price = cs[idx + 1].open if idx + 1 < len(cs) else cs[idx].close   # apertura de t+1
                    now_ms = cs[idx].close_time + 60_000
                    records.append(self.process_candle(mode, s, cs[max(0, idx + 1 - MIN_HISTORY): idx + 1], exec_price, now_ms,
                                                       "llm" if use_llm else "model"))
        except OllamaUnavailable as exc:
            error = str(exc)
            self.db.log_event("error", "OllamaUnavailable", "replay_aborted", error)
        return {"mode": mode, "steps_done": len(records), "error": error, "records": records}

    # --------------------------------------------------------------- liquidar
    def liquidate(self, mode="live", prices: dict | None = None) -> list:
        """Venta explícita de todas las posiciones Paper y cancelación de sus órdenes abiertas.
        Solo por acción del usuario (o cierre de una comparación)."""
        results = []
        now_ms = int(self._clock() * 1000)
        for symbol in self.risk.symbols:
            s = self.sleeve(mode, symbol)
            orders = self.db.open_paper_orders(mode, symbol)
            if s["qty"] <= 0 and not orders:
                continue
            pos = {k: s.get(k) for k in X.POSITION_FIELDS}
            broker = self._broker(symbol, s)
            price = (prices or {}).get(symbol) or self.mexc.price(symbol)
            if s["qty"] > 0:
                out = X.exit_now(pos, orders, broker, price, "liquidación manual", now_ms)
            else:
                out = X.cancel_pending_entries(orders, "liquidación manual", now_ms)
            ns = dict(cash=broker.cash, qty=broker.qty, entry_cost=broker.entry_cost,
                      last_equity=broker.equity(price), last_price=price, **pos)
            eq = dict(cash=broker.cash, qty=broker.qty, price=price, equity=ns["last_equity"])
            rows = [self._fill_row(*f) for f in out.fills]
            self.db.record_order_changes(mode, symbol, list(out.changed.values()), rows, ns, eq, now_ms)
            self._update_streak(mode, [r["pnl"] for r in rows if r["side"] == "sell" and r.get("pnl") is not None],
                                symbol)
            if mode == "live":                         # el replay usa precios históricos, no de mercado
                self._set_mark(mode, symbol, price)
            self.db.log_event("info", "agent", "liquidate", f"{symbol}: posición liquidada a {price:.6g}", symbol)
            results.append({"symbol": symbol, "pnl": rows[0]["pnl"] if rows else None})
        return results

    # ----------------------------------------------------------- desempeño
    def performance(self, mode: str = "live", symbol: str | None = None) -> dict:
        """Métricas (WP-3) desde la base: operaciones cerradas, patrimonio por vela, costos y equilibrio (WP-1)."""
        from . import metrics as M
        syms = [symbol] if symbol else list(self.risk.symbols)
        orders = [o for o in self.db.orders(mode, symbol, 1_000_000) if o["status"] == "executed"]
        rows = self.db.equity_series(mode, symbol, 1_000_000)
        start_cap = self.risk.sleeve_capital * len(syms)
        last = {s: self.risk.sleeve_capital for s in syms}
        equity, in_mkt, total_rows, cur_t = [start_cap], 0, 0, None
        for r in rows:                                   # orden cronológico; total del portafolio por vela
            if r["symbol"] not in last:
                continue
            if cur_t is not None and r["candle_time"] != cur_t:
                equity.append(sum(last.values()))
            cur_t = r["candle_time"]
            last[r["symbol"]] = r["equity"]
            total_rows += 1
            in_mkt += 1 if (r["qty"] or 0) > 0 else 0
        if rows:
            equity.append(sum(last.values()))
        pnls = [o["pnl"] for o in orders if o["side"] == "sell" and o.get("pnl") is not None]
        fees = sum(o.get("fee") or 0 for o in orders)
        spread = sum(o.get("spread_cost") or 0 for o in orders)
        slip = sum(o.get("slippage_cost") or 0 for o in orders)
        out = M.summary(pnls, equity, costs={"comisiones": fees, "spread": spread, "deslizamiento": slip,
                                              "total": fees + spread + slip},
                        exposure=(in_mkt / total_rows) if total_rows else None,
                        round_trip_cost_pct=self.risk.costs().round_trip_pct("market", "market"),
                        net_returns=M.closed_trade_returns(orders))
        out.update(mode=mode, symbol=symbol, cost_profile=self.risk.cost_profile, velas=len(equity) - 1)
        return out

    # --------------------------------------------------------------- resumen
    def snapshot(self, mode="live") -> dict:
        symbols = {}
        total_eq = total_cash = 0.0
        for sym in self.risk.symbols:
            s = self.sleeve(mode, sym)
            mark = self._mark(mode, sym)               # precio actual (si el bot ya lo consultó)
            px = mark or s["last_price"]
            eq = s["cash"] + s["qty"] * px if px else s["cash"]
            total_eq += eq
            total_cash += s["cash"]
            last = (self.db.decisions(mode, sym, 1) or [None])[0]
            symbols[sym] = {"cash": s["cash"], "qty": s["qty"], "equity": eq, "last_price": s["last_price"],
                            "mark_price": mark, "in_position": s["qty"] > 0, "last_decision": last}
        return {"mode": mode, "status": self.status, "pause_reason": self.pause_reason, "halted": self.halted(mode),
                "last_check": self.db.get_state(f"last_check:{mode}"), "poll_seconds": self.poll_seconds,
                "use_llm": self.use_llm, "total_equity": total_eq, "total_cash": total_cash,
                "initial_capital": self.risk.initial_capital, "symbols": symbols,
                "models": [m.info() for m in self.models.values()]}
