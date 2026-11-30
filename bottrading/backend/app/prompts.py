"""Prompts versionados (WP-12).

Cada prompt vive en `backend/prompts/<nombre>.v<N>.md` con un encabezado `<!-- prompt: <nombre> · version: <N> -->`.
`prompts/MANIFEST.json` guarda el sha256 esperado de cada archivo. El cargador se niega a arrancar si un archivo
no coincide con su hash, si falta o si hay un .md sin registrar: cambiar el contenido exige una versión nueva
(`scripts/prompt_manifest.py`). Cada decisión guarda nombre, versión y hash de los prompts usados.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
HEADER = re.compile(r"^<!--\s*prompt:\s*([a-z_]+)\s*·\s*version:\s*(\d+)\s*-->\s*\n")


class PromptIntegrityError(ConfigError):
    pass


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    sha256: str
    text: str

    def ref(self) -> dict:
        return {"nombre": self.name, "version": self.version, "sha256": self.sha256}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_prompts(directory: Path = PROMPTS_DIR) -> dict[str, Prompt]:
    directory = Path(directory)
    mf = directory / "MANIFEST.json"
    if not mf.exists():
        raise PromptIntegrityError(f"Falta {mf}. Genera el manifiesto con scripts/prompt_manifest.py.")
    manifest = json.loads(mf.read_text(encoding="utf-8"))["prompts"]
    registered = {e["archivo"] for e in manifest.values()}
    extra = sorted(p.name for p in directory.glob("*.md") if p.name not in registered)
    if extra:
        raise PromptIntegrityError(f"Prompts sin registrar en MANIFEST.json: {extra}.")
    out = {}
    for name, e in manifest.items():
        path = directory / e["archivo"]
        if not path.exists():
            raise PromptIntegrityError(f"Falta el prompt {e['archivo']} declarado en MANIFEST.json.")
        raw = path.read_bytes()
        if sha256_bytes(raw) != e["sha256"]:
            raise PromptIntegrityError(f"El prompt {e['archivo']} cambió y su hash no coincide con MANIFEST.json. "
                                       "Un cambio de contenido exige una versión nueva (archivo .v<N+1>.md).")
        text = raw.decode("utf-8").replace("\r\n", "\n")
        m = HEADER.match(text)
        if not m or m.group(1) != name or int(m.group(2)) != e["version"]:
            raise PromptIntegrityError(f"Encabezado inválido en {e['archivo']}: se espera "
                                       f"'<!-- prompt: {name} · version: {e['version']} -->'.")
        out[name] = Prompt(name, e["version"], e["sha256"], text[m.end():].strip())
    return out
