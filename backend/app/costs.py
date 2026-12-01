"""Modelo de costos único (WP-1). TODO cálculo de ejecución pasa por aquí: agente, simulador, backtest y scripts.

Componentes de una ejecución, como fracción del monto negociado:
- Comisión: `maker_fee_rate` para órdenes límite (aportan liquidez) y `taker_fee_rate` para órdenes de mercado.
- Medio spread (`spread_bps`, por lado): una orden de mercado compra en el ask y vende en el bid, es decir, paga
  medio spread respecto del precio medio de referencia.
- Deslizamiento (`slippage_bps`): movimiento adicional del precio al ejecutar a mercado.

Una orden límite se ejecuta a su precio límite: paga comisión maker y no paga spread ni deslizamiento (a cambio,
puede no llenarse). Una orden de mercado paga comisión taker + medio spread + deslizamiento.
"""
from __future__ import annotations

from dataclasses import dataclass

ORDER_TYPES = ("market", "limit")

# Perfiles predefinidos: (maker, taker) por lado.
# - protocolo: 0 % (protocolo del curso para el agente con MEXC).
# - academico: 0.10 % por lado (supuesto académico de la práctica; conservador).
# - mexc_verificar: lo que devolvió la API pública /api/v3/exchangeInfo de MEXC el 2026-11-29 para BTCUSDT,
#   ETHUSDT, SOLUSDT y ADAUSDT (makerCommission "0", takerCommission "0.0005"). La página oficial de tarifas no
#   se pudo leer (se genera con JavaScript), y exchangeInfo es público: puede no coincidir con la tarifa real de una
#   cuenta concreta. Ver docs/COSTOS.md.
COST_PROFILES: dict[str, tuple[float, float]] = {
    "protocolo": (0.0, 0.0),
    "academico": (0.001, 0.001),
    "mexc_verificar": (0.0, 0.0005),
}
CUSTOM_PROFILE = "personalizado"


@dataclass(frozen=True)
class Execution:
    side: str              # buy | sell
    order_type: str        # market | limit
    price: float           # precio de ejecución (incluye spread y deslizamiento si es de mercado)
    qty: float
    notional: float        # qty * price
    fee: float
    fee_type: str          # maker | taker
    spread_cost: float     # en moneda cotizada (USDT)
    slippage_cost: float   # en moneda cotizada (USDT)

    @property
    def total_cost(self) -> float:
        return self.fee + self.spread_cost + self.slippage_cost


@dataclass(frozen=True)
class CostModel:
    maker_fee_rate: float = 0.0
    taker_fee_rate: float = 0.0
    spread_bps: float = 0.0          # MEDIO spread por lado
    slippage_bps: float = 0.0

    def __post_init__(self):
        for name in ("maker_fee_rate", "taker_fee_rate", "spread_bps", "slippage_bps"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} no puede ser negativo")

    @classmethod
    def from_risk(cls, cfg) -> "CostModel":
        return cls(cfg.maker_fee_rate, cfg.taker_fee_rate, cfg.spread_bps, cfg.slippage_bps)

    @staticmethod
    def _check(order_type: str):
        if order_type not in ORDER_TYPES:
            raise ValueError(f"order_type debe ser uno de {ORDER_TYPES}; recibido {order_type!r}")

    def fee_rate(self, order_type: str) -> float:
        self._check(order_type)
        return self.maker_fee_rate if order_type == "limit" else self.taker_fee_rate

    def impact(self, order_type: str) -> tuple[float, float]:
        """(medio spread, deslizamiento) como fracción del precio. Cero para órdenes límite."""
        self._check(order_type)
        if order_type == "limit":
            return 0.0, 0.0
        return self.spread_bps / 10_000.0, self.slippage_bps / 10_000.0

    def exec_price(self, side: str, ref_price: float, order_type: str = "market") -> float:
        half, slip = self.impact(order_type)
        sign = 1.0 if side == "buy" else -1.0
        return ref_price * (1.0 + sign * (half + slip))

    def execution(self, side: str, ref_price: float, qty: float, order_type: str = "market") -> Execution:
        if side not in ("buy", "sell"):
            raise ValueError(f"side debe ser buy o sell; recibido {side!r}")
        half, slip = self.impact(order_type)
        price = self.exec_price(side, ref_price, order_type)
        notional = qty * price
        fee = notional * self.fee_rate(order_type)
        return Execution(side, order_type, price, qty, notional, fee,
                         "maker" if order_type == "limit" else "taker",
                         spread_cost=qty * ref_price * half, slippage_cost=qty * ref_price * slip)

    def one_way_pct(self, order_type: str = "market") -> float:
        """Costo de una ejecución como fracción del monto (comisión + medio spread + deslizamiento)."""
        half, slip = self.impact(order_type)
        return self.fee_rate(order_type) + half + slip

    def round_trip_pct(self, entry_type: str = "market", exit_type: str = "market") -> float:
        """Costo de ida y vuelta (entrada + salida) como fracción del monto."""
        return self.one_way_pct(entry_type) + self.one_way_pct(exit_type)


def profile_rates(profile: str) -> tuple[float, float]:
    if profile not in COST_PROFILES:
        raise KeyError(f"perfil de costos desconocido: {profile!r}; opciones: {sorted(COST_PROFILES)}")
    return COST_PROFILES[profile]
