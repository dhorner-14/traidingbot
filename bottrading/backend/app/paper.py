"""Simulador Paper: dinero virtual, solo posición comprada o efectivo, sin apalancamiento ni cortos.

Supuestos documentados (ver docs/COSTOS.md):
- Toda ejecución usa `costs.CostModel`: orden de mercado = comisión taker + medio spread + deslizamiento;
  orden límite = comisión maker al precio límite, sin spread ni deslizamiento.
- Cantidad redondeada hacia abajo al `qty_step` del par; se rechaza si el monto queda bajo `min_notional`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .costs import CostModel


@dataclass
class Fill:
    side: str              # buy | sell
    status: str            # executed | rejected
    reason: str = ""
    qty: float = 0.0
    price: float = 0.0
    notional: float = 0.0
    fee: float = 0.0
    pnl: float | None = None   # solo en ventas: proceeds - costo de entrada (incluye comisiones)
    order_type: str = "market"
    fee_type: str = ""         # maker | taker
    spread_cost: float = 0.0
    slippage_cost: float = 0.0

    def as_order(self, **extra) -> dict:
        """Fila para la tabla `orders` (ejecuciones)."""
        return dict(side=self.side, status=self.status, reason=self.reason, qty=self.qty, price=self.price,
                    notional=self.notional, fee=self.fee, pnl=self.pnl, order_type=self.order_type,
                    fee_type=self.fee_type or None, spread_cost=self.spread_cost, slippage_cost=self.slippage_cost,
                    **extra)


class PaperBroker:
    def __init__(self, cash: float, qty: float = 0.0, entry_cost: float = 0.0, fee_rate: float | None = None,
                 slippage_bps: float = 0.0, qty_step: float = 1e-6, min_notional: float = 5.0,
                 *, costs: CostModel | None = None):
        self.cash, self.qty, self.entry_cost = float(cash), float(qty), float(entry_cost)
        # `fee_rate`/`slippage_bps` se conservan por compatibilidad: equivalen a maker = taker = fee_rate, sin spread.
        if costs is None:
            fr = float(fee_rate or 0.0)
            costs = CostModel(fr, fr, 0.0, float(slippage_bps))
        self.costs = costs
        self.qty_step, self.min_notional = float(qty_step), float(min_notional)

    @property
    def fee_rate(self) -> float:          # compatibilidad
        return self.costs.taker_fee_rate

    def equity(self, price: float) -> float:
        return self.cash + self.qty * price

    def _floor_qty(self, q: float) -> float:
        steps = math.floor(q / self.qty_step + 1e-9)
        decimals = max(0, -int(math.floor(math.log10(self.qty_step))))
        return round(steps * self.qty_step, decimals)

    def buy(self, ref_price: float, max_notional: float, order_type: str = "market") -> Fill:
        if not (math.isfinite(ref_price) and ref_price > 0):
            return Fill("buy", "rejected", "precio de referencia no válido", order_type=order_type)
        if self.qty > 0:
            return Fill("buy", "rejected", "ya hay posición abierta", order_type=order_type)
        if self.cash < self.min_notional:
            return Fill("buy", "rejected", f"saldo insuficiente ({self.cash:.2f} < mínimo {self.min_notional:g})",
                        order_type=order_type)
        budget = min(max_notional, self.cash)
        price = self.costs.exec_price("buy", ref_price, order_type)
        qty = self._floor_qty(budget / (price * (1 + self.costs.fee_rate(order_type))))
        ex = self.costs.execution("buy", ref_price, qty, order_type)
        if qty <= 0 or ex.notional < self.min_notional:
            return Fill("buy", "rejected", f"tamaño mínimo no alcanzado (monto {ex.notional:.2f} < {self.min_notional:g})",
                        order_type=order_type)
        cost = ex.notional + ex.fee
        if cost > self.cash + 1e-9:
            return Fill("buy", "rejected", "saldo insuficiente para cubrir monto y costos", order_type=order_type)
        self.cash -= cost
        self.qty, self.entry_cost = qty, cost
        return Fill("buy", "executed", "ok", qty, ex.price, ex.notional, ex.fee, None, order_type, ex.fee_type,
                    ex.spread_cost, ex.slippage_cost)

    def sell(self, ref_price: float, order_type: str = "market") -> Fill:
        if not (math.isfinite(ref_price) and ref_price > 0):
            return Fill("sell", "rejected", "precio de referencia no válido", order_type=order_type)
        if self.qty <= 0:
            return Fill("sell", "rejected", "no hay posición que vender (sin ventas en corto)", order_type=order_type)
        ex = self.costs.execution("sell", ref_price, self.qty, order_type)
        proceeds = ex.notional - ex.fee
        pnl = proceeds - self.entry_cost
        qty = self.qty
        self.cash += proceeds
        self.qty, self.entry_cost = 0.0, 0.0
        return Fill("sell", "executed", "ok", qty, ex.price, ex.notional, ex.fee, pnl, order_type, ex.fee_type,
                    ex.spread_cost, ex.slippage_cost)
