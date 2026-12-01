"""WP-21: la tabla de rutas de docs/API.md coincide con app.openapi() (falla si falta o sobra una ruta)."""
import re
from pathlib import Path

from tests.test_api import api  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
ROW = re.compile(r"^\|\s*(GET|POST|PUT|DELETE|PATCH|WS)\s*\|\s*`([^`]+)`\s*\|", re.M)


def documented():
    return {(m, p) for m, p in ROW.findall((ROOT / "docs" / "API.md").read_text(encoding="utf-8"))}


def test_every_route_is_documented_and_every_documented_route_exists(api):
    c, _, _ = api
    actual = {(m.upper(), p) for p, v in c.app.openapi()["paths"].items() for m in v}
    actual |= {("WS", r.path) for r in c.app.routes if type(r).__name__ == "APIWebSocketRoute"}
    doc = documented()
    assert actual - doc == set(), f"rutas sin documentar en docs/API.md: {sorted(actual - doc)}"
    assert doc - actual == set(), f"rutas documentadas que no existen: {sorted(doc - actual)}"


def test_authenticated_routes_declare_their_errors(api):
    c, _, _ = api
    spec = c.app.openapi()
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            if path == "/api/health":
                continue
            assert {"401", "429"} <= set(op["responses"]), (method, path)
    assert "ErrorOut" in spec["components"]["schemas"]
    assert "503" in spec["paths"]["/api/candles"]["get"]["responses"]
