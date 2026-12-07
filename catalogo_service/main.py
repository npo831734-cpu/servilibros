"""Servicio CORE «catálogo»: qué libros tiene ServiLibros y cuántos ejemplares de cada uno.

- Base PostgreSQL PROPIA (proyecto de Neon servilibros-catalogo).
- Lectura pública: el catálogo no es dato de ningún usuario.
- Alta, cambio y baja de libros solo para bibliotecarios (scope catalogo:admin).
- CRUD completo con 404 / 409 / 422.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Query, Response, Security
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalogo_service.config import ajustes
from catalogo_service.modelo import SEMILLA, Base, Libro
from nucleo.app_base import crear_app
from nucleo.bd import BaseDatos
from nucleo.seguridad import Identidad, identidad_actual

cfg = ajustes()  # si falta una variable obligatoria, el servicio no arranca aquí
db = BaseDatos(
    cfg.catalogo_database_url.get_secret_value(),
    Base.metadata,
    cfg.bd_timeout_conexion_s,
    cfg.bd_pool_tamano,
    cfg.bd_pool_extra,
    cfg.bd_pool_reciclar_s,
)

PATRON_CODIGO = r"^SL-\d{3,6}$"
PATRON_CATEGORIA = r"^[a-z]{3,20}$"


class LibroIn(BaseModel):
    model_config = ConfigDict(extra="forbid")  # campos de más -> 422 (mass assignment)
    codigo: str = Field(pattern=PATRON_CODIGO)
    titulo: str = Field(min_length=1, max_length=200)
    autor: str = Field(min_length=1, max_length=120)
    anio: int = Field(ge=1450, le=2100)
    categoria: str = Field(pattern=PATRON_CATEGORIA)
    ejemplares: int = Field(ge=0, le=500)


class LibroCambios(BaseModel):
    """PATCH: solo los campos que cambian. El código (PK) no se puede cambiar."""

    model_config = ConfigDict(extra="forbid")
    titulo: str | None = Field(None, min_length=1, max_length=200)
    autor: str | None = Field(None, min_length=1, max_length=120)
    anio: int | None = Field(None, ge=1450, le=2100)
    categoria: str | None = Field(None, pattern=PATRON_CATEGORIA)
    ejemplares: int | None = Field(None, ge=0, le=500)

    @model_validator(mode="after")
    def _al_menos_un_campo(self) -> "LibroCambios":
        if not self.model_dump(exclude_none=True):
            raise ValueError("Envíe al menos un campo para cambiar")
        return self


class LibroOut(BaseModel):
    codigo: str
    titulo: str
    autor: str
    anio: int
    categoria: str
    ejemplares: int


def salida(x: Libro) -> LibroOut:
    return LibroOut(
        codigo=x.codigo, titulo=x.titulo, autor=x.autor,
        anio=x.anio, categoria=x.categoria, ejemplares=x.ejemplares,
    )


async def preparar() -> None:
    """Esquema reproducible + siembra idempotente (un redespliegue no duplica nada)."""
    await db.crear_esquema()
    async with db.fabrica() as s:
        for codigo, titulo, autor, anio, categoria, ejemplares in SEMILLA:
            if await s.get(Libro, codigo) is None:
                s.add(Libro(codigo=codigo, titulo=titulo, autor=autor, anio=anio,
                            categoria=categoria, ejemplares=ejemplares))
        await s.commit()


async def sonda_bd() -> bool:
    if not db.esquema_listo:  # la base estaba dormida al arrancar: se completa ahora
        await preparar()
    return await db.sonda()


async def cerrar() -> None:
    await db.cerrar()


app = crear_app(
    servicio="catalogo",
    version="2.0.0",
    cfg=cfg,
    sondas_propias={"bd_catalogo": sonda_bd},  # SOLO su propia base
    al_arrancar=preparar,
    al_apagar=cerrar,
)


@app.get("/v1/catalogo/libros")
async def listar(
    categoria: str | None = Query(None, pattern=PATRON_CATEGORIA),
    q: str | None = Query(None, min_length=2, max_length=60),
    limite: int = Query(50, ge=1, le=100),  # OWASP API4: respuesta acotada
    s: AsyncSession = Depends(db.sesion),
) -> list[LibroOut]:
    consulta = select(Libro)
    if categoria:
        consulta = consulta.where(Libro.categoria == categoria)
    if q:  # parámetros ligados: nunca se concatena la entrada del usuario
        patron = f"%{q.lower()}%"
        consulta = consulta.where(
            or_(func.lower(Libro.titulo).like(patron), func.lower(Libro.autor).like(patron))
        )
    filas = await s.scalars(consulta.order_by(Libro.codigo).limit(limite))
    return [salida(x) for x in filas]


@app.get("/v1/catalogo/libros/{codigo}")
async def obtener(codigo: str, s: AsyncSession = Depends(db.sesion)) -> LibroOut:
    x = await s.get(Libro, codigo)
    if x is None:
        raise HTTPException(404, "Libro no encontrado")
    return salida(x)


@app.post("/v1/catalogo/libros", status_code=201)
async def crear(
    nuevo: LibroIn,
    _: Identidad = Security(identidad_actual, scopes=["catalogo:admin"]),
    s: AsyncSession = Depends(db.sesion),
) -> LibroOut:
    if await s.get(Libro, nuevo.codigo) is not None:
        raise HTTPException(409, "Ya existe un libro con ese código")
    x = Libro(**nuevo.model_dump())
    s.add(x)
    await s.commit()
    return salida(x)


@app.patch("/v1/catalogo/libros/{codigo}")
async def actualizar(
    codigo: str,
    cambios: LibroCambios,
    _: Identidad = Security(identidad_actual, scopes=["catalogo:admin"]),
    s: AsyncSession = Depends(db.sesion),
) -> LibroOut:
    x = await s.get(Libro, codigo)
    if x is None:
        raise HTTPException(404, "Libro no encontrado")
    datos: dict[str, Any] = cambios.model_dump(exclude_none=True)
    for campo, valor in datos.items():
        setattr(x, campo, valor)
    await s.commit()
    return salida(x)


@app.delete("/v1/catalogo/libros/{codigo}", status_code=204)
async def eliminar(
    codigo: str,
    _: Identidad = Security(identidad_actual, scopes=["catalogo:admin"]),
    s: AsyncSession = Depends(db.sesion),
) -> Response:
    x = await s.get(Libro, codigo)
    if x is None:
        raise HTTPException(404, "Libro no encontrado")
    await s.delete(x)
    await s.commit()
    return Response(status_code=204)
