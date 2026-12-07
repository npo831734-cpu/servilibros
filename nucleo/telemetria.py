"""E1–E2 — Logs JSON con trace_id/span_id y trazas OpenTelemetry con propagación W3C.

- Cada registro de log se crea con el trace_id y el span_id del span ACTIVO en ese
  momento (fábrica de LogRecord). Así, desde un log se salta a la traza en Jaeger.
- Las llamadas salientes llevan la cabecera `traceparent` (W3C Trace Context): el
  servicio siguiente continúa la MISMA traza en vez de empezar una nueva.
- Datos personales: el `sub` del usuario se registra seudonimizado (HMAC con sal
  secreta) y los correos se enmascaran. Ley 1581 de 2012 (habeas data).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
from typing import Any

from opentelemetry import trace
from opentelemetry.propagate import inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter

_CORREO = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_sal: bytes = b""
_servicio = "servilibros"


# ---------------------------------------------------------------- datos personales
def fijar_sal(sal: str) -> None:
    global _sal
    _sal = sal.encode()


def seudonimo(sub: str | None) -> str | None:
    """Mismo usuario -> mismo seudónimo (se pueden correlacionar sus peticiones),
    pero sin la sal no se puede volver al identificador real."""
    if not sub:
        return None
    return "u_" + hmac.new(_sal, sub.encode(), hashlib.sha256).hexdigest()[:12]


def enmascarar(texto: str) -> str:
    """ana.perez@correo.co -> a***@correo.co"""
    return _CORREO.sub(r"\1***@\2", texto)


# ---------------------------------------------------------------- logs
_fabrica_original = logging.getLogRecordFactory()


def _fabrica_con_traza(*args: Any, **kwargs: Any) -> logging.LogRecord:
    r = _fabrica_original(*args, **kwargs)
    ctx = trace.get_current_span().get_span_context()
    r.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else None
    r.span_id = format(ctx.span_id, "016x") if ctx.is_valid else None
    return r


class FormatoJson(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        cuerpo: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(r.created))
            + f".{int(r.msecs):03d}Z",
            "nivel": r.levelname,
            "servicio": _servicio,
            "logger": r.name,
            "msg": enmascarar(r.getMessage()),
            "trace_id": getattr(r, "trace_id", None),
            "span_id": getattr(r, "span_id", None),
        }
        campos = getattr(r, "campos", None)
        if isinstance(campos, dict):
            for k, v in campos.items():
                cuerpo[k] = enmascarar(v) if isinstance(v, str) else v
        if r.exc_info and r.exc_info[0] is not None:
            cuerpo["excepcion"] = r.exc_info[0].__name__
        return json.dumps(cuerpo, ensure_ascii=False, default=str)


def configurar_logs(servicio: str, sal: str, nivel: str) -> None:
    global _servicio
    _servicio = servicio
    fijar_sal(sal)
    logging.setLogRecordFactory(_fabrica_con_traza)
    h = logging.StreamHandler()
    h.setFormatter(FormatoJson())
    raiz = logging.getLogger()
    raiz.handlers[:] = [h]
    raiz.setLevel(nivel)
    # uvicorn trae sus propios handlers de texto: se reemplazan por el JSON.
    for nombre in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(nombre)
        lg.handlers[:] = []
        lg.propagate = True
    # El log de acceso lo escribe nuestro middleware (con trace_id y ruta plantilla);
    # el de uvicorn queda apagado para no duplicar líneas.
    acceso = logging.getLogger("uvicorn.access")
    acceso.handlers[:] = []
    acceso.propagate = False


# ---------------------------------------------------------------- trazas
def instrumentar(app: Any, servicio: str, exportador: SpanExporter | None = None) -> TracerProvider:
    """Instrumenta la app FastAPI: cada petición entrante abre un span y, si trae
    `traceparent`, lo continúa. Se exporta por OTLP si OTEL_EXPORTER_OTLP_ENDPOINT existe."""
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    prov = TracerProvider(resource=Resource.create({"service.name": servicio}))
    if exportador is None and os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        try:  # opcional: en Render gratuito no hay colector; la correlación va en los logs
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

            exportador = OTLPSpanExporter()
        except ImportError:
            logging.getLogger("servilibros.telemetria").warning("exportador OTLP no instalado")
    if exportador is not None:
        prov.add_span_processor(BatchSpanProcessor(exportador))
    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        trace.set_tracer_provider(prov)
    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=prov, excluded_urls="health,metrics"
    )
    return prov


def instrumentar_cliente(cliente: Any, prov: TracerProvider) -> None:
    """Spans de cliente para cada llamada saliente (se ven los reintentos en Jaeger)."""
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor.instrument_client(cliente, tracer_provider=prov)
    except Exception as exc:  # la propagación sigue funcionando con cabeceras_de_traza()
        logging.getLogger("servilibros.telemetria").warning(
            "no se pudo instrumentar el cliente httpx", extra={"campos": {"error": type(exc).__name__}}
        )


def cabeceras_de_traza(base: dict[str, str] | None = None) -> dict[str, str]:
    """Inyecta `traceparent` (W3C) del span actual en las cabeceras salientes."""
    cab = dict(base or {})
    inject(cab)
    return cab
