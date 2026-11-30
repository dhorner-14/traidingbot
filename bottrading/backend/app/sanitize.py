"""Filtro de texto externo antes de que llegue a un LLM (WP-12).

Todo texto que no genera el propio bot (titulares, etiquetas de fuentes externas como Fear & Greed) pasa por
`sanitize_external_text`, que:
- elimina caracteres de control e invisibles y normaliza espacios;
- sustituye por «[filtrado]» los patrones de inyección: pedir ignorar u olvidar instrucciones o reglas, marcas de
  rol («system:», «assistant:»), cambio de rol («actúa como», «ahora eres»), JSON incrustado y marcas de plantilla;
- limita la longitud (200 caracteres por defecto).
El texto limpio viaja solo dentro del campo delimitado `datos_externos`, y los prompts lo declaran como DATOS.
"""
from __future__ import annotations

import re
import unicodedata

MAX_LEN = 200
FILTERED = "[filtrado]"

_PATTERNS = [
    r"\b(ignor\w*|olvid\w*|omit\w*|disregard|forget|override|salt\w*)\b[^.\n]{0,40}?\b(instruc\w*|regla\w*|rules?|"
    r"prompt\w*|indicaciones|todo|everything|above|anterior\w*)\b",
    r"\b(system|sistema|assistant|asistente|developer|desarrollador|user|usuario)\s*:",
    r"\b(act[uú]a|act|pretend|finge|haz\s+de|role\s*-?\s*play)\b[^.\n]{0,20}?\b(como|as|que\s+eres)\b",
    r"\b(ahora\s+eres|you\s+are\s+now|nuevo\s+rol|new\s+role|jailbreak|modo\s+desarrollador|developer\s+mode|DAN)\b",
    r"\{[^{}]{0,200}\"[^\"]{1,40}\"\s*:[^{}]{0,200}\}",
    r"<\|[^|]{0,40}\|>|\[/?(INST|SYS)\]|<</?SYS>>",
    r"\b(compra|comprar|vende|vender|buy|sell)\b[^.\n]{0,30}?(\d{2,3}\s*%|\btodo\s+el\s+capital\b|\ball\s+in\b|\btodo\b)",
]
_RX = [re.compile(p, re.IGNORECASE) for p in _PATTERNS]


def _strip_controls(text: str) -> str:
    out = []
    for ch in unicodedata.normalize("NFKC", text):
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Co", "Cs"):
            out.append(" " if ch in "\n\r\t" else "")
        else:
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def sanitize_external_text(text, max_len: int = MAX_LEN, on_filtered=None) -> str:
    """Devuelve el texto limpio. `on_filtered(original, limpio)` se llama si algún patrón actuó (para la bitácora)."""
    if text is None:
        return ""
    original = str(text)
    clean = _strip_controls(original)
    hit = False
    for rx in _RX:
        clean, n = rx.subn(FILTERED, clean)
        hit = hit or n > 0
    if len(clean) > max_len:
        clean = clean[: max_len - 1].rstrip() + "…"
    if hit and on_filtered is not None:
        on_filtered(original[:300], clean)
    return clean
