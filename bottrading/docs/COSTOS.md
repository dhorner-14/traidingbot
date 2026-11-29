# Modelo de costos

Todo cálculo de ejecución (agente en vivo, repetición, backtest, comprar y mantener y scripts) pasa por un solo
módulo: `backend/app/costs.py`. No hay otra fórmula de costos en el proyecto.

## Componentes

| Componente | Orden de mercado | Orden límite |
|---|---|---|
| Comisión | `taker_fee_rate` × monto | `maker_fee_rate` × monto |
| Medio spread (`spread_bps`, por lado) | se paga: compra al ask, vende al bid | no se paga |
| Deslizamiento (`slippage_bps`) | se paga | no se paga (se ejecuta al precio límite) |

Precio de ejecución de mercado: compra a `ref × (1 + spread + desliz.)`, venta a `ref × (1 − spread − desliz.)`.
La orden límite evita spread y deslizamiento a cambio del riesgo de **no llenarse** (WP-4).

Cada ejecución guarda su desglose en la tabla `orders`: `order_type`, `fee_type` (maker/taker), `fee`,
`spread_cost` y `slippage_cost`. Las métricas de costos totales suman los tres.

## Perfiles

| Perfil | Maker | Taker | Origen |
|---|---|---|---|
| `protocolo` | 0 % | 0 % | Protocolo del curso para el agente con MEXC. |
| `academico` (**por defecto**) | 0.10 % | 0.10 % | Supuesto académico de la práctica. Elegido por ser el más conservador: si la estrategia funciona con este costo, funciona con uno menor. |
| `mexc_verificar` | 0 % | 0.05 % | Campos `makerCommission` = "0" y `takerCommission` = "0.0005" de `GET https://api.mexc.com/api/v3/exchangeInfo` para BTCUSDT, ETHUSDT, SOLUSDT y ADAUSDT, consultado el 29 nov 2026. |
| `personalizado` | definido en `risk.yaml` | definido en `risk.yaml` | Para otros escenarios. |

**Qué no se pudo verificar:** la página oficial de tarifas de MEXC (`mexc.com/fee`) genera la tabla con JavaScript
y no se pudo leer; `exchangeInfo` es público y puede no coincidir con la tarifa real de una cuenta concreta (MEXC
indica que la comisión maker puede variar por eventos o región). Por eso el perfil se llama `mexc_verificar`.

Supuestos comunes a los tres perfiles: medio spread de **2 pb** por lado y deslizamiento de **5 pb** por ejecución de
mercado. Son supuestos; el WP-22 mide el deslizamiento real contra el libro de órdenes y calibra el backtest.

## Acierto de equilibrio

Con ganancia bruta media **W**, pérdida bruta media **L** (en fracción del monto) y costo de ida y vuelta **c**,
una operación ganadora deja W − c y una perdedora cuesta L + c. La expectativa es cero cuando

> p* = (L + c) / (W + L)

Implementado en `metrics.breakeven_win_rate` y probado en `tests/test_costs.py` (W = 3 %, L = 1.5 %, c = 0.3 %
→ p* = 40 %). En la tabla siguiente W y L salen de las operaciones cerradas del backtest (rendimiento neto + c).

## Sensibilidad a costos (generada por código)

<!-- SENSIBILIDAD:INICIO -->
Periodo **VA**: 2024-12-26 a 2025-12-05 (345 velas diarias × 4 pares), fuente `csv`, estrategia «modelo sin LLM». Generado por `scripts/compare_strategies.py --sensibilidad` el 2026-11-29.

| Perfil | Maker / taker | Costo ida y vuelta (mercado) | Modelo: rend. neto | Modelo: costos USDT | Operaciones | Acierto observado | Acierto de equilibrio | Comprar y mantener: rend. neto |
|---|---|---|---|---|---|---|---|---|
| `protocolo` | 0.00 % / 0.00 % | 0.140 % | -5.36 % | 230.62 | 14 | 42.9 % | 58.1 % | -24.39 % |
| `academico` | 0.10 % / 0.10 % | 0.340 % | -5.99 % | 558.04 | 14 | 42.9 % | 59.9 % | -24.54 % |
| `mexc_verificar` | 0.00 % / 0.05 % | 0.240 % | -5.68 % | 394.63 | 14 | 42.9 % | 59.0 % | -24.47 % |

Spread (medio, por lado) y deslizamiento iguales en los tres perfiles: 2 pb y 5 pb.
<!-- SENSIBILIDAD:FIN -->

La corrida usa **solo VA** (fechas de `outputs/tabla_particiones.csv`); el script rechaza TE. Una primera corrida
que por error tocó TE se descartó y quedó registrada en `docs/REGISTRO_TE.md`.

**Lectura:** la tabla compara la misma estrategia y el mismo periodo con los tres perfiles. Si el acierto observado
queda por debajo del de equilibrio, la estrategia pierde dinero con ese costo aunque acierte más de la mitad de las
veces. Con pocas operaciones (menos de 30) estas cifras son muy inestables; el WP-3 agrega el intervalo de Wilson.
