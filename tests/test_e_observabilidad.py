"""E1 logs JSON con trace_id · E2 traza que cruza tres servicios · E3 RED sin alta cardinalidad."""

import json
import logging

from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import bff_lector.main as bff
import catalogo_service.main as catalogo
import prestamos_service.main as prestamos
from nucleo.telemetria import FormatoJson, enmascarar, seudonimo
from tests.helpers import asgi, auth, token

TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
TRACEPARENT = f"00-{TRACE_ID}-b7ad6b7169203331-01"


class Captura(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.registros: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.registros.append(record)


def _capturar(nombre: str) -> Captura:
    h = Captura()
    logging.getLogger(nombre).addHandler(h)
    return h


async def test_el_log_lleva_el_trace_id_de_la_traza_entrante():
    cap = _capturar("servilibros.acceso")
    try:
        async with asgi(catalogo.app) as c:
            await c.get("/v1/catalogo/libros", headers={"traceparent": TRACEPARENT})
    finally:
        logging.getLogger("servilibros.acceso").removeHandler(cap)
    [reg] = [r for r in cap.registros if r.getMessage() == "peticion atendida"]
    linea = json.loads(FormatoJson().format(reg))
    assert linea["trace_id"] == TRACE_ID  # continuó la traza del llamador
    assert len(linea["span_id"]) == 16
    assert linea["ruta"] == "/v1/catalogo/libros" and linea["estado"] == 200


async def test_una_traza_cruza_bff_catalogo_y_prestamos():
    exp = InMemorySpanExporter()
    for modulo in (bff, catalogo, prestamos):
        modulo.app.state.trazas.add_span_processor(SimpleSpanProcessor(exp))
    async with asgi(bff.app) as c:
        r = await c.get(
            "/v1/lector/inicio",
            headers={**auth(token(sub="lector-traza")), "traceparent": TRACEPARENT},
        )
    assert r.status_code == 200
    servicios = {
        s.resource.attributes["service.name"]
        for s in exp.get_finished_spans()
        if format(s.context.trace_id, "032x") == TRACE_ID
    }
    assert {"bff-lector", "catalogo", "prestamos"} <= servicios  # una sola traza, 3 servicios


async def test_metricas_red_usan_la_plantilla_de_ruta_no_el_id():
    async with asgi(catalogo.app) as c:
        await c.get("/v1/catalogo/libros/SL-001")
        await c.get("/v1/catalogo/libros/SL-002")
        await c.get("/v1/catalogo/libros/SL-999")  # 404
        texto = (await c.get("/metrics")).text
    assert 'ruta="/v1/catalogo/libros/{codigo}"' in texto
    assert "SL-001" not in texto and "SL-999" not in texto  # sin alta cardinalidad
    assert 'clase="4xx"' in texto and "servilibros_duracion_ms_bucket" in texto


async def test_el_usuario_va_seudonimizado_en_el_log():
    cap = _capturar("servilibros.acceso")
    try:
        async with asgi(prestamos.app) as c:
            await c.get("/v1/prestamos/mios", headers=auth(token(sub="ana.perez")))
    finally:
        logging.getLogger("servilibros.acceso").removeHandler(cap)
    [reg] = [r for r in cap.registros if r.getMessage() == "peticion atendida"]
    linea = FormatoJson().format(reg)
    assert "ana.perez" not in linea
    assert json.loads(linea)["usuario"] == seudonimo("ana.perez")


def test_datos_personales_enmascarados():
    assert enmascarar("escribió ana.perez@correo.co") == "escribió a***@correo.co"
    s = seudonimo("ana")
    assert s == seudonimo("ana") and s != seudonimo("beto") and "ana" not in s


async def test_los_healthchecks_tienen_su_ruta_y_no_ensucian_el_log():
    cap = _capturar("servilibros.acceso")
    try:
        async with asgi(bff.app) as c:
            await c.get("/health/ready")
            texto = (await c.get("/metrics")).text
    finally:
        logging.getLogger("servilibros.acceso").removeHandler(cap)
    assert 'ruta="/health/ready"' in texto and 'ruta="sin_ruta"' not in texto
    assert not [r for r in cap.registros if r.getMessage() == "peticion atendida"]
