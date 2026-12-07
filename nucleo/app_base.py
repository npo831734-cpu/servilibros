"""Fábrica común de aplicaciones: lo transversal se escribe UNA sola vez.

Toda app de ServiLibros sale de aquí con:
- logs JSON con trace_id (E1) y trazas OpenTelemetry (E2),
- métricas RED en /metrics (E3),
- las tres sondas de salud (B2),
- cabecera X-Instancia con el nombre del contenedor (C2: se ve el balanceo).
"""

from __future__ import annotations

import logging
import socket
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError

from nucleo.config import AjustesBase
from nucleo.metricas import RUTAS_OPERACION, RegistroRED, plantilla_ruta, router_metricas
from nucleo.salud import EstadoArranque, Sonda, router_salud
from nucleo.telemetria import configurar_logs, instrumentar

INSTANCIA = socket.gethostname()  # en Docker: el id corto del contenedor
log_acceso = logging.getLogger("servilibros.acceso")

Gancho = Callable[[], Awaitable[None]]


def crear_app(
    *,
    servicio: str,
    version: str,
    cfg: AjustesBase,
    sondas_propias: dict[str, Sonda],
    al_arrancar: Gancho | None = None,
    al_apagar: Gancho | None = None,
) -> FastAPI:
    configurar_logs(servicio, cfg.sal_seudonimo.get_secret_value(), cfg.nivel_log)
    estado = EstadoArranque()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        if al_arrancar is not None:
            try:
                await al_arrancar()
            except Exception as exc:
                # Base dormida o caída al arrancar: el proceso sigue vivo (live 200),
                # /health/ready queda en 503 y la sonda reintenta crear el esquema.
                logging.getLogger("servilibros.arranque").error(
                    "arranque sin base de datos", extra={"campos": {"error": type(exc).__name__}}
                )
        estado.arrancado = True  # /health/startup pasa a 200
        logging.getLogger("servilibros.arranque").info(
            "servicio listo", extra={"campos": {"instancia": INSTANCIA}}
        )
        yield
        if al_apagar is not None:
            await al_apagar()

    app = FastAPI(title=servicio, version=version, lifespan=lifespan)
    app.state.estado_arranque = estado
    app.include_router(router_salud(sondas_propias, estado))
    registro = RegistroRED(servicio)
    app.state.metricas = registro
    app.include_router(router_metricas(registro))

    @app.exception_handler(IntegrityError)
    async def _conflicto(_: Request, exc: IntegrityError) -> JSONResponse:
        # Una restricción de la base (único, check) que el endpoint no anticipó: 409, no 500.
        return JSONResponse({"detail": "Conflicto con los datos existentes"}, status_code=409)

    @app.exception_handler(DBAPIError)
    async def _bd_no_disponible(_: Request, exc: DBAPIError) -> JSONResponse:
        # La base propia no responde (dormida, credencial errónea): 503, nunca un 500.
        logging.getLogger("servilibros.bd").error(
            "base de datos no disponible", extra={"campos": {"error": type(exc.orig).__name__}}
        )
        return JSONResponse(
            {"detail": "Base de datos no disponible"}, status_code=503, headers={"Retry-After": "30"}
        )

    @app.middleware("http")
    async def observar(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        inicio = time.perf_counter()
        ruta = "sin_ruta"
        try:
            resp = await call_next(request)
            codigo = resp.status_code
        except Exception:
            codigo = 500
            log_acceso.exception("error no controlado", extra={"campos": {"ruta": request.url.path}})
            raise
        finally:
            # Después de despachar: el router ya resolvió cuál ruta atendió.
            ruta = plantilla_ruta(request)
            dur_ms = (time.perf_counter() - inicio) * 1000
            registro.observar(request.method, ruta, codigo, dur_ms)
        resp.headers["X-Instancia"] = INSTANCIA
        if ruta not in RUTAS_OPERACION:  # el ruido de los healthchecks no va al log
            log_acceso.info(
                "peticion atendida",
                extra={"campos": {
                    "metodo": request.method,
                    "ruta": ruta,  # plantilla, sin ids
                    "estado": codigo,
                    "duracion_ms": round(dur_ms, 1),
                    "usuario": getattr(request.state, "usuario", None),  # seudónimo
                    "instancia": INSTANCIA,
                }},
            )
        return resp

    # Se instrumenta DESPUÉS de registrar el middleware: el de OpenTelemetry queda por
    # fuera, así el span ya está activo cuando se escribe el log de acceso.
    app.state.trazas = instrumentar(app, servicio)
    return app
