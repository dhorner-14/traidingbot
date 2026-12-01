"""Compara en el mismo periodo y con los mismos costos: modelo sin LLM, agente con LLM y comprar y mantener.

    cd backend
    python ../scripts/compare_strategies.py --steps 30            # incluye LLM (necesita Ollama corriendo)
    python ../scripts/compare_strategies.py --steps 30 --no-llm   # solo modelo y comprar y mantener
    python ../scripts/compare_strategies.py --sensibilidad --fuente csv --steps 0
        # WP-1: mismos datos con los tres perfiles de costos; escribe la tabla en docs/COSTOS.md
        # y en docs/evidencia/costos_sensibilidad.json

Fuente `mexc`: velas cerradas de MEXC (datos públicos; máx. 500). Fuente `csv`: velas limpias del notebook
(`data/processed/*_1d_limpio.csv`), reproducibles. Es una REPETICIÓN HISTÓRICA (replay), no una conexión en vivo.
Con LLM hace una consulta por símbolo y por día: con 4 símbolos y 30 pasos son ~120 llamadas.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent import MIN_HISTORY                      # noqa: E402
from app.backtest import (CsvMexc, iso_to_ms, partition_bounds, run_agent_variant,   # noqa: E402
                          run_compare, _buy_hold_metrics)
from app.config import ROOT as CFG_ROOT, load_risk     # noqa: E402
from app.costs import COST_PROFILES                    # noqa: E402
from app.metrics import breakeven_from_trades          # noqa: E402
from app.model import load_models                      # noqa: E402

COLS = ["rendimiento_neto_pct", "max_drawdown_pct", "win_rate_pct", "operaciones_cerradas",
        "costos_totales", "latencia_media_ms", "acciones_rechazadas"]


def load_candles(source: str, risk, steps: int, settings=None, periodo: str = "va"):
    """Con `csv`, el periodo por defecto es VA completo (las fechas salen de outputs/tabla_particiones.csv).
    `--periodo te` está prohibido aquí: TE se evalúa una sola vez con el script del WP-11B."""
    if source == "csv":
        if periodo == "te":
            raise SystemExit("TE no se usa en comparaciones ni en sensibilidad (regla 4). Ver docs/MODELO.md.")
        b = partition_bounds(CFG_ROOT / "outputs", risk.symbols[0])
        start, end = b["VA"]
        csv = CsvMexc(risk.symbols, CFG_ROOT / "data" / "processed", until_ms=iso_to_ms(end) + 86_400_000)
        va_days = sum(1 for c in csv.data[risk.symbols[0]] if c.open_time >= iso_to_ms(start))
        steps = min(steps, va_days) if steps else va_days
        return {s: csv.data[s][-(steps + MIN_HISTORY):] for s in risk.symbols}, steps
    from app.mexc import MexcClient
    mexc = MexcClient(settings.mexc_base_url)
    return {s: mexc.closed_candles(s, limit=steps + MIN_HISTORY) for s in risk.symbols}, steps


def sensitivity(candles, models, risk, steps) -> dict:
    """Mismo periodo y mismas señales con cada perfil de costos (sin LLM: es determinista y rápido)."""
    rows = {}
    for profile in COST_PROFILES:
        r = risk.with_profile(profile)
        model = run_agent_variant(candles, models, r, None, steps, use_llm=False, keep_orders=True)
        bh = _buy_hold_metrics(candles, r, steps)
        be = breakeven_from_trades(model.pop("retornos_netos"), r.costs().round_trip_pct("market", "market"))
        model.pop("ordenes", None)
        rows[profile] = {"maker": r.maker_fee_rate, "taker": r.taker_fee_rate, "spread_bps": r.spread_bps,
                         "slippage_bps": r.slippage_bps, "modelo": model, "comprar_y_mantener": bh, "equilibrio": be}
    return rows


def pct(v, d=2):
    return "—" if v is None else f"{v * 100:.{d}f} %"


def render_table(res: dict, meta: dict) -> str:
    lines = [f"Periodo **{meta['periodo']}**: {meta['desde']} a {meta['hasta']} ({meta['pasos']} velas diarias × {len(meta['simbolos'])} pares), "
             f"fuente `{meta['fuente']}`, estrategia «modelo sin LLM». Generado por `scripts/compare_strategies.py "
             f"--sensibilidad` el {meta['generado']}.", "",
             "| Perfil | Maker / taker | Costo ida y vuelta (mercado) | Modelo: rend. neto | Modelo: costos USDT | "
             "Operaciones | Acierto observado | Acierto de equilibrio | Comprar y mantener: rend. neto |",
             "|---|---|---|---|---|---|---|---|---|"]
    for p, r in res.items():
        m, be, bh = r["modelo"], r["equilibrio"], r["comprar_y_mantener"]
        lines.append(f"| `{p}` | {pct(r['maker'])} / {pct(r['taker'])} | {pct(be['costo_ida_vuelta'], 3)} | "
                     f"{m['rendimiento_neto_pct']:.2f} % | {m['costos_totales']:.2f} | {m['operaciones_cerradas']} | "
                     f"{pct(be['acierto_observado'], 1)} | {pct(be['acierto_equilibrio'], 1)} | "
                     f"{bh['rendimiento_neto_pct']:.2f} % |")
    lines += ["", "Spread (medio, por lado) y deslizamiento iguales en los tres perfiles: "
              f"{res[next(iter(res))]['spread_bps']:g} pb y {res[next(iter(res))]['slippage_bps']:g} pb."]
    return "\n".join(lines)


def write_into_costos_md(table: str):
    doc = ROOT / "docs" / "COSTOS.md"
    text = doc.read_text(encoding="utf-8")
    start, end = "<!-- SENSIBILIDAD:INICIO -->", "<!-- SENSIBILIDAD:FIN -->"
    new = re.sub(re.escape(start) + r".*?" + re.escape(end), f"{start}\n{table}\n{end}", text, flags=re.S)
    doc.write_text(new, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--fuente", choices=["mexc", "csv"], default="mexc")
    ap.add_argument("--sensibilidad", action="store_true", help="corre los tres perfiles de costos (sin LLM)")
    ap.add_argument("--periodo", choices=["va", "te"], default="va",
                    help="con --fuente csv: VA completo por defecto (--steps 0) o sus últimas N velas; TE prohibido")
    a = ap.parse_args()
    from app.config import load_settings
    st = load_settings() if (a.fuente == "mexc" or not a.no_llm and not a.sensibilidad) else None
    risk = load_risk(CFG_ROOT / "config" / "risk.yaml")
    models = load_models(CFG_ROOT / "models", risk.symbols)
    candles, a.steps = load_candles(a.fuente, risk, a.steps, st, a.periodo)

    if a.sensibilidad:
        res = sensitivity(candles, models, risk, a.steps)
        first = candles[risk.symbols[0]]
        day = lambda c: datetime.fromtimestamp(c.open_time / 1000, timezone.utc).date().isoformat()
        meta = {"fuente": a.fuente, "periodo": a.periodo.upper() if a.fuente == "csv" else "reciente", "pasos": a.steps, "simbolos": risk.symbols, "desde": day(first[-a.steps]),
                "hasta": day(first[-1]), "generado": datetime.now(timezone.utc).date().isoformat()}
        out = ROOT / "docs" / "evidencia" / "costos_sensibilidad.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"meta": meta, "resultados": res}, indent=2, ensure_ascii=False), encoding="utf-8")
        table = render_table(res, meta)
        write_into_costos_md(table)
        print(table)
        print(f"\nGuardado en {out} y en docs/COSTOS.md")
        return

    from app.llm import OllamaClient
    llm = None if a.no_llm else OllamaClient(st.ollama_url, st.ollama_model)
    res = run_compare(candles, models, risk, llm, a.steps, include_llm=not a.no_llm)
    out = ROOT / "data" / "comparacion.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{'estrategia':22}" + "".join(f"{c[:18]:>20}" for c in COLS))
    for name, m in res.items():
        if "error" in m:
            print(f"{name:22} ERROR: {m['error']}")
            continue
        print(f"{name:22}" + "".join(f"{str(m.get(c)):>20}" for c in COLS))
    print(f"\nGuardado en {out}. Perfil de costos: {risk.cost_profile} (config/risk.yaml).")


if __name__ == "__main__":
    main()
