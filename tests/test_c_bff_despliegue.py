"""C1 punto de entrada · C2 degradación · revisión de render.yaml (A1/A3/A4/B1)."""

import pathlib
import re

import httpx
import pytest
import yaml

import bff_lector.main as bff
import catalogo_service.main as catalogo
from tests.helpers import BIBLIOTECARIO, asgi, auth, caido, codigo_nuevo, libro_de_prueba, token, usuario

RAIZ = pathlib.Path(__file__).resolve().parent.parent


async def _get(ruta: str, t: str | None = None) -> httpx.Response:
    async with asgi(bff.app) as c:
        return await c.get(ruta, headers=auth(t or token()))


async def _prestar(sub: str, codigo: str) -> httpx.Response:
    async with asgi(bff.app) as c:
        return await c.post(
            "/v1/lector/prestamos", json={"codigo_libro": codigo, "dias": 7}, headers=auth(token(sub=sub))
        )


# ---------------------------------------------------------------- C1/C2: BFF
async def test_inicio_completo_agrega_las_dos_fuentes():
    yo = usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=2)
    assert (await _prestar(yo, codigo)).status_code == 201
    r = await _get("/v1/lector/inicio", token(sub=yo))
    cuerpo = r.json()
    assert r.status_code == 200 and cuerpo["degradado"] is False and "X-Degradado" not in r.headers
    assert any(lb["codigo"] == "SL-001" for lb in cuerpo["libros"])
    assert [p["codigo_libro"] for p in cuerpo["mis_prestamos"]] == [codigo]


async def test_cae_prestamos_inicio_responde_200_degradado_y_declarado(monkeypatch):
    monkeypatch.setattr(bff, "http_prestamos", caido())
    r = await _get("/v1/lector/inicio")
    assert r.status_code == 200 and r.headers["X-Degradado"] == "prestamos"
    cuerpo = r.json()
    assert cuerpo["degradado"] is True and cuerpo["mis_prestamos"] is None  # null, no inventado
    assert len(cuerpo["libros"]) >= 8


async def test_cae_catalogo_inicio_responde_503(monkeypatch):
    monkeypatch.setattr(bff, "http_catalogo", caido())
    r = await _get("/v1/lector/inicio")
    assert r.status_code == 503 and "Retry-After" in r.headers


async def test_mis_prestamos_sin_catalogo_no_inventa_titulos(monkeypatch):
    yo = usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)
    assert (await _prestar(yo, codigo)).status_code == 201
    monkeypatch.setattr(bff, "http_catalogo", caido())
    r = await _get("/v1/lector/prestamos", token(sub=yo))
    assert r.status_code == 200 and r.headers["X-Degradado"] == "catalogo"
    [p] = r.json()["prestamos"]
    assert p["codigo_libro"] == codigo and p["titulo"] is None


async def test_un_post_no_se_reintenta(monkeypatch):
    llamadas = {"n": 0}

    def responde_503(_: httpx.Request) -> httpx.Response:
        llamadas["n"] += 1
        return httpx.Response(503, json={"detail": "despertando"})

    monkeypatch.setattr(bff, "http_prestamos",
                        httpx.AsyncClient(transport=httpx.MockTransport(responde_503), base_url="http://x"))
    r = await _prestar(usuario(), "SL-001")
    assert r.status_code == 503 and llamadas["n"] == 1


async def test_bff_propaga_404_409_422_del_core():
    yo = usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)
    assert (await _prestar(yo, "SL-999999")).status_code == 404
    assert (await _prestar(yo, codigo)).status_code == 201
    assert (await _prestar(yo, codigo)).status_code == 409
    async with asgi(bff.app) as c:
        r = await c.post("/v1/lector/prestamos", json={"codigo_libro": "X", "dias": 0},
                         headers=auth(token(sub=yo)))
    assert r.status_code == 422


async def test_bibliotecario_administra_el_catalogo_solo_por_el_bff():
    codigo = codigo_nuevo()
    libro = {"codigo": codigo, "titulo": "Por el BFF", "autor": "Alguien", "anio": 2025,
             "categoria": "novela", "ejemplares": 1}
    admin = auth(token(sub="carla", scope=BIBLIOTECARIO))
    async with asgi(bff.app) as c:
        assert (await c.post("/v1/biblioteca/libros", json=libro, headers=auth(token()))).status_code == 403
        assert (await c.post("/v1/biblioteca/libros", json=libro, headers=admin)).status_code == 201
        r = await c.patch(f"/v1/biblioteca/libros/{codigo}", json={"ejemplares": 4}, headers=admin)
        assert r.status_code == 200 and r.json()["ejemplares"] == 4
        assert (await c.delete(f"/v1/biblioteca/libros/{codigo}", headers=admin)).status_code == 204


async def test_ruta_v0_declara_deprecation_y_sunset():
    r = await _get("/v0/lector/inicio")
    assert r.status_code == 200 and re.fullmatch(r"@\d+", r.headers["Deprecation"])
    assert r.headers["Sunset"].endswith("GMT") and 'rel="successor-version"' in r.headers["Link"]


# ---------------------------------------------------------------- render.yaml (despliegue como código)
@pytest.fixture(scope="module")
def render() -> dict:
    return {s["name"]: s for s in yaml.safe_load((RAIZ / "render.yaml").read_text(encoding="utf-8"))["services"]}


def _vars(servicio: dict) -> dict[str, dict]:
    return {v["key"]: v for v in servicio["envVars"]}


def test_render_tres_servicios_gratuitos_con_health_check(render):
    assert set(render) == {"servilibros-catalogo", "servilibros-prestamos", "servilibros-bff"}
    for s in render.values():
        assert s["plan"] == "free" and s["healthCheckPath"] == "/health/ready"
        assert "$PORT" in s["startCommand"]


def test_render_sin_secretos_y_una_base_por_servicio(render):
    secretos = {"SL_CATALOGO_DATABASE_URL", "SL_PRESTAMOS_DATABASE_URL", "SL_JWT_CLAVE_PUBLICA"}
    for s in render.values():
        for k, v in _vars(s).items():
            if k in secretos:
                assert v.get("sync") is False and "value" not in v, k  # se pide en el panel
    assert "SL_PRESTAMOS_DATABASE_URL" not in _vars(render["servilibros-catalogo"])
    assert "SL_CATALOGO_DATABASE_URL" not in _vars(render["servilibros-prestamos"])
    assert not any("DATABASE_URL" in k for k in _vars(render["servilibros-bff"]))
    texto = (RAIZ / "render.yaml").read_text(encoding="utf-8")
    assert "postgresql://" not in texto and "BEGIN" not in texto
