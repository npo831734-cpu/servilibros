"""C3 seguridad en producción: JWT completo, scopes 401/403, anti-BOLA 404.

Los tokens se validan con la clave pública que llega por SL_JWT_CLAVE_PUBLICA,
exactamente como en Render (sin atajos de prueba).
"""

import time

import jwt
import pytest

import catalogo_service.main as catalogo
import prestamos_service.main as prestamos
from tests.helpers import AUD, ISS, OTRA, asgi, auth, libro_de_prueba, token, usuario


async def _crear(sub: str, codigo: str, dias: int = 7):
    async with asgi(prestamos.app) as c:
        return await c.post("/v1/prestamos", json={"codigo_libro": codigo, "dias": dias},
                            headers=auth(token(sub=sub)))


async def test_sin_token_401():
    async with asgi(prestamos.app) as c:
        r = await c.get("/v1/prestamos/mios")
    assert r.status_code == 401 and r.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "t",
    [
        token(aud="otra-api"),
        token(iss="https://malo.example/realm"),
        token(exp_en=-3600),
        token(nbf_en=600),
        token(clave=OTRA),
        token(kid="kid-inventado"),
        token(kid=None),
        token(clave="secreto-compartido-de-32-bytes!!", alg="HS256"),
    ],
    ids=["otra_audiencia", "otro_emisor", "vencido", "nbf_futuro", "otra_firma",
         "kid_desconocido", "sin_kid", "hs256"],
)
async def test_tokens_invalidos_reciben_401(t):
    async with asgi(prestamos.app) as c:
        assert (await c.get("/v1/prestamos/mios", headers=auth(t))).status_code == 401


async def test_alg_none_rechazado():
    ahora = int(time.time())
    t = jwt.encode(
        {"sub": "x", "aud": AUD, "iss": ISS, "iat": ahora, "nbf": ahora, "exp": ahora + 300,
         "scope": "prestamos:leer"},
        None,
        algorithm="none",
    )
    async with asgi(prestamos.app) as c:
        assert (await c.get("/v1/prestamos/mios", headers=auth(t))).status_code == 401


async def test_scope_insuficiente_403():
    async with asgi(prestamos.app) as c:
        r = await c.post("/v1/prestamos", json={"codigo_libro": "SL-001", "dias": 1},
                         headers=auth(token(sub=usuario(), scope="prestamos:leer")))
    assert r.status_code == 403


async def test_lector_no_administra_el_catalogo_403():
    async with asgi(catalogo.app) as c:
        assert (await c.delete("/v1/catalogo/libros/SL-001")).status_code == 401
        assert (await c.delete("/v1/catalogo/libros/SL-001", headers=auth(token()))).status_code == 403


async def test_bola_el_usuario_b_recibe_404_sobre_el_prestamo_de_a():
    a, b = usuario(), usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=2)
    pid = (await _crear(a, codigo)).json()["id"]
    async with asgi(prestamos.app) as c:
        assert (await c.get(f"/v1/prestamos/{pid}", headers=auth(token(sub=a)))).status_code == 200
        assert (await c.get(f"/v1/prestamos/{pid}", headers=auth(token(sub=b)))).status_code == 404
        assert (await c.post(f"/v1/prestamos/{pid}/devolucion", headers=auth(token(sub=b)))).status_code == 404
        mios_b = (await c.get("/v1/prestamos/mios", headers=auth(token(sub=b)))).json()
    assert pid not in [p["id"] for p in mios_b]


async def test_el_dueno_no_se_acepta_en_el_cuerpo():
    async with asgi(prestamos.app) as c:
        r = await c.post("/v1/prestamos", json={"codigo_libro": "SL-001", "dias": 1, "dueno": "beto"},
                         headers=auth(token(sub=usuario())))
    assert r.status_code == 422


async def test_devolucion_libera_el_ejemplar():
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)
    a = usuario()
    pid = (await _crear(a, codigo)).json()["id"]
    assert (await _crear(usuario(), codigo)).status_code == 409
    async with asgi(prestamos.app) as c:
        assert (await c.post(f"/v1/prestamos/{pid}/devolucion", headers=auth(token(sub=a)))).status_code == 200
    assert (await _crear(usuario(), codigo)).status_code == 201
