"""Servicio CORE «préstamos»: quién tiene qué libro. Base PostgreSQL propia. JWT.

Anti-BOLA (OWASP API1:2023):
- El dueño de un préstamo SIEMPRE sale del token (`yo.sub`), nunca del cuerpo.
- Todas las consultas filtran por dueño: un préstamo ajeno responde 404 (no 403),
  así no se confirma ni que ese id existe.

Dependencia: catálogo, POR SU API (nunca por su base). Préstamos NO reintenta: la
única capa con retry es el BFF. Sí tiene su propio breaker y su propio pool.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
from fastapi import Depends, HTTPException, Path, Security
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nucleo.app_base import crear_app
from nucleo.bd import BaseDatos
from nucleo.resiliencia import Breaker, CircuitoAbierto, cliente_http
from nucleo.seguridad import Identidad, identidad_actual
from nucleo.telemetria import cabeceras_de_traza, instrumentar_cliente
from prestamos_service.config import ajustes
from prestamos_service.modelo import ACTIVO, DEVUELTO, Base, Prestamo, ahora

cfg = ajustes()
db = BaseDatos(
    cfg.prestamos_database_url.get_secret_value(),
    Base.metadata,
    cfg.bd_timeout_conexion_s,
    cfg.bd_pool_tamano,
    cfg.bd_pool_extra,
    cfg.bd_pool_reciclar_s,
)


class NuevoPrestamo(BaseModel):
    # extra="forbid": si alguien manda {"dueno": "otra-persona"} recibe 422.
    model_config = ConfigDict(extra="forbid")
    codigo_libro: str = Field(pattern=r"^SL-\d{3,6}$")
    dias: int = Field(ge=1, le=60)  # cota de esquema; la regla real es cfg.dias_maximos


class PrestamoOut(BaseModel):
    """Lo que se devuelve. No incluye `dueno`: el cliente no lo necesita (API3:2023)."""

    id: int
    codigo_libro: str
    dias: int
    estado: str
    creado: datetime
    vence: datetime
    devuelto: datetime | None = None


def salida(p: Prestamo) -> PrestamoOut:
    return PrestamoOut(
        id=p.id, codigo_libro=p.codigo_libro, dias=p.dias, estado=p.estado,
        creado=p.creado, vence=p.vence, devuelto=p.devuelto,
    )


async def preparar() -> None:
    await db.crear_esquema()


async def sonda_bd() -> bool:
    return await db.sonda()


async def cerrar() -> None:
    await http_catalogo.aclose()
    await db.cerrar()


app = crear_app(
    servicio="prestamos",
    version="2.0.0",
    cfg=cfg,
    sondas_propias={"bd_prestamos": sonda_bd},  # SOLO su base; catálogo NO
    al_arrancar=preparar,
    al_apagar=cerrar,
)

http_catalogo = cliente_http(
    cfg.url_catalogo, cfg.catalogo_conexion_ms, cfg.catalogo_lectura_ms, cfg.catalogo_max_conexiones
)
instrumentar_cliente(http_catalogo, app.state.trazas)
br_catalogo = Breaker(
    "catalogo",
    umbral=cfg.breaker_umbral,
    minimo=cfg.breaker_minimo,
    ventana_s=cfg.breaker_ventana_s,
    reposo_s=cfg.breaker_reposo_s,
    pruebas=cfg.breaker_pruebas,
)


async def ejemplares_de(codigo: str) -> int:
    """Pregunta a catálogo (por su API) cuántos ejemplares tiene el libro."""

    async def una_vez() -> dict:
        r = await http_catalogo.get(f"/v1/catalogo/libros/{codigo}", headers=cabeceras_de_traza())
        r.raise_for_status()
        return r.json()

    try:
        libro = await br_catalogo.llamar(una_vez)  # breaker, SIN retry
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(404, "El libro no existe en el catálogo") from None
        raise HTTPException(503, "Catálogo no disponible", headers={"Retry-After": "30"}) from None
    except (CircuitoAbierto, httpx.HTTPError):
        # No se inventa la disponibilidad: sin catálogo no se presta (consistencia > disponibilidad).
        raise HTTPException(503, "Catálogo no disponible", headers={"Retry-After": "30"}) from None
    return int(libro["ejemplares"])


async def _contar(s: AsyncSession, *condiciones: object) -> int:
    return int(await s.scalar(select(func.count()).select_from(Prestamo).where(*condiciones)) or 0)


@app.post("/v1/prestamos", status_code=201)
async def crear(
    p: NuevoPrestamo,
    yo: Identidad = Security(identidad_actual, scopes=["prestamos:escribir"]),
    s: AsyncSession = Depends(db.sesion),
) -> PrestamoOut:
    if p.dias > cfg.dias_maximos:
        raise HTTPException(422, f"El plazo máximo es de {cfg.dias_maximos} días")
    total = await ejemplares_de(p.codigo_libro)  # fuera de la transacción: no bloquea la base
    if db.motor_nombre == "postgresql":
        # Serializa las altas del MISMO libro: dos lectores no se llevan el último ejemplar.
        await s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:c))"), {"c": p.codigo_libro})
    if await _contar(s, Prestamo.dueno == yo.sub, Prestamo.estado == ACTIVO) >= cfg.max_prestamos_activos:
        raise HTTPException(409, f"Ya tiene {cfg.max_prestamos_activos} préstamos activos")
    if await _contar(s, Prestamo.dueno == yo.sub, Prestamo.codigo_libro == p.codigo_libro,
                     Prestamo.estado == ACTIVO):
        raise HTTPException(409, "Ya tiene prestado este libro")
    # Disponibles = ejemplares (dato de catálogo) - préstamos activos (dato propio).
    if await _contar(s, Prestamo.codigo_libro == p.codigo_libro, Prestamo.estado == ACTIVO) >= total:
        raise HTTPException(409, "No hay ejemplares disponibles de este libro")
    momento = ahora()
    fila = Prestamo(
        dueno=yo.sub,  # el dueño sale del TOKEN
        codigo_libro=p.codigo_libro, dias=p.dias, estado=ACTIVO,
        creado=momento, vence=momento + timedelta(days=p.dias),
    )
    s.add(fila)
    try:
        await s.commit()
    except IntegrityError:  # el índice único parcial ganó una carrera
        await s.rollback()
        raise HTTPException(409, "Ya tiene prestado este libro") from None
    return salida(fila)


@app.get("/v1/prestamos/mios")
async def mios(
    yo: Identidad = Security(identidad_actual, scopes=["prestamos:leer"]),
    s: AsyncSession = Depends(db.sesion),
) -> list[PrestamoOut]:
    filas = await s.scalars(
        select(Prestamo).where(Prestamo.dueno == yo.sub).order_by(Prestamo.id.desc()).limit(100)
    )
    return [salida(x) for x in filas]


async def _propio(s: AsyncSession, prestamo_id: int, sub: str) -> Prestamo:
    p = await s.scalar(select(Prestamo).where(Prestamo.id == prestamo_id, Prestamo.dueno == sub))
    if p is None:  # no existe o no es suyo: misma respuesta (anti-BOLA)
        raise HTTPException(404, "Préstamo no encontrado")
    return p


@app.get("/v1/prestamos/{prestamo_id}")
async def obtener(
    prestamo_id: int = Path(ge=1),
    yo: Identidad = Security(identidad_actual, scopes=["prestamos:leer"]),
    s: AsyncSession = Depends(db.sesion),
) -> PrestamoOut:
    return salida(await _propio(s, prestamo_id, yo.sub))


@app.post("/v1/prestamos/{prestamo_id}/devolucion")
async def devolver(
    prestamo_id: int = Path(ge=1),
    yo: Identidad = Security(identidad_actual, scopes=["prestamos:escribir"]),
    s: AsyncSession = Depends(db.sesion),
) -> PrestamoOut:
    p = await _propio(s, prestamo_id, yo.sub)
    if p.estado == DEVUELTO:
        raise HTTPException(409, "El préstamo ya fue devuelto")
    p.estado = DEVUELTO
    p.devuelto = ahora()
    await s.commit()
    return salida(p)
