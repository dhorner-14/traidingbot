"""WP-25: informe de la estrategia (entregable nº 3), generado en parte por código.

    cd backend
    ..\\.venv\\Scripts\\python ../scripts/build_strategy_report.py

Corre la configuración CONGELADA (clasificador v2 de models/clasificador/, config/strategy.yaml y config/risk.yaml)
en VA con el mismo Agent del bot, con los tres perfiles de costos, y escribe docs/INFORME_ESTRATEGIA.md: reglas
leídas de la configuración, métricas con comisiones, spread y deslizamiento, acierto de equilibrio, comparación con
comprar y mantener, tabla por régimen (de docs/evidencia/lineas_base.json) y resultados de calibración y pliegues
(de docs/evidencia/calibracion.json). TE no se usa (WP-11B).
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import metrics as M                                     # noqa: E402
from app.agent import MIN_HISTORY, Agent                        # noqa: E402
from app.backtest import CsvMexc, StaticMexc, _buy_hold_metrics, iso_to_ms, partition_bounds   # noqa: E402
from app.config import load_risk, load_strategy                 # noqa: E402
from app.costs import COST_PROFILES                             # noqa: E402
from app.db import Database                                     # noqa: E402
from app.mexc import DAY_MS                                     # noqa: E402
from app.model import load_models                               # noqa: E402

EVID = ROOT / "docs" / "evidencia"


def run_frozen(risk, strat, models, candles, steps):
    db = Database(":memory:")
    ag = Agent(risk, db, StaticMexc(candles), None, models, use_llm=False, strategy=strat)
    ag.replay(steps=steps, use_llm=False)
    ag.liquidate("replay", prices={s: candles[s][-1].close for s in candles})
    orders = db.orders("replay", None, 1_000_000)
    decisions = db.decisions("replay", None, 1_000_000)
    times = sorted({d["candle_time"] for d in decisions})
    by_t: dict[int, float] = {}
    for e in db.equity_series("replay", None, 1_000_000):
        if e["candle_time"] in times:
            by_t[e["candle_time"]] = by_t.get(e["candle_time"], 0.0) + e["equity"]
    final = sum(s["cash"] for s in db.all_sleeves("replay").values())
    equity = [risk.initial_capital] + [by_t[t] for t in times if t in by_t] + [final]
    ex = [o for o in orders if o["status"] == "executed"]
    pnls = [o["pnl"] for o in ex if o["side"] == "sell" and o.get("pnl") is not None]
    costs = {k: round(sum(o.get(c) or 0 for o in ex), 2) for k, c in
             (("comisiones", "fee"), ("spread", "spread_cost"), ("deslizamiento", "slippage_cost"))}
    costs["total"] = round(sum(costs.values()), 2)
    s = M.summary(pnls, equity, costs=costs)
    exits: dict[str, int] = {}
    for o in ex:
        if o["side"] == "sell":
            exits[o.get("reason") or "—"] = exits.get(o.get("reason") or "—", 0) + 1
    be = M.breakeven_from_trades(M.closed_trade_returns(orders), risk.costs().round_trip_pct("market", "market"))
    return {"rend_pct": (final / risk.initial_capital - 1) * 100, "resumen": s, "costos": costs, "salidas": exits,
            "equilibrio": be, "operaciones": len(pnls)}


def fmt(v, d=2, suf=""):
    if v is None:
        return "—"
    if isinstance(v, (list, tuple)):
        return f"[{v[0] * 100:.1f} %, {v[1] * 100:.1f} %]"
    return f"{v:.{d}f}{suf}"


def main():
    risk, strat = load_risk(), load_strategy()
    models = load_models(ROOT / "models", risk.symbols, strat.modelo)
    contract = json.loads((ROOT / "models" / "clasificador" / "features.json").read_text(encoding="utf-8"))
    b = partition_bounds(ROOT / "outputs", risk.symbols[0])
    start, end = b["VA"]
    csvm = CsvMexc(risk.symbols, ROOT / "data" / "processed", until_ms=iso_to_ms(end) + DAY_MS)
    steps = sum(1 for c in csvm.data[risk.symbols[0]] if c.open_time >= iso_to_ms(start))
    candles = {s: csvm.data[s][-(steps + MIN_HISTORY):] for s in risk.symbols}
    res, bh = {}, {}
    for prof in COST_PROFILES:
        r = risk.with_profile(prof)
        res[prof] = run_frozen(r, strat, models, candles, steps)
        bh[prof] = _buy_hold_metrics(candles, r, steps)
    main_p = risk.cost_profile
    m, s = res[main_p], res[main_p]["resumen"]
    lb = json.loads((EVID / "lineas_base.json").read_text(encoding="utf-8"))
    cal = json.loads((EVID / "calibracion.json").read_text(encoding="utf-8"))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    c = risk.costs()
    sz = risk.sizing_config()
    L = [
        "# Informe de la estrategia (entregable nº 3)", "",
        f"Generado por `scripts/build_strategy_report.py` el {datetime.now(timezone.utc).date().isoformat()} "
        f"(commit `{commit}`). Las tablas salen de la configuración congelada y de corridas con el mismo `Agent` del bot; "
        "no se escribieron a mano. Detalle y justificación: `docs/ESTRATEGIA.md`, `docs/RIESGO.md`, `docs/TAMANO.md`, "
        "`docs/COSTOS.md`, `docs/MODELO.md`.", "",
        "## 1. Tesis", "",
        "**Seguimiento de tendencia con confirmación, solo long.** Un clasificador calibrado estima la probabilidad de que "
        "una entrada larga toque el TP antes que el SL; solo se opera si además el mercado está en tendencia alcista "
        "ordenada y la volatilidad no está en un pico. Funciona (si funciona) en tendencias ordenadas; falla en mercados "
        "laterales (cruces falsos) y en picos de volatilidad, donde el SL por ATR queda lejos. En tendencia bajista el "
        "bot queda en efectivo.", "",
        "## 2. Reglas (leídas de `config/strategy.yaml`, `config/risk.yaml` y del contrato del modelo)", "",
        "| Elemento | Regla |", "|---|---|",
        f"| Señal | Probabilidad calibrada «TP antes que SL» ≥ `p_min` = {contract['p_min']} (modelo `{contract['model_version']}`) |",
        f"| Confirmación | Cierre > SMA{strat.filters().sma_fast} y > SMA{strat.filters().sma_slow}; ATR{strat.filters().atr_period}/precio ≤ percentil "
        f"{strat.filters().vol_percentile_max:.0%} de {strat.filters().vol_lookback} velas |",
        f"| Entrada | Orden `{strat.entry_order_type}` a la apertura siguiente (límite opcional a cierre − {strat.entry_limit_offset_atr}·ATR, vence en {strat.entry_expiry_hours} h) |",
        f"| Stop loss | entrada − {strat.sl_atr_mult}·ATR{strat.atr_period} (redondeado al tick); es el invalidador de la tesis |",
        f"| Take profit | entrada + {strat.tp_atr_mult}·ATR{strat.atr_period}; RR neto mínimo {strat.min_rr_net} con costos de ida y vuelta |",
        "| Invalidación | Entrada pendiente: se cancela si un cierre diario cae bajo el SL antes de llenarse. Posición: el SL. |",
        f"| Tamaño | Riesgo fijo {sz.risk_per_trade_pct:.1%} del patrimonio de la bolsa hasta {sz.kelly_min_trades} operaciones; luego Kelly × {sz.kelly_fraction} sobre la cota inferior de Wilson, tope {sz.kelly_f_max:.0%} |",
        f"| Tiempo máximo | {strat.max_hold_days} días |",
        f"| Salida por señal contraria | {'sí' if strat.contrary_signal_exit else 'no (enmienda 3: la operación termina por SL, TP, tiempo o riesgo)'} |",
        f"| Riesgo del portafolio | pérdida diaria {risk.max_daily_loss_portfolio:.0%}, drawdown diario {risk.max_daily_drawdown:.0%}, drawdown máximo {risk.max_drawdown:.0%}, "
        f"{risk.max_open_positions} posiciones, {risk.max_consecutive_losses} pérdidas seguidas, kill switch |",
        "| Short | No hay: spot de MEXC, el protocolo prohíbe cortos, y sus costos (préstamo, funding, liquidación) no están modelados (`docs/ESTRATEGIA.md`). |",
        "", "## 3. Costos", "",
        f"Perfil principal `{main_p}`: maker {c.maker_fee_rate:.2%}, taker {c.taker_fee_rate:.2%}, medio spread {c.spread_bps:g} pb y "
        f"deslizamiento {c.slippage_bps:g} pb por lado → costo de ida y vuelta a mercado {c.round_trip_pct('market', 'market'):.3%}. "
        "Deslizamiento medido con el libro real: `docs/EJECUCION.md`.", "",
        f"## 4. Métricas en VA con comisiones, spread y deslizamiento ({start} a {end}, {steps} días × 4 pares)", "",
        "| Métrica | Estrategia congelada | Comprar y mantener |", "|---|---|---|",
        f"| Rendimiento neto | {fmt(m['rend_pct'], 2, ' %')} | {fmt(bh[main_p]['rendimiento_neto_pct'], 2, ' %')} |",
        f"| Sharpe (diario, √365) | {fmt(s['sharpe'])} | {fmt(bh[main_p]['sharpe'])} |",
        f"| Drawdown máximo | {fmt((s['max_drawdown'] or 0) * 100, 2, ' %')} | {fmt(bh[main_p]['max_drawdown_pct'], 2, ' %')} |",
        f"| Operaciones cerradas | {m['operaciones']} | 4 (una por par) |",
        f"| Acierto (IC 95 % de Wilson) | {fmt((s['win_rate'] or 0) * 100 if s['win_rate'] is not None else None, 1, ' %')} {fmt(s['win_rate_ic95'])} | — |",
        f"| Acierto de equilibrio | {fmt((m['equilibrio'].get('acierto_equilibrio') or 0) * 100 if m['equilibrio'].get('acierto_equilibrio') is not None else None, 1, ' %')} | — |",
        f"| Profit factor | {fmt(s['profit_factor'])} | — |",
        f"| Expectativa por operación | {fmt(s['expectativa_usdt'], 2, ' USDT')} | — |",
        f"| Costos pagados | {m['costos']['total']:.2f} USDT (comisiones {m['costos']['comisiones']:.2f}, spread {m['costos']['spread']:.2f}, deslizamiento {m['costos']['deslizamiento']:.2f}) | {bh[main_p]['costos_totales']:.2f} USDT |",
        f"| Muestra pequeña (< 30 operaciones) | {'sí' if s['muestra_pequena'] else 'no'} | — |",
        f"| Salidas por motivo | {', '.join(f'{k}: {v}' for k, v in sorted(m['salidas'].items())) or '—'} | — |",
        "", "### Sensibilidad a los costos (misma estrategia y periodo)", "",
        "| Perfil | Rend. neto estrategia | Costos | Comprar y mantener |", "|---|---|---|---|"]
    for prof in COST_PROFILES:
        L.append(f"| `{prof}` | {fmt(res[prof]['rend_pct'], 2, ' %')} | {res[prof]['costos']['total']:.2f} USDT | "
                 f"{fmt(bh[prof]['rendimiento_neto_pct'], 2, ' %')} |")
    L += ["", "## 5. Walk-forward en TR y selección (de `docs/evidencia/calibracion.json`)", "",
          f"`p_min` elegido en VA con la regla pre-registrada: **{cal['p_min']['elegido']}** ({cal['p_min']['motivo']}).", "",
          "| Periodo | Sharpe neto | Operaciones |", "|---|---|---|"]
    base = next(r for r in cal["estrategia"]["filas"] if r["partida"])
    for k in ("VA", "F1", "F2", "F3", "F4"):
        L.append(f"| {k} | {fmt(base[k]['sharpe'])} | {base[k]['operaciones']} |")
    # Acierto (operaciones ganadoras, netas de costos) fuera de muestra, por periodo y total, con IC 95 % de Wilson
    L += ["", "### Acierto fuera de muestra (operaciones ganadoras, netas de costos)", "",
          "VA y las pruebas de los 4 pliegues walk-forward de TR, con la estrategia congelada. Las ganadoras se derivan "
          "del acierto y del número de operaciones de cada periodo en `docs/evidencia/calibracion.json`.", "",
          "| Periodo | Ganadoras / cerradas | Acierto | IC 95 % (Wilson) |", "|---|---|---|---|"]
    tot_w = tot_n = 0
    for k in ("VA", "F1", "F2", "F3", "F4"):
        n = int(base[k]["operaciones"])
        if n == 0:
            L.append(f"| {k} | 0 / 0 | — | sin operaciones |")
            continue
        w = round((base[k]["acierto_pct"] or 0) / 100 * n)
        tot_w, tot_n = tot_w + w, tot_n + n
        ci = M.wilson_interval(w, n)
        L.append(f"| {k} | {w} / {n} | {w / n:.1%} | {fmt(ci) if ci else '—'} |")
    ci = M.wilson_interval(tot_w, tot_n) if tot_n else None
    L.append(f"| **Total** | **{tot_w} / {tot_n}** | **{tot_w / tot_n:.1%}** | **{fmt(ci) if ci else '—'}** |" if tot_n
             else "| **Total** | 0 / 0 | — | — |")
    if tot_n and ci:
        L += ["", f"La cota inferior del intervalo total ({ci[0]:.1%}) indica el acierto mínimo plausible fuera de muestra. "
              f"Ser rentable exige además superar el acierto de equilibrio (sección 4): en un pliegue con acierto "
              f"inferior a ese umbral la estrategia pierde aunque gane una parte de sus operaciones."]
    L += ["", "## 6. Rendimiento por régimen (VA, modelo del protocolo; de `docs/evidencia/lineas_base.json`)", "",
          "| Régimen | Días·par | Rend. diario medio del activo | Operaciones | Rend. medio por operación |", "|---|---|---|---|---|"]
    va = next(r for r in lb["resultados"] if r["periodo"] == "VA")
    for g in va["regimen"]:
        L.append(f"| {g['regimen']} | {g['dias_par']} | {fmt(g['ret_diario_activo_pct'], 3, ' %')} | {g['modelo_operaciones']} | "
                 f"{fmt(g['modelo_ret_medio_pct'], 2, ' %')} |")
    L += ["", "## 7. Lectura honesta", "",
          "- Con todos los costos incluidos, la estrategia congelada opera muy poco en VA y su resultado no es "
          "estadísticamente distinguible de cero: la muestra es pequeña (ver la fila «Muestra pequeña»).",
          "- Ganarle a comprar y mantener en un año bajista refleja sobre todo el tiempo en efectivo, no una ventaja.",
          "- En los pliegues walk-forward de TR la estrategia casi no opera o pierde (sección 5).",
          "- La evaluación única en TE, con *block bootstrap* contra cada línea base, está pendiente (WP-11B) y se "
          "reportará sea cual sea el resultado. Hasta entonces **no se afirma rentabilidad**.", ""]
    out = ROOT / "docs" / "INFORME_ESTRATEGIA.md"
    out.write_text("\n".join(L), encoding="utf-8")
    (EVID / "informe_estrategia.json").write_text(json.dumps({"va": {k: {kk: vv for kk, vv in v.items()} for k, v in res.items()},
                                                             "comprar_y_mantener": bh}, indent=2, ensure_ascii=False, default=float),
                                                  encoding="utf-8")
    print(f"Escrito {out}")
    print(f"VA ({main_p}): estrategia {m['rend_pct']:+.2f} % · {m['operaciones']} op. · B&H {bh[main_p]['rendimiento_neto_pct']:+.2f} %")


if __name__ == "__main__":
    main()
