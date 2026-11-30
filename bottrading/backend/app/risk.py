"""Controles de riesgo DETERMINISTAS. La propuesta del LLM nunca los sustituye ni los modifica.

Dos niveles de bloqueo (WP-6):
- **Por símbolo:** pérdida de la vela diaria del símbolo ≥ `max_daily_loss`.
- **Global:** kill switch manual, pérdida diaria del portafolio, drawdown diario, drawdown máximo desde el pico
  histórico y racha de pérdidas consecutivas.
Un bloqueo impide AUMENTAR el riesgo (comprar) pero nunca impide reducirlo: vender sigue permitido con dato fresco.
Además, el número máximo de posiciones abiertas limita las compras nuevas sin bloquear nada.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import RiskConfig


@dataclass
class RiskContext:
    symbol: str
    action: str               # comprar | mantener | vender (propuesta ya validada)
    running: bool             # el agente está en 'running'
    halted: bool              # bloqueo GLOBAL previo
    data_age_hours: float
    has_position: bool
    cash: float
    total_equity: float       # patrimonio de todos los símbolos
    total_exposure: float     # valor invertido en todos los símbolos
    day_loss: float           # pérdida de la vela diaria en este símbolo (fracción, >= 0)
    symbol_halted: bool = False
    kill_switch: bool = False
    portfolio_day_loss: float = 0.0
    daily_drawdown: float = 0.0
    drawdown: float = 0.0
    open_positions: int = 0
    loss_streak: int = 0


@dataclass
class RiskVerdict:
    action: str               # acción final: comprar | mantener | vender
    status: str               # ok | bloqueado | ajustado
    reason: str
    max_notional: float = 0.0
    trigger_halt: bool = False            # activa el bloqueo GLOBAL
    trigger_symbol_halt: bool = False     # activa el bloqueo del símbolo
    breaches: list = field(default_factory=list)


def limit_breaches(cfg: RiskConfig, ctx: RiskContext) -> tuple[list[str], list[str]]:
    """(motivos globales, motivos del símbolo) que ESTA evaluación detecta como límites alcanzados."""
    g, s = [], []
    if ctx.portfolio_day_loss >= cfg.max_daily_loss_portfolio:
        g.append(f"pérdida diaria del portafolio {ctx.portfolio_day_loss:.2%} ≥ {cfg.max_daily_loss_portfolio:.2%}")
    if ctx.daily_drawdown >= cfg.max_daily_drawdown:
        g.append(f"drawdown diario {ctx.daily_drawdown:.2%} ≥ {cfg.max_daily_drawdown:.2%}")
    if ctx.drawdown >= cfg.max_drawdown:
        g.append(f"drawdown desde el máximo {ctx.drawdown:.2%} ≥ {cfg.max_drawdown:.2%}")
    if ctx.loss_streak >= cfg.max_consecutive_losses:
        g.append(f"racha de {ctx.loss_streak} pérdidas consecutivas ≥ {cfg.max_consecutive_losses}")
    if ctx.day_loss >= cfg.max_daily_loss:
        s.append(f"pérdida diaria {ctx.day_loss:.2%} ≥ límite {cfg.max_daily_loss:.2%}")
    return g, s


def evaluate(cfg: RiskConfig, ctx: RiskContext) -> RiskVerdict:
    rules = cfg.symbol_rules[ctx.symbol]
    if not ctx.running:
        return RiskVerdict("mantener", "bloqueado", "agente detenido o en pausa: no se envían órdenes")
    g_new, s_new = limit_breaches(cfg, ctx)
    trigger_g = bool(g_new) and not ctx.halted
    trigger_s = bool(s_new) and not ctx.symbol_halted
    reasons = []
    if ctx.kill_switch:
        reasons.append("kill switch activo")
    if ctx.halted:
        reasons.append("bloqueo global activo")
    if ctx.symbol_halted:
        reasons.append(f"bloqueo de {ctx.symbol} activo")
    reasons += g_new + s_new
    if reasons:
        # El bloqueo impide AUMENTAR el riesgo (comprar), pero nunca impide reducirlo: vender sigue permitido.
        # Si también se bloquearan las ventas, la posición quedaría atrapada mientras sigue cayendo.
        reason = "; ".join(reasons) + ": compras bloqueadas hasta rearmar manualmente"
        fresh = ctx.data_age_hours <= cfg.max_data_age_hours
        if ctx.action == "vender" and ctx.has_position and fresh:
            return RiskVerdict("vender", "ok", f"{reason}; la venta se permite porque reduce el riesgo",
                               trigger_halt=trigger_g, trigger_symbol_halt=trigger_s, breaches=g_new + s_new)
        return RiskVerdict("mantener", "bloqueado", f"{reason} (las ventas siguen permitidas)",
                           trigger_halt=trigger_g, trigger_symbol_halt=trigger_s, breaches=g_new + s_new)
    if ctx.data_age_hours > cfg.max_data_age_hours:
        return RiskVerdict("mantener", "bloqueado",
                           f"dato con {ctx.data_age_hours:.1f} h de antigüedad (máx. {cfg.max_data_age_hours:g} h)")
    if ctx.action == "mantener":
        return RiskVerdict("mantener", "ok", "sin orden")
    if ctx.action == "vender":
        if not ctx.has_position:
            return RiskVerdict("mantener", "bloqueado", "no hay posición que vender (sin ventas en corto)")
        return RiskVerdict("vender", "ok", "venta de la posición existente")
    # comprar
    if ctx.has_position:
        return RiskVerdict("mantener", "ajustado", "ya hay posición abierta: no se recompra")
    if ctx.open_positions >= cfg.max_open_positions:
        return RiskVerdict("mantener", "bloqueado",
                           f"máximo de posiciones abiertas alcanzado ({ctx.open_positions}/{cfg.max_open_positions})")
    exposure_room = cfg.max_total_exposure * ctx.total_equity - ctx.total_exposure
    max_notional = min(ctx.cash * cfg.max_position_fraction, exposure_room)
    if max_notional < rules.min_notional:
        why = "efectivo insuficiente" if ctx.cash < rules.min_notional else "límite de exposición total alcanzado"
        return RiskVerdict("mantener", "bloqueado", f"{why} (disponible {max(max_notional, 0):.2f} < mínimo {rules.min_notional:g})")
    status = "ajustado" if max_notional < ctx.cash - 1e-9 else "ok"
    return RiskVerdict("comprar", status, "compra dentro de los límites", max_notional=max_notional)
