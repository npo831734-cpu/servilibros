"""Servicio COMPUESTO «bff-lector»: la API a la medida de la app móvil del lector.

Agrega catálogo y préstamos EN PARALELO (asyncio.gather) y declara la degradación.
Cada vista decide qué fuente es crítica según lo que el lector necesita ver:

| Vista                      | Fuente CRÍTICA (si cae -> 503) | Fuente OPCIONAL (si cae -> 200 degradado) |
|----------------------------|--------------------------------|--------------------------------------------|
| GET /v1/lector/inicio      | catálogo                       | préstamos  (la lista "mis préstamos")      |
| GET /v1/lector/prestamos   | préstamos                      | catálogo   (solo los títulos)              |

Resiliencia: un pool y un breaker por dependencia; breaker( retry( llamada ) );
este es el ÚNICO lugar del sistema que reintenta, y solo en lecturas (GET idempotentes).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from datetime import UTC
from email.utils import format_datetime
from typing import Any

import httpx
from fastapi import Body, HTTPException, Path, Query, Request, Response, Security
from pydantic import BaseModel, ConfigDict, Field

from bff_lector.config import ajustes
from nucleo.app_base import crear_app
from nucleo.resiliencia import (
    FALLOS_DE_DEPENDENCIA,
    Breaker,
    NoDisponible,
    cliente_http,
    con_fallback,
    con_reintento,
)
from nucleo.seguridad import Identidad, identidad_actual
from nucleo.telemetria import cabeceras_de_traza, instrumentar_cliente

log = logging.getLogger("servilibros.bff")
cfg = ajustes()
PRESUPUESTO_S = cfg.presupuesto_total_ms / 1000


async def pools_abiertos() -> bool:
    # El BFF no tiene base propia: su único recurso propio son sus pools HTTP.
    # Su readiness NO pregunta a catálogo ni a préstamos.
    return not (http_catalogo.is_closed or http_prestamos.is_closed)


async def cerrar() -> None:
    await http_catalogo.aclose()
    await http_prestamos.aclose()


app = crear_app(
    servicio="bff-lector",
    version="2.0.0",
    cfg=cfg,
    sondas_propias={"pools_http": pools_abiertos},
    al_apagar=cerrar,
)

# ---------------------------------------------------------------- un pool + un breaker por dependencia
http_catalogo = cliente_http(
    cfg.url_catalogo, cfg.catalogo_conexion_ms, cfg.catalogo_lectura_ms, cfg.catalogo_max_conexiones
)
http_prestamos = cliente_http(
    cfg.url_prestamos, cfg.prestamos_conexion_ms, cfg.prestamos_lectura_ms, cfg.prestamos_max_conexiones
)
instrumentar_cliente(http_catalogo, app.state.trazas)
instrumentar_cliente(http_prestamos, app.state.trazas)
# Las escrituras esperan más: préstamos a su vez consulta a catálogo (ver presupuesto).
TIMEOUT_ESCRITURA = httpx.Timeout(
    connect=cfg.prestamos_conexion_ms / 1000,
    read=cfg.presupuesto_prestamos_ms / 1000,
    write=cfg.prestamos_lectura_ms / 1000,
    pool=cfg.prestamos_conexion_ms / 1000,
)


def _nuevo_breaker(nombre: str) -> Breaker:
    return Breaker(
        nombre,
        umbral=cfg.breaker_umbral,
        minimo=cfg.breaker_minimo,
        ventana_s=cfg.breaker_ventana_s,
        reposo_s=cfg.breaker_reposo_s,
        pruebas=cfg.breaker_pruebas,
    )


br_catalogo = _nuevo_breaker("catalogo")
br_prestamos = _nuevo_breaker("prestamos")


# ---------------------------------------------------------------- utilidades
def _relevo(request: Request) -> dict[str, str]:
    """Token relay (el core vuelve a validar: confianza cero) + traceparent W3C."""
    cab: dict[str, str] = {}
    if "authorization" in request.headers:
        cab["authorization"] = request.headers["authorization"]
    return cabeceras_de_traza(cab)


async def _leer(
    cli: httpx.AsyncClient, br: Breaker, ruta: str, cab: dict[str, str], params: dict | None = None
) -> Any:
    """GET idempotente con breaker( retry( llamada ) ), acotado por el presupuesto total."""

    async def una_vez() -> Any:
        r = await cli.get(ruta, headers=cab, params=params)
        r.raise_for_status()
        return r.json()

    llamada = br.llamar(
        lambda: con_reintento(
            una_vez, cfg.retry_intentos, cfg.retry_base_ms / 1000, cfg.retry_tope_ms / 1000
        )
    )
    return await asyncio.wait_for(llamada, PRESUPUESTO_S)


async def _escribir(ruta: str, cab: dict[str, str], cuerpo: dict | None = None) -> Any:
    """POST a préstamos: breaker SÍ, retry NO (un POST repetido crearía dos préstamos)."""

    async def una_vez() -> Any:
        r = await http_prestamos.post(ruta, headers=cab, json=cuerpo, timeout=TIMEOUT_ESCRITURA)
        r.raise_for_status()
        return r.json()

    return await br_prestamos.llamar(una_vez)


async def _escribir_catalogo(metodo: str, ruta: str, cab: dict[str, str], cuerpo: dict | None) -> httpx.Response:
    """Escritura en catálogo (bibliotecario): breaker SÍ, retry NO (no idempotente)."""

    async def una_vez() -> httpx.Response:
        r = await http_catalogo.request(metodo, ruta, headers=cab, json=cuerpo)
        r.raise_for_status()
        return r

    return await br_catalogo.llamar(una_vez)


def _detalle(exc: httpx.HTTPStatusError) -> str:
    try:
        return str(exc.response.json().get("detail", "Error"))
    except Exception:
        return "Error"


def _traducir_error(exc: BaseException, fuente: str) -> HTTPException:
    """4xx del core -> mismo código al cliente (es culpa de la petición).
    Cualquier otra cosa -> 503 con Retry-After (es culpa de la dependencia)."""
    if isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500:
        cab = {"WWW-Authenticate": "Bearer"} if exc.response.status_code == 401 else None
        return HTTPException(exc.response.status_code, _detalle(exc), headers=cab)
    log.warning(
        "dependencia no disponible",
        extra={"campos": {"fuente": fuente, "error": type(exc).__name__}},
    )
    return HTTPException(
        503, f"{fuente} no disponible", headers={"Retry-After": str(int(cfg.breaker_reposo_s))}
    )


def _opcional(fuente: str, llamada: Awaitable[Any]) -> Awaitable[Any]:
    """Envuelve una fuente opcional: si falla, devuelve NoDisponible (nunca datos inventados)."""

    async def _f() -> Any:
        return await llamada

    def _fb(exc: BaseException) -> NoDisponible:
        log.warning(
            "fuente opcional degradada",
            extra={"campos": {"fuente": fuente, "error": type(exc).__name__}},
        )
        return NoDisponible(fuente, type(exc).__name__)

    return con_fallback(_f, _fb)


def _estado_breakers() -> dict[str, str]:
    return {"catalogo": br_catalogo.estado, "prestamos": br_prestamos.estado}


def _declarar_degradacion(resp: Response, faltan: list[str]) -> None:
    if faltan:
        resp.headers["X-Degradado"] = ",".join(faltan)


# ---------------------------------------------------------------- vistas
@app.get("/v1/lector/inicio")
async def inicio(
    request: Request,
    resp: Response,
    categoria: str | None = Query(None, pattern=r"^[a-z]{3,20}$"),
    _: Identidad = Security(identidad_actual, scopes=["prestamos:leer"]),
) -> dict[str, Any]:
    """Pantalla de inicio: el catálogo (CRÍTICO) y "mis préstamos" (OPCIONAL)."""
    cab = _relevo(request)
    params = {"categoria": categoria} if categoria else None
    resultados: tuple[Any, ...] = await asyncio.gather(  # tiempo total = el de la fuente MÁS LENTA
        _leer(http_catalogo, br_catalogo, "/v1/catalogo/libros", cab, params),
        _opcional("prestamos", _leer(http_prestamos, br_prestamos, "/v1/prestamos/mios", cab)),
        return_exceptions=True,
    )
    libros, mios = resultados
    if isinstance(libros, BaseException):
        raise _traducir_error(libros, "catalogo")
    if isinstance(mios, BaseException):  # cualquier imprevisto también degrada, no tumba
        mios = NoDisponible("prestamos", type(mios).__name__)
    faltan = ["prestamos"] if isinstance(mios, NoDisponible) else []
    _declarar_degradacion(resp, faltan)
    return {
        "libros": libros,
        "mis_prestamos": None if faltan else mios,  # null = "no sé", NO lista vacía
        "degradado": bool(faltan),
        "fuentes_no_disponibles": faltan,
        "estado_breakers": _estado_breakers(),
    }


@app.get("/v1/lector/prestamos")
async def mis_prestamos(
    request: Request,
    resp: Response,
    _: Identidad = Security(identidad_actual, scopes=["prestamos:leer"]),
) -> dict[str, Any]:
    """Mis préstamos con el título de cada libro: préstamos es CRÍTICO, catálogo OPCIONAL."""
    cab = _relevo(request)
    resultados: tuple[Any, ...] = await asyncio.gather(
        _leer(http_prestamos, br_prestamos, "/v1/prestamos/mios", cab),
        _opcional(
            "catalogo",
            _leer(http_catalogo, br_catalogo, "/v1/catalogo/libros", cab, {"limite": 100}),
        ),
        return_exceptions=True,
    )
    mios, libros = resultados
    if isinstance(mios, BaseException):
        raise _traducir_error(mios, "prestamos")
    if isinstance(libros, BaseException):
        libros = NoDisponible("catalogo", type(libros).__name__)
    faltan = ["catalogo"] if isinstance(libros, NoDisponible) else []
    titulos = {} if faltan else {lb["codigo"]: lb["titulo"] for lb in libros}
    _declarar_degradacion(resp, faltan)
    return {
        # Sin catálogo, el título va en null: se muestra el código, no un título inventado.
        "prestamos": [{**p, "titulo": titulos.get(p["codigo_libro"])} for p in mios],
        "degradado": bool(faltan),
        "fuentes_no_disponibles": faltan,
        "estado_breakers": _estado_breakers(),
    }


class SolicitudPrestamo(BaseModel):
    model_config = ConfigDict(extra="forbid")  # nada de "dueno" en el cuerpo
    codigo_libro: str = Field(pattern=r"^SL-\d{3,6}$")
    dias: int = Field(ge=1, le=60)


@app.post("/v1/lector/prestamos", status_code=201)
async def pedir_prestamo(
    sol: SolicitudPrestamo,
    request: Request,
    _: Identidad = Security(identidad_actual, scopes=["prestamos:escribir"]),
) -> Any:
    try:
        return await _escribir("/v1/prestamos", _relevo(request), sol.model_dump())
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "prestamos") from None


@app.get("/v1/lector/prestamos/{prestamo_id}")
async def ver_prestamo(
    request: Request,
    prestamo_id: int = Path(ge=1),
    _: Identidad = Security(identidad_actual, scopes=["prestamos:leer"]),
) -> Any:
    try:
        return await _leer(http_prestamos, br_prestamos, f"/v1/prestamos/{prestamo_id}", _relevo(request))
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "prestamos") from None


@app.post("/v1/lector/prestamos/{prestamo_id}/devolucion")
async def devolver(
    request: Request,
    prestamo_id: int = Path(ge=1),
    _: Identidad = Security(identidad_actual, scopes=["prestamos:escribir"]),
) -> Any:
    try:
        return await _escribir(f"/v1/prestamos/{prestamo_id}/devolucion", _relevo(request))
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "prestamos") from None


# ---------------------------------------------------------------- bibliotecario (catalogo:admin)
# El cliente SOLO necesita la URL del BFF (C1): también la administración del catálogo
# entra por aquí. El BFF valida el scope y catálogo lo vuelve a validar (confianza cero).
@app.post("/v1/biblioteca/libros", status_code=201)
async def alta_libro(
    request: Request,
    libro: dict[str, Any] = Body(...),
    _: Identidad = Security(identidad_actual, scopes=["catalogo:admin"]),
) -> Any:
    try:
        return (await _escribir_catalogo("POST", "/v1/catalogo/libros", _relevo(request), libro)).json()
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "catalogo") from None


@app.patch("/v1/biblioteca/libros/{codigo}")
async def cambiar_libro(
    codigo: str,
    request: Request,
    cambios: dict[str, Any] = Body(...),
    _: Identidad = Security(identidad_actual, scopes=["catalogo:admin"]),
) -> Any:
    try:
        r = await _escribir_catalogo("PATCH", f"/v1/catalogo/libros/{codigo}", _relevo(request), cambios)
        return r.json()
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "catalogo") from None


@app.delete("/v1/biblioteca/libros/{codigo}", status_code=204)
async def baja_libro(
    codigo: str,
    request: Request,
    _: Identidad = Security(identidad_actual, scopes=["catalogo:admin"]),
) -> Response:
    try:
        await _escribir_catalogo("DELETE", f"/v1/catalogo/libros/{codigo}", _relevo(request), None)
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "catalogo") from None
    return Response(status_code=204)


# ---------------------------------------------------------------- versión antigua (C4)
@app.get("/v0/lector/inicio", deprecated=True)
async def inicio_v0(
    request: Request,
    resp: Response,
    _: Identidad = Security(identidad_actual, scopes=["prestamos:leer"]),
) -> dict[str, Any]:
    """Contrato viejo (solo libros). Sigue funcionando, pero avisa que se va a retirar."""
    resp.headers["Deprecation"] = f"@{int(cfg.v0_deprecada_desde.timestamp())}"  # RFC 9745
    resp.headers["Sunset"] = format_datetime(cfg.v0_retiro.astimezone(UTC), usegmt=True)  # RFC 8594
    resp.headers["Link"] = '</v1/lector/inicio>; rel="successor-version"'
    try:
        libros = await _leer(http_catalogo, br_catalogo, "/v1/catalogo/libros", _relevo(request))
    except FALLOS_DE_DEPENDENCIA as exc:
        raise _traducir_error(exc, "catalogo") from None
    return {"libros": libros}


# ---------------------------------------------------------------- operación (red interna)
@app.get("/operacion/breakers", include_in_schema=False)
async def breakers() -> dict[str, str]:
    """Estado de los breakers. El edge NO enruta /operacion: solo se ve desde adentro."""
    return _estado_breakers()
