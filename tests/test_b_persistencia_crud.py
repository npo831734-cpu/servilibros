"""B2 modelo reproducible · B3 CRUD con 404/409/422 · A2 persistencia tras "redespliegue"."""

import catalogo_service.main as catalogo
import prestamos_service.main as prestamos
from catalogo_service.modelo import Base as BaseCatalogo
from nucleo.bd import BaseDatos
from tests.helpers import BIBLIOTECARIO, asgi, auth, codigo_nuevo, libro_de_prueba, token, usuario

ADMIN = auth(token(sub="bibliotecaria", scope=BIBLIOTECARIO))


def _libro(codigo: str, ejemplares: int = 2) -> dict:
    return {"codigo": codigo, "titulo": "Libro de prueba", "autor": "Autora", "anio": 2024,
            "categoria": "prueba", "ejemplares": ejemplares}


async def test_semilla_cargada_una_sola_vez():
    await catalogo.preparar()  # un "redespliegue" más: no debe duplicar
    async with asgi(catalogo.app) as c:
        libros = (await c.get("/v1/catalogo/libros", params={"limite": 100})).json()
    codigos = [x["codigo"] for x in libros]
    assert {"SL-001", "SL-008"} <= set(codigos) and len(codigos) == len(set(codigos))


async def test_crud_de_libros_con_codigos_de_dominio():
    codigo = codigo_nuevo()
    async with asgi(catalogo.app) as c:
        assert (await c.post("/v1/catalogo/libros", json=_libro(codigo), headers=ADMIN)).status_code == 201
        assert (await c.post("/v1/catalogo/libros", json=_libro(codigo), headers=ADMIN)).status_code == 409
        assert (await c.get(f"/v1/catalogo/libros/{codigo}")).json()["ejemplares"] == 2
        r = await c.patch(f"/v1/catalogo/libros/{codigo}", json={"ejemplares": 5}, headers=ADMIN)
        assert r.status_code == 200 and r.json()["ejemplares"] == 5
        assert (await c.delete(f"/v1/catalogo/libros/{codigo}", headers=ADMIN)).status_code == 204
        assert (await c.get(f"/v1/catalogo/libros/{codigo}")).status_code == 404
        assert (await c.delete(f"/v1/catalogo/libros/{codigo}", headers=ADMIN)).status_code == 404


async def test_cuerpos_invalidos_responden_422():
    async with asgi(catalogo.app) as c:
        malos = [
            _libro("XX-1"),  # código fuera del patrón
            _libro(codigo_nuevo(), ejemplares=-1),  # negativo
            {**_libro(codigo_nuevo()), "inventado": 1},  # campo de más
        ]
        for cuerpo in malos:
            assert (await c.post("/v1/catalogo/libros", json=cuerpo, headers=ADMIN)).status_code == 422
        r = await c.patch("/v1/catalogo/libros/SL-001", json={}, headers=ADMIN)  # PATCH vacío
        assert r.status_code == 422


async def test_busqueda_por_texto_y_categoria():
    async with asgi(catalogo.app) as c:
        r = await c.get("/v1/catalogo/libros", params={"q": "márquez"})
        assert [x["codigo"] for x in r.json()] == ["SL-001"]
        r = await c.get("/v1/catalogo/libros", params={"categoria": "tecnologia"})
        assert {"SL-006", "SL-007", "SL-008"} <= {x["codigo"] for x in r.json()}


async def test_los_datos_sobreviven_a_un_redespliegue():
    # Un motor NUEVO contra la misma base (como un servicio recién desplegado): el dato sigue.
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)
    nuevo = BaseDatos(catalogo.cfg.catalogo_database_url.get_secret_value(), BaseCatalogo.metadata, 30, 1, 0, 240)
    try:
        from catalogo_service.modelo import Libro

        async with nuevo.fabrica() as s:
            assert (await s.get(Libro, codigo)) is not None
    finally:
        await nuevo.cerrar()


async def test_prestamo_y_devolucion_persisten():
    yo = usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)
    async with asgi(prestamos.app) as c:
        r = await c.post("/v1/prestamos", json={"codigo_libro": codigo, "dias": 5}, headers=auth(token(sub=yo)))
        assert r.status_code == 201, r.text
        p = r.json()
        assert p["estado"] == "ACTIVO" and "dueno" not in p  # no se expone el dueño
        r = await c.post(f"/v1/prestamos/{p['id']}/devolucion", headers=auth(token(sub=yo)))
        assert r.status_code == 200 and r.json()["estado"] == "DEVUELTO" and r.json()["devuelto"]
        r = await c.post(f"/v1/prestamos/{p['id']}/devolucion", headers=auth(token(sub=yo)))
        assert r.status_code == 409  # ya devuelto


async def test_reglas_de_negocio_409_y_404():
    yo, otro = usuario(), usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)

    async def prestar(sub: str, cod: str):
        async with asgi(prestamos.app) as c:
            return await c.post("/v1/prestamos", json={"codigo_libro": cod, "dias": 3}, headers=auth(token(sub=sub)))

    assert (await prestar(yo, codigo)).status_code == 201
    assert (await prestar(yo, codigo)).status_code == 409  # ya lo tiene
    r = await prestar(otro, codigo)
    assert r.status_code == 409 and "ejemplares" in r.json()["detail"]  # sin ejemplares
    assert (await prestar(otro, "SL-999999")).status_code == 404  # el libro no existe
    for _ in range(2):  # completa 3 activos
        assert (await prestar(yo, await libro_de_prueba(catalogo.app, 1))).status_code == 201
    assert (await prestar(yo, await libro_de_prueba(catalogo.app, 1))).status_code == 409  # máximo


async def test_plazo_mayor_al_permitido_422():
    async with asgi(prestamos.app) as c:
        r = await c.post("/v1/prestamos", json={"codigo_libro": "SL-001", "dias": 30},
                         headers=auth(token(sub=usuario())))
    assert r.status_code == 422
