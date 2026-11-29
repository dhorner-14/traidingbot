"""Escaneo de secretos del repositorio y del bundle del frontend (WP-0B).

Verifica que:
1. Git no versiona `.env` ni bases de datos (`*.db`, `*.sqlite`).
2. El valor real de `API_KEY` (si existe `.env`) no aparece en ningún archivo versionado ni en `frontend/dist/`.
3. El frontend no define variables `VITE_*` con claves (Vite las incrusta en el bundle).
4. El código del backend no contiene rutas de órdenes ni de firma de MEXC.

Uso:  python scripts/scan_secrets.py        (código de salida 1 si encuentra algo)
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_BACKEND = ("api/v3/order", "signature=", "X-MEXC-APIKEY", "api/v3/account", "/capital/withdraw")
VITE_KEY = re.compile(r"VITE_\w*(KEY|SECRET|TOKEN)\w*", re.I)


def tracked_files(root: Path) -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
        return [root / p for p in out.decode("utf-8", "replace").split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def read_api_key(root: Path) -> str | None:
    env = root / ".env"
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().startswith("API_KEY="):
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            return value or None
    return None


def scan(root: Path = ROOT, api_key: str | None = None, files: list[Path] | None = None) -> list[str]:
    findings: list[str] = []
    files = tracked_files(root) if files is None else files
    for f in files:
        rel = f.relative_to(root).as_posix() if f.is_relative_to(root) else str(f)
        if rel.endswith(".env") or f.name == ".env" or f.suffix in (".db", ".sqlite"):
            findings.append(f"archivo sensible versionado: {rel}")
    dist = root / "frontend" / "dist"
    candidates = list(files) + ([p for p in dist.rglob("*") if p.is_file()] if dist.exists() else [])
    key = api_key if api_key is not None else read_api_key(root)
    for f in candidates:
        if not f.exists() or f.stat().st_size > 5_000_000:
            continue
        rel = f.relative_to(root).as_posix() if f.is_relative_to(root) else str(f)
        text = f.read_text(encoding="utf-8", errors="ignore")
        if key and len(key) >= 16 and key in text:
            findings.append(f"el valor de API_KEY aparece en {rel}")
        if rel.startswith("frontend/") and not rel.startswith("frontend/node_modules") and VITE_KEY.search(text):
            findings.append(f"variable VITE_* con clave en {rel} (Vite la incrustaría en el navegador)")
        if rel.startswith("backend/app/"):
            for s in FORBIDDEN_BACKEND:
                if s.lower() in text.lower():
                    findings.append(f"cadena prohibida {s!r} en {rel}")
    return findings


def main() -> int:
    found = scan()
    for f in found:
        print("✗", f)
    if not found:
        print("✓ sin secretos ni rutas de trading real")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
