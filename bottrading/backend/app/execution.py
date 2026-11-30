"""Motor de órdenes Paper (WP-4): plan de entrada con SL/TP/invalidación y gestión de órdenes abiertas.

Lógica pura sobre diccionarios en memoria y un `PaperBroker`; la persistencia la hace el agente en la MISMA
transacción que la decisión de la vela (`Database.record_step`).

Reglas (docs/ESTRATEGIA.md):
- Toda entrada tiene, ANTES de crearse, SL, TP, tamaño, riesgo en USDT, RR neto e invalidación.
- Entradas pendientes (límite) se evalúan solo con velas cerradas: así el camino en vivo y el backtest coinciden.
- Bracket/OCO: al llenarse la entrada se crean un stop (SL) y un take profit (límite) enlazados por `oco_id`;
  al llenarse uno, el otro se cancela.
- Misma vela toca SL y TP → gana el SL (conservador). Vela que abre más allá del SL (hueco) → llenado a la apertura.
- Si una entrada límite se llena y en la misma vela el mínimo perfora el SL, se asume la salida por SL en esa vela.
- Prioridad de salidas: 1 riesgo/kill switch → 2 SL → 3 TP → 4 señal contraria → 5 tiempo máximo.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .config import StrategyConfig, SymbolRule
from .costs import CostModel
from .indicators import atr_wilder
from .paper import Fill, PaperBroker

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
OPEN_STATUSES = ("pending", "partial", "active")
EXIT_PRIORITY = ("riesgo", "stop_loss", "take_profit", "senal_contraria", "tiempo")
POSITION_FIELDS = ("sl_price", "tp_price", "entry_time", "entry_atr", "oco_id", "invalidation_price", "entry_price")


def round_down(price: float, tick: float) -> float:
    decimals = max(0, -int(math.floor(math.log10(tick))))
    return round(math.floor(price / tick + 1e-9) * tick, decimals)


def round_up(price: float, tick: float) -> float:
    decimals = max(0, -int(math.floor(math.log10(tick))))
    return round(math.ceil(price / tick - 1e-9) * tick, decimals)


@dataclass
class EntryPlan:
    order_type: str
    entry_price: float            # referencia de mercado o precio límite
    sl_price: float
    tp_price: float
    atr: float
    rr_net: float
    size_notional: float
    risk_amount: float            # pérdida en USDT si se toca el SL (incluye costos de ida y vuelta)
    invalidation_price: float
    invalidation_rule: str
    expires_at: int | None
    sizing: dict | None = None    # método y detalle del tamaño (WP-5)

    def as_dict(self) -> dict:
        return asdict(self)


def plan_entry(candles: list, ref_price: float, notional: float, cfg: StrategyConfig, rule: SymbolRule,
               costs: CostModel, now_ms: int, size_fn=None) -> tuple[EntryPlan | None, str]:
    """Calcula la entrada candidata. Devuelve (plan, "") o (None, motivo del rechazo).

    `size_fn(entrada, sl, c) -> SizeResult` (WP-5) fija el monto a partir de la distancia al SL; sin él se usa
    `notional` tal cual (posiciones heredadas)."""
    highs = [c.high for c in candles]
    lows = [c.low for c in candles]
    closes = [c.close for c in candles]
    atr = atr_wilder(highs, lows, closes, cfg.atr_period)[-1]
    if not math.isfinite(atr) or atr <= 0:
        return None, f"ATR({cfg.atr_period}) no disponible: historia insuficiente"
    tick = rule.price_tick
    if cfg.entry_order_type == "limit":
        entry = round_down(closes[-1] - cfg.entry_limit_offset_atr * atr, tick)
        expires = now_ms + int(cfg.entry_expiry_hours * HOUR_MS)
    else:
        entry, expires = ref_price, None
    if cfg.sl_mode == "swing":
        sl = round_down(min(lows[-cfg.swing_lookback:]) - tick, tick)
    else:
        sl = round_down(entry - cfg.sl_atr_mult * atr, tick)
    tp = round_down(entry + cfg.tp_atr_mult * atr, tick)
    if not (0 < sl < entry < tp):
        return None, f"niveles incoherentes (SL {sl}, entrada {entry}, TP {tp})"
    c = costs.round_trip_pct(cfg.entry_order_type, "market")          # salida conservadora: a mercado
    rr = ((tp - entry) - c * entry) / ((entry - sl) + c * entry)
    if rr < cfg.min_rr_net:
        return None, f"RR neto insuficiente ({rr:.2f} < {cfg.min_rr_net:g})"
    sizing = None
    if size_fn is not None:
        res = size_fn(entry, sl, c)
        if res.notional <= 0:
            return None, f"tamaño: {res.reason}"
        notional, sizing = res.notional, res.as_dict()
    if notional < rule.min_notional:
        return None, f"tamaño por debajo del mínimo ({notional:.2f} < {rule.min_notional:g})"
    risk_amount = notional * ((entry - sl) / entry + c)
    rule_text = (f"Entrada pendiente inválida si un cierre diario cae bajo {sl} (nivel del SL) antes de llenarse; "
                 f"posición abierta: se invalida al tocar el SL.")
    return EntryPlan(cfg.entry_order_type, entry, sl, tp, float(atr), rr, notional, risk_amount, sl, rule_text,
                     expires, sizing), ""


# ------------------------------------------------------------------------------------------------ órdenes
def new_order(mode, symbol, order_id, kind, otype, side, qty, now_ms, **kw) -> dict:
    o = dict(order_id=order_id, mode=mode, symbol=symbol, kind=kind, type=otype, side=side, status="pending",
             qty=qty, filled_qty=0.0, limit_price=None, stop_price=None, avg_fill_price=None, oco_id=None,
             parent_id=None, created_at=now_ms, updated_at=now_ms, expires_at=None, invalidation_price=None,
             invalidation_rule=None, sl_price=None, tp_price=None, atr=None, reason=None)
    o.update(kw)
    return o


def make_bracket(mode, symbol, parent_id, oco_id, qty, sl, tp, now_ms) -> list[dict]:
    return [new_order(mode, symbol, f"{parent_id}:sl", "stop_loss", "stop", "sell", qty, now_ms, status="active",
                      stop_price=sl, oco_id=oco_id, parent_id=parent_id),
            new_order(mode, symbol, f"{parent_id}:tp", "take_profit", "take_profit", "sell", qty, now_ms,
                      status="active", limit_price=tp, oco_id=oco_id, parent_id=parent_id)]


@dataclass
class Outcome:
    fills: list            # [(Fill, order_id, motivo, efectivo_después, cantidad_después)]
    changed: dict          # order_id → orden (nuevas o modificadas)
    exit_reason: str | None = None
    entry_filled: bool = False

    def touch(self, o: dict, now_ms: int):
        o["updated_at"] = now_ms
        self.changed[o["order_id"]] = o


def _set(o: dict, out: Outcome, now_ms: int, **kw):
    o.update(kw)
    out.touch(o, now_ms)


def _clear_position(pos: dict):
    for k in POSITION_FIELDS:
        pos[k] = None


def _open_position(pos: dict, entry: dict, now_ms: int):
    pos.update(sl_price=entry["sl_price"], tp_price=entry["tp_price"], entry_time=now_ms, entry_atr=entry["atr"],
               oco_id=entry["oco_id"], invalidation_price=entry["invalidation_price"])


def _brackets(orders: list[dict]) -> list[dict]:
    return [o for o in orders if o["kind"] in ("stop_loss", "take_profit") and o["status"] in OPEN_STATUSES]


def _exit(pos, orders, broker: PaperBroker, ref: float, order_type: str, reason: str, out: Outcome, now_ms: int,
          filled_kind: str | None = None):
    """Cierra toda la posición y cancela lo que quede abierto (OCO: el par del que se llenó)."""
    fill = broker.sell(ref, order_type)
    if fill.status != "executed":
        return
    fid = None
    for o in _brackets(orders):
        if filled_kind and o["kind"] == filled_kind:
            _set(o, out, now_ms, status="filled", filled_qty=fill.qty, avg_fill_price=fill.price, reason=reason)
            fid = o["order_id"]
        else:
            _set(o, out, now_ms, status="canceled", reason=f"OCO: {reason}" if filled_kind else reason)
    for o in orders:                                  # entradas pendientes de la misma operación
        if o["kind"] == "entry" and o["status"] in ("pending", "partial"):
            _set(o, out, now_ms, status="canceled", reason=f"posición cerrada por {reason}")
    out.fills.append((fill, fid, reason, broker.cash, broker.qty))
    out.exit_reason = reason
    _clear_position(pos)


def _eligible(order: dict, bar) -> bool:
    """Una orden solo puede llenarse con una vela que cierra DESPUÉS de crearse: una vela que ya ocurrió no puede
    ejecutar una orden que todavía no existía (evita llenados ficticios y mirar el pasado con ventaja)."""
    return order["created_at"] < bar.close_time


def on_bar(pos: dict, orders: list[dict], bar, broker: PaperBroker, cfg: StrategyConfig, now_ms: int) -> Outcome:
    """Evalúa entradas pendientes y brackets con una vela CERRADA (O/H/L/C/V)."""
    out = Outcome([], {})
    # 1) Entradas pendientes ---------------------------------------------------------------------------
    for o in [o for o in orders if o["kind"] == "entry" and o["status"] in ("pending", "partial")
              and _eligible(o, bar)]:
        if o["expires_at"] is not None and o["expires_at"] <= bar.close_time:
            _set(o, out, now_ms, status="expired", reason="vencida sin llenarse por completo")
            continue
        remaining = o["qty"] - o["filled_qty"]
        if bar.low <= o["limit_price"] and remaining > 0:
            ref = min(bar.open, o["limit_price"])                      # hueco a la baja: mejor precio
            cap = cfg.fill_participation * bar.volume
            fill = broker.buy(ref, broker.cash, "limit", max_qty=min(remaining, cap), allow_add=True)
            if fill.status == "executed":
                first = o["filled_qty"] == 0
                prev = o["filled_qty"] * (o["avg_fill_price"] or 0)
                o["filled_qty"] += fill.qty
                o["avg_fill_price"] = (prev + fill.qty * fill.price) / o["filled_qty"]
                done = o["qty"] - o["filled_qty"] < broker.qty_step
                _set(o, out, now_ms, status="filled" if done else "partial",
                     reason="llenada" if done else f"parcial (máx. {cfg.fill_participation:.0%} del volumen)")
                out.fills.append((fill, o["order_id"], "entrada", broker.cash, broker.qty))
                out.entry_filled = True
                if first:
                    _open_position(pos, o, now_ms)
                    pos["entry_price"] = fill.price
                    for b in make_bracket(o["mode"], o["symbol"], o["order_id"], o["oco_id"], broker.qty,
                                          o["sl_price"], o["tp_price"], now_ms):
                        orders.append(b)
                        out.touch(b, now_ms)
                else:
                    for b in _brackets(orders):
                        _set(b, out, now_ms, qty=broker.qty)
                if bar.low <= o["sl_price"]:                            # conservador: SL en la misma vela
                    _exit(pos, orders, broker, min(bar.open, o["sl_price"]), "market", "stop_loss", out, now_ms,
                          "stop_loss")
                    return out
        if o["status"] in ("pending", "partial") and bar.close < o["invalidation_price"]:
            _set(o, out, now_ms, status="canceled", reason="invalidada: cierre bajo el nivel de invalidación")
    # 2) Brackets de la posición (solo los que ya existían durante esta vela) -----------------------------
    if broker.qty > 0 and pos.get("sl_price") is not None:
        if any(_eligible(b, bar) for b in _brackets(orders)):
            sl, tp = pos["sl_price"], pos["tp_price"]
            if bar.low <= sl:
                _exit(pos, orders, broker, min(bar.open, sl), "market", "stop_loss", out, now_ms, "stop_loss")
            elif bar.high >= tp:
                _exit(pos, orders, broker, max(bar.open, tp), "limit", "take_profit", out, now_ms, "take_profit")
    return out


def on_price(pos: dict, orders: list[dict], price: float, broker: PaperBroker, now_ms: int) -> Outcome:
    """Revisión intermedia con el precio del ticker (cada 5 min en vivo): solo salidas por SL o TP."""
    out = Outcome([], {})
    if broker.qty <= 0 or pos.get("sl_price") is None or not _brackets(orders):
        return out
    if price <= pos["sl_price"]:
        _exit(pos, orders, broker, price, "market", "stop_loss", out, now_ms, "stop_loss")
    elif price >= pos["tp_price"]:
        _exit(pos, orders, broker, pos["tp_price"], "limit", "take_profit", out, now_ms, "take_profit")
    return out


def exit_now(pos: dict, orders: list[dict], broker: PaperBroker, ref: float, reason: str, now_ms: int) -> Outcome:
    """Salida a mercado por señal contraria, tiempo, riesgo o liquidación manual."""
    out = Outcome([], {})
    _exit(pos, orders, broker, ref, "market", reason, out, now_ms)
    return out


def cancel_pending_entries(orders: list[dict], reason: str, now_ms: int) -> Outcome:
    out = Outcome([], {})
    for o in orders:
        if o["kind"] == "entry" and o["status"] in ("pending", "partial"):
            _set(o, out, now_ms, status="canceled", reason=reason)
    return out


def time_exit_due(pos: dict, now_ms: int, cfg: StrategyConfig) -> bool:
    return pos.get("entry_time") is not None and now_ms - pos["entry_time"] >= cfg.max_hold_days * DAY_MS
