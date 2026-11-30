"""Tamaño de posición (WP-5): riesgo fijo y Kelly fraccional sobre la cota inferior del acierto.

Unidad común: el **riesgo** de una operación es lo que se pierde si se toca el SL, como fracción del monto:
    r = dist_SL/entrada + c        (c = costo de ida y vuelta)
y el monto que arriesga una fracción `f` del patrimonio es   monto = f · patrimonio / r.

- Antes de `kelly_min_trades` operaciones cerradas: riesgo fijo, f = `risk_per_trade_pct`.
- Con ≥ `kelly_min_trades`: p_inf = cota inferior de Wilson (95 %) del acierto, b = ganancia neta media / pérdida
  neta media, f* = p_inf − (1 − p_inf)/b, f = min(kelly_fraction · f*, f_max) con kelly_fraction ≤ ½.
  Si f* ≤ 0 la expectativa conservadora es negativa y NO se abre la operación.
- Topes siempre: min(monto, efectivo, margen de exposición, max_order_notional, monto con riesgo máximo en el SL).
- El historial que se usa es solo el PASADO (operaciones cerradas antes de la vela que se decide).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .metrics import rr_net, wilson_interval


@dataclass
class SizingConfig:
    risk_per_trade_pct: float = 0.01
    kelly_min_trades: int = 30
    kelly_fraction: float = 0.5
    kelly_f_max: float = 0.02          # techo de la fracción de patrimonio arriesgada con Kelly
    max_order_notional: float = 12_500.0
    max_risk_at_sl_pct: float = 0.02   # pérdida máxima en el SL, como fracción del patrimonio de la bolsa

    def validate(self):
        from .errors import ConfigError
        if not 0 < self.risk_per_trade_pct <= 0.05:
            raise ConfigError("sizing.risk_per_trade_pct debe estar en (0, 0.05].")
        if not 0 < self.kelly_fraction <= 0.5:
            raise ConfigError("sizing.kelly_fraction debe estar en (0, 0.5] (Kelly fraccional ≤ ½).")
        if self.kelly_min_trades < 1 or self.max_order_notional <= 0:
            raise ConfigError("sizing.kelly_min_trades ≥ 1 y max_order_notional > 0.")
        if not 0 < self.kelly_f_max <= self.max_risk_at_sl_pct <= 0.1:
            raise ConfigError("sizing: se requiere 0 < kelly_f_max ≤ max_risk_at_sl_pct ≤ 0.1.")


@dataclass
class SizeResult:
    notional: float
    method: str                 # riesgo_fijo | kelly | sin_operacion
    risk_fraction: float        # fracción del patrimonio arriesgada antes de los topes
    reason: str
    kelly_f_star: float | None = None
    p_inf: float | None = None
    b: float | None = None
    n_trades: int = 0
    binding_cap: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def kelly_fraction_star(p: float, b: float) -> float:
    """f* de Kelly para ganancia b por unidad arriesgada y pérdida 1: f* = p − (1 − p)/b."""
    if b <= 0:
        return -1.0
    return p - (1 - p) / b


def size_position(cfg: SizingConfig, equity: float, cash: float, entry: float, sl: float, round_trip_pct: float,
                  past_pnls: list[float], exposure_room: float, approved_cap: float) -> SizeResult:
    r = (entry - sl) / entry + round_trip_pct
    if r <= 0 or equity <= 0:
        return SizeResult(0.0, "sin_operacion", 0.0, "riesgo por unidad no válido")
    n = len(past_pnls)
    if n < cfg.kelly_min_trades:
        f, method = cfg.risk_per_trade_pct, "riesgo_fijo"
        why = f"riesgo fijo {f:.2%} ({n} < {cfg.kelly_min_trades} operaciones cerradas para usar Kelly)"
        fstar = p_inf = b = None
    else:
        wins = sum(1 for x in past_pnls if x > 0)
        ci = wilson_interval(wins, n)
        p_inf = ci[0] if ci is not None else 0.0
        b = rr_net(past_pnls)
        if b is None:                                 # sin pérdidas o sin ganancias: no hay estimación de b
            b = 0.0 if wins == 0 else float("inf")
        fstar = kelly_fraction_star(p_inf, b) if b != float("inf") else p_inf
        if fstar <= 0:
            return SizeResult(0.0, "sin_operacion", 0.0,
                              f"expectativa negativa con la cota inferior del acierto (f* = {fstar:.3f})",
                              fstar, p_inf, b, n)
        f = min(cfg.kelly_fraction * fstar, cfg.kelly_f_max)
        method, why = "kelly", f"Kelly fraccional {cfg.kelly_fraction:g}·f* = {cfg.kelly_fraction * fstar:.4f}, techo {cfg.kelly_f_max:g}"
    caps = {"monto_por_riesgo": f * equity / r, "efectivo": cash, "exposicion": max(exposure_room, 0.0),
            "max_order_notional": cfg.max_order_notional, "riesgo_maximo_sl": cfg.max_risk_at_sl_pct * equity / r,
            "aprobado_por_riesgo": approved_cap}
    binding = min(caps, key=lambda k: caps[k])
    return SizeResult(max(caps[binding], 0.0), method, f, why, fstar, p_inf, b, n,
                      None if binding == "monto_por_riesgo" else binding)
