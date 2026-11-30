"""Aprendizaje de pesos del consejo, auditado (WP-17). Regla documentada en docs/AGENTES.md.

Tras resolverse cada entrada candidata consultada al consejo:
    r_i = +c_i si el voto acertó (confirmó y la operación ganó, o vetó y habría perdido), −c_i si falló, 0 si se abstuvo
    w_i ← w_i · exp(η · r_i);  normalizar;  piso w_min = 0.10 y techo w_max = 0.60  (η = 0.1)
- No se actualiza nada hasta tener n ≥ 20 resultados resueltos.
- Las entradas VETADAS se resuelven «en sombra»: se simulan hacia adelante SL/TP con las velas siguientes y el mismo
  motor de órdenes, así también se aprende de los vetos.
- Los pesos de una decisión son los vigentes ANTES de ella. Los pesos nunca tocan límites de riesgo.
"""
from __future__ import annotations

import math

from .. import execution as X
from ..paper import PaperBroker

ETA, W_MIN, W_MAX, MIN_RESULTS = 0.1, 0.10, 0.60, 20


def project(w: dict, w_min: float = W_MIN, w_max: float = W_MAX) -> dict:
    """Normaliza a suma 1 y acota cada peso a [w_min, w_max] redistribuyendo el exceso entre los libres."""
    keys = list(w)
    n = len(keys)
    if n * w_min > 1 + 1e-12 or n * w_max < 1 - 1e-12:
        raise ValueError(f"Piso/techo incompatibles con {n} agentes")
    tot = sum(max(v, 0.0) for v in w.values()) or 1.0
    x = {k: max(w[k], 0.0) / tot for k in keys}

    def clipped(tau):
        return {k: min(w_max, max(w_min, x[k] + tau)) for k in keys}

    # Proyección euclidiana sobre {Σ w = 1, w_min ≤ w ≤ w_max}: w_i = clip(x_i + τ). Σ crece con τ → bisección.
    lo, hi = w_min - max(x.values()) - 1.0, w_max - min(x.values()) + 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if sum(clipped(mid).values()) < 1.0:
            lo = mid
        else:
            hi = mid
    y = clipped(hi)
    s = sum(y.values())
    return {k: v / s for k, v in y.items()}             # corrige el error de redondeo de la bisección


def rewards(votes: list[dict], won: bool) -> dict:
    """r_i por agente a partir de sus votos y del resultado (real o en sombra) de la entrada."""
    out = {}
    for v in votes:
        c = float(v["confianza"])
        if v["voto"] == "abstener":
            out[v["agente"]] = 0.0
        else:
            right = (v["voto"] == "confirmar") == won
            out[v["agente"]] = c if right else -c
    return out


def update(w: dict, r: dict, eta: float = ETA) -> dict:
    raw = {k: w[k] * math.exp(eta * r.get(k, 0.0)) for k in w}
    return project(raw)


def shadow_outcome(entry: float, sl: float, tp: float, bars: list, max_hold: int, cfg, costs, rule,
                   created_ms: int) -> tuple[bool, float | None, str | None]:
    """Resultado de una entrada vetada si se hubiera tomado: (resuelta, rendimiento neto, motivo).
    Usa execution.on_bar (mismo motor que el bot); sin resolver hasta tocar SL/TP o cumplir el tiempo máximo."""
    broker = PaperBroker(1000.0, qty_step=rule.qty_step, min_notional=rule.min_notional, costs=costs)
    if broker.buy(entry, 1000.0, "market").status != "executed":
        return True, None, "sin_ejecucion"
    pos: dict = {k: None for k in X.POSITION_FIELDS}
    pos.update(sl_price=sl, tp_price=tp, entry_time=created_ms, oco_id="sombra", entry_price=entry)
    orders = X.make_bracket("sombra", "-", "e", "sombra", broker.qty, sl, tp, created_ms)
    for k, bar in enumerate(bars[:max_hold], 1):
        out = X.on_bar(pos, orders, bar, broker, cfg, bar.close_time + 60_000)
        if out.exit_reason:
            return True, broker.cash / 1000.0 - 1, out.exit_reason
    if len(bars) > max_hold:
        X.exit_now(pos, orders, broker, bars[max_hold].open, "tiempo", bars[max_hold].close_time)
        return True, broker.cash / 1000.0 - 1, "tiempo"
    return False, None, None
