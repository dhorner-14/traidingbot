"""WP-25: verificación previa a la entrega (lista de la sección 5 de la guía + matriz de evidencia + entregables).

    .venv\\Scripts\\python scripts/pre_delivery_check.py                 # todo (incluye npm run build y npm test)
    .venv\\Scripts\\python scripts/pre_delivery_check.py --skip-frontend

Comprueba:
1. Matriz (`docs/evidencia/MATRIZ_RUBRICA.md`): 35 filas sin celdas vacías; cada archivo citado existe; cada prueba
   citada pasa; ningún nivel 4 sin al menos una prueba y un archivo de evidencia.
2. Lista de la rúbrica (sección 5): cada punto con sus pruebas o comprobaciones automáticas.
3. Entregables 1 a 5.
4. Suite completa de pruebas, escaneo de secretos y, salvo `--skip-frontend`, build y pruebas del frontend.
Escribe `docs/evidencia/pre_delivery_check.md` y termina con código 1 si algo falla.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PY = sys.executable
MATRIX = ROOT / "docs" / "evidencia" / "MATRIZ_RUBRICA.md"
REPORT = ROOT / "docs" / "evidencia" / "pre_delivery_check.md"

CHECKLIST = [
    ("Las claves no aparecen en el repositorio ni en el navegador",
     ["tests/test_security.py::test_repository_and_bundle_are_clean", "tests/test_audit.py::test_no_secrets_in_audit",
      "tests/test_delivery.py::test_env_example_lists_every_variable_and_has_no_secrets"], ["scan"]),
    ("La app rechaza el endpoint real",
     ["tests/test_api.py::test_no_real_order_routes_exist", "tests/test_security.py::test_client_blocks_real_trading_before_any_request",
      "tests/test_security.py::test_startup_guard_refuses_real_trading_signals"], []),
    ("Ninguna decisión usa la vela en curso ni datos futuros",
     ["tests/test_consistency.py::test_future_mutation_does_not_change_the_decision_at_t", "tests/test_mexc.py::test_open_candle_is_excluded",
      "tests/test_dataset.py::test_features_use_only_the_past", "tests/test_council.py::test_sentiment_uses_the_value_published_up_to_the_decided_candle"], []),
    ("Toda operación tiene SL, TP y tamaño calculado antes de entrar, con su invalidación escrita",
     ["tests/test_execution.py::test_plan_has_sl_tp_size_risk_and_invalidation_before_entry",
      "tests/test_execution.py::test_agent_never_creates_entry_without_full_plan"], []),
    ("Las métricas incluyen comisiones y deslizamiento",
     ["tests/test_costs.py::test_agent_records_cost_breakdown", "tests/test_metrics.py::test_api_metrics_match_backtest_formulas"], ["informe"]),
    ("El modelo supera a una línea base fuera de muestra (si no, el informe lo declara con cifras)", [], ["veredicto"]),
    ("La IA no puede enviar órdenes ni saltar el riesgo",
     ["tests/test_hierarchy.py::test_a_risk_blocked_entry_does_not_consult_llm", "tests/test_hierarchy.py::test_b_council_veto_prevents_entry",
      "tests/test_hierarchy.py::test_c_llm_cannot_originate_a_buy_rules_did_not_propose", "tests/test_api.py::test_llm_proxy_cannot_affect_the_bot"], []),
    ("Cada decisión se puede reconstruir desde la bitácora",
     ["tests/test_audit.py::test_reconstruct_decision_uses_only_the_audit_log"], ["reconstruccion"]),
]

DELIVERABLES = [
    ("1. Repositorio con README, .env.example y CI", ["README.md", ".env.example", "../.github/workflows/ci.yml"]),
    ("2. Diagrama de arquitectura y del flujo de decisión", ["docs/ARQUITECTURA.md"]),
    ("3. Informe de la estrategia", ["docs/INFORME_ESTRATEGIA.md", "scripts/build_strategy_report.py"]),
    ("4. Reporte del modelo: validación temporal, línea base y calibración",
     ["docs/MODELO.md", "notebooks/02_modelos.ipynb", "docs/evidencia/calibracion_va.png"]),
    ("5. Guion de la demo de 10 minutos", ["docs/DEMO.md"]),
]


def parse_matrix():
    rows = []
    text = MATRIX.read_text(encoding="utf-8").split("## Puntaje")[0]      # solo la tabla de indicadores
    for line in text.splitlines():
        if not re.match(r"^\| [1-5] ", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 6:
            rows.append({"raw": line, "error": f"{len(cells)} columnas"})
            continue
        crit, ind, level, evid, tests, cmd = cells
        rows.append({"criterio": crit, "indicador": ind, "nivel": level,
                     "archivos": [p for p in re.findall(r"`([^`]+)`", evid) if "/" in p or "." in p],
                     "pruebas": re.findall(r"`(tests/[^`:]+::[A-Za-z0-9_]+)`", tests), "cmd": cmd,
                     "vacias": [n for n, v in zip(("criterio", "indicador", "nivel", "evidencia", "pruebas", "reproducir"), cells) if not v]})
    return rows


def run_tests(node_ids):
    xml = ROOT / "docs" / "evidencia" / ".pre_delivery_junit.xml"
    proc = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={xml}", *sorted(set(node_ids))],
                          cwd=BACKEND, capture_output=True, text=True)
    status: dict[str, list[bool]] = {}
    if xml.exists():
        for case in ET.parse(xml).getroot().iter("testcase"):
            file = case.get("classname", "").replace(".", "/") + ".py"
            base = (case.get("name") or "").split("[")[0]                 # pruebas parametrizadas: nombre[param]
            ok = not any(child.tag in ("failure", "error", "skipped") for child in case)
            status.setdefault(f"{file}::{base}", []).append(ok)
        xml.unlink()
    return {n: bool(status.get(n)) and all(status[n]) for n in node_ids}, proc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-frontend", action="store_true")
    a = ap.parse_args()
    lines, fails = [], 0

    def check(ok, text):
        nonlocal fails
        fails += 0 if ok else 1
        lines.append(f"| {'✅' if ok else '❌'} | {text} |")

    # 1. matriz -------------------------------------------------------------------------------------------------
    rows = parse_matrix()
    lines += ["## 1. Matriz de evidencia", "", "| Estado | Comprobación |", "|---|---|"]
    check(len(rows) == 35, f"35 indicadores en la matriz (hay {len(rows)})")
    all_tests = [t for r in rows for t in r.get("pruebas", [])] + [t for _, ts, _ in CHECKLIST for t in ts]
    results, proc = run_tests(all_tests)
    for r in rows:
        if "error" in r:
            check(False, f"fila mal formada: {r['raw'][:80]}")
            continue
        name = f"{r['criterio']} · {r['indicador']} (nivel {r['nivel']})"
        missing = [p for p in r["archivos"] if not (ROOT / p).exists()]
        bad = [t for t in r["pruebas"] if not results.get(t)]
        ok = not r["vacias"] and not missing and not bad and r["nivel"] in ("3", "4")
        if r["nivel"] == "4":
            ok = ok and bool(r["pruebas"]) and bool(r["archivos"])
        detail = "" if ok else f" — vacías {r['vacias']} · faltan {missing} · fallan {bad}"
        check(ok, f"{name}: {len(r['archivos'])} archivos, {len(r['pruebas'])} pruebas{detail}")
    # 2. lista de la rúbrica --------------------------------------------------------------------------------------
    lines += ["", "## 2. Lista de verificación de la rúbrica (sección 5)", "", "| Estado | Punto |", "|---|---|"]
    scan = subprocess.run([PY, "scripts/scan_secrets.py"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    for text, tests, extra in CHECKLIST:
        ok = all(results.get(t) for t in tests)
        notes = [f"{len(tests)} pruebas"] if tests else []
        if "scan" in extra:
            ok = ok and scan.returncode == 0
            notes.append("scan_secrets " + ("ok" if scan.returncode == 0 else "FALLA"))
        if "informe" in extra:
            inf = (ROOT / "docs" / "INFORME_ESTRATEGIA.md")
            has = inf.exists() and "comisiones" in inf.read_text(encoding="utf-8") and "deslizamiento" in inf.read_text(encoding="utf-8")
            ok = ok and has
            notes.append("informe con comisiones y deslizamiento" if has else "informe sin costos")
        if "veredicto" in extra:
            md = (ROOT / "docs" / "MODELO.md").read_text(encoding="utf-8")
            declared = "Criterio pre-registrado" in md and ("no supera" in md.lower() or "no cumple" in md.lower())
            ok = declared
            notes.append("declarado con cifras: NO está demostrado que el modelo supere a la línea base (el modelo lineal no "
                         "cumplía el criterio en ningún periodo; el clasificador opera 11 veces en VA y pierde en F4); "
                         "bootstrap y TE pendientes (WP-11B)" if declared else "falta el veredicto")
        if "reconstruccion" in extra:
            ev = ROOT / "docs" / "evidencia" / "reconstruccion_decision.txt"
            real = ev.exists() and "FALLA" not in ev.read_text(encoding="utf-8") and "[ok]" in ev.read_text(encoding="utf-8")
            ok = ok and real
            notes.append("reconstrucción de una decisión real en verde" if real else "sin reconstrucción real")
        check(ok, f"{text} ({'; '.join(notes)})")
    # 3. entregables -------------------------------------------------------------------------------------------
    lines += ["", "## 3. Entregables", "", "| Estado | Entregable |", "|---|---|"]
    for text, files in DELIVERABLES:
        missing = [f for f in files if not (ROOT / f).exists()]
        ok = not missing
        if "docs/ARQUITECTURA.md" in files and ok:
            ok = (ROOT / "docs" / "ARQUITECTURA.md").read_text(encoding="utf-8").count("```mermaid") >= 2
        check(ok, text + ("" if not missing else f" — faltan {missing}"))
    # 4. suites ------------------------------------------------------------------------------------------------
    lines += ["", "## 4. Suites", "", "| Estado | Suite |", "|---|---|"]
    full = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=BACKEND, capture_output=True, text=True)
    summary = (full.stdout.strip().splitlines() or ["?"])[-1]
    check(full.returncode == 0, f"backend: `pytest -q` → {summary}")
    check(scan.returncode == 0, "escaneo de secretos y rutas de trading real (`scripts/scan_secrets.py`)")
    if not a.skip_frontend:
        npm = "npm.cmd" if sys.platform.startswith("win") else "npm"
        b = subprocess.run([npm, "run", "build"], cwd=ROOT / "frontend", capture_output=True, text=True)
        check(b.returncode == 0, "frontend: `npm run build` (tsc estricto + vite)")
        t = subprocess.run([npm, "test"], cwd=ROOT / "frontend", capture_output=True, text=True)
        check(t.returncode == 0, "frontend: `npm test` (cliente WebSocket)")
    else:
        lines.append("| ⏭️ | frontend omitido (`--skip-frontend`) |")
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = ["# Verificación previa a la entrega", "",
           f"Generado por `scripts/pre_delivery_check.py` el {datetime.now(timezone.utc).isoformat(timespec='seconds')} "
           f"(commit `{head}`). Resultado: **{'sin fallos' if fails == 0 else f'{fails} fallo(s)'}**.", ""] + lines + [
           "", "Pendientes declarados (no son fallos: la matriz los reclama como nivel 3): CI verde en GitHub tras push, "
           "WP-11B (bootstrap, deriva y TE una sola vez), MLP/LSTM en Colab T4, 20 resultados para auditar pesos.", ""]
    REPORT.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))
    if proc.returncode not in (0, 1) and not results:
        print(proc.stdout[-2000:], proc.stderr[-2000:])
    sys.exit(0 if fails == 0 else 1)


if __name__ == "__main__":
    main()
