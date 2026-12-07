"""D2 / B2 / B4 — Pruebas que SOLO tienen sentido contra PostgreSQL real.

Se saltan con SQLite. Corren cuando SL_CATALOGO_DATABASE_URL y SL_PRESTAMOS_DATABASE_URL
apuntan a PostgreSQL (GitHub Actions lo hace en cada push con un postgres:17).
"""

from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import catalogo_service.main as catalogo
import prestamos_service.main as prestamos
from catalogo_service.modelo import Libro
from prestamos_service.modelo import Prestamo, ahora
from tests.helpers import asgi, auth, codigo_nuevo, libro_de_prueba, token, usuario

solo_postgresql = pytest.mark.skipif(
    catalogo.db.motor_nombre != "postgresql", reason="requiere PostgreSQL real"
)


@solo_postgresql
async def test_esquema_real_con_indice_unico_parcial_y_checks():
    async with prestamos.db.engine.connect() as c:
        indices = (await c.execute(text(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'prestamos'"
        ))).all()
        checks = (await c.execute(text(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'prestamos'::regclass AND contype = 'c'"
        ))).scalars().all()
    parcial = {n: d for n, d in indices}["ux_prestamos_activo_por_lector_y_libro"]
    assert "UNIQUE" in parcial and "WHERE" in parcial and "ACTIVO" in parcial
    assert {"ck_prestamos_estado", "ck_prestamos_dias", "ck_prestamos_vence_despues"} <= set(checks)


@solo_postgresql
async def test_la_base_rechaza_datos_imposibles():
    async with catalogo.db.fabrica() as s:
        s.add(Libro(codigo=codigo_nuevo(), titulo="x", autor="y", anio=2020, categoria="prueba", ejemplares=-5))
        with pytest.raises(IntegrityError):
            await s.commit()


@solo_postgresql
async def test_indice_parcial_impide_dos_prestamos_activos_del_mismo_libro():
    yo, momento = usuario(), ahora()
    async with prestamos.db.fabrica() as s:
        for _ in range(2):
            s.add(Prestamo(dueno=yo, codigo_libro="SL-001", dias=1, estado="ACTIVO",
                           creado=momento, vence=momento + timedelta(days=1)))
        with pytest.raises(IntegrityError):
            await s.commit()


@solo_postgresql
async def test_fechas_con_zona_horaria_en_postgresql():
    yo = usuario()
    codigo = await libro_de_prueba(catalogo.app, ejemplares=1)
    async with asgi(prestamos.app) as c:
        p = (await c.post("/v1/prestamos", json={"codigo_libro": codigo, "dias": 2},
                          headers=auth(token(sub=yo)))).json()
    async with prestamos.db.fabrica() as s:
        fila = await s.get(Prestamo, p["id"])
    assert fila is not None and fila.creado.tzinfo is not None  # TIMESTAMPTZ
    assert fila.vence - fila.creado == timedelta(days=2)
