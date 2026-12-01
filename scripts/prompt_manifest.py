"""Registra prompts nuevos en backend/prompts/MANIFEST.json (WP-12).

    .venv\\Scripts\\python scripts/prompt_manifest.py            # agrega los .md nuevos; verifica los existentes

Nunca reescribe el hash de un archivo ya registrado: si su contenido cambió, termina con error y pide crear una
versión nueva (`<nombre>.v<N+1>.md`). Si hay varias versiones de un prompt, la vigente es la de número mayor; las
anteriores se quitan del directorio (siguen en el historial de git).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.prompts import HEADER, PROMPTS_DIR, sha256_bytes   # noqa: E402

NAME = re.compile(r"^([a-z_]+)\.v(\d+)\.md$")


def main():
    mf = PROMPTS_DIR / "MANIFEST.json"
    manifest = json.loads(mf.read_text(encoding="utf-8"))["prompts"] if mf.exists() else {}
    by_file = {e["archivo"]: (n, e) for n, e in manifest.items()}
    files = {}
    for p in sorted(PROMPTS_DIR.glob("*.md")):
        m = NAME.match(p.name)
        if not m:
            raise SystemExit(f"Nombre inválido: {p.name} (se espera <nombre>.v<N>.md)")
        name, ver = m.group(1), int(m.group(2))
        h = HEADER.match(p.read_text(encoding="utf-8").replace("\r\n", "\n"))
        if not h or h.group(1) != name or int(h.group(2)) != ver:
            raise SystemExit(f"{p.name}: el encabezado debe ser '<!-- prompt: {name} · version: {ver} -->'")
        digest = sha256_bytes(p.read_bytes())
        if p.name in by_file and by_file[p.name][1]["sha256"] != digest:
            raise SystemExit(f"{p.name} cambió después de registrarse. Crea {name}.v{ver + 1}.md en lugar de editarlo.")
        if name not in files or ver > files[name]["version"]:
            files[name] = {"archivo": p.name, "version": ver, "sha256": digest}
    mf.write_text(json.dumps({"prompts": dict(sorted(files.items()))}, indent=2, ensure_ascii=False) + "\n",
                  encoding="utf-8", newline="\n")
    for n, e in sorted(files.items()):
        print(f"{n}: v{e['version']} {e['sha256'][:12]}")


if __name__ == "__main__":
    main()
