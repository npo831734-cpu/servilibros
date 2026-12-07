import pytest

import bff_lector.main as bff
import catalogo_service.main as catalogo
import prestamos_service.main as prestamos
from nucleo.resiliencia import Breaker
from nucleo.seguridad import fijar_proveedor_clave
from tests.helpers import asgi


@pytest.fixture(autouse=True)
async def sistema_en_memoria(monkeypatch):
    """Antes de cada prueba:
    - esquema creado y semilla cargada (con ASGITransport el lifespan no corre solo),
    - la clave pública es la del entorno (SL_JWT_CLAVE_PUBLICA), igual que en Render,
    - breakers nuevos (una prueba no hereda un circuito abierto de otra),
    - los servicios se llaman entre sí en memoria, sin red.
    Después: se liberan las conexiones (cada prueba tiene su propio event loop).
    """
    await catalogo.preparar()
    await prestamos.preparar()
    for modulo in (catalogo, prestamos, bff):
        modulo.app.state.estado_arranque.arrancado = True
    fijar_proveedor_clave(None)

    def nuevo(nombre: str) -> Breaker:
        c = bff.cfg
        return Breaker(nombre, c.breaker_umbral, c.breaker_minimo, c.breaker_ventana_s,
                       c.breaker_reposo_s, c.breaker_pruebas)

    monkeypatch.setattr(bff, "br_catalogo", nuevo("catalogo"))
    monkeypatch.setattr(bff, "br_prestamos", nuevo("prestamos"))
    monkeypatch.setattr(prestamos, "br_catalogo", nuevo("catalogo"))
    monkeypatch.setattr(bff, "http_catalogo", asgi(catalogo.app))
    monkeypatch.setattr(bff, "http_prestamos", asgi(prestamos.app))
    monkeypatch.setattr(prestamos, "http_catalogo", asgi(catalogo.app))
    motores = (catalogo.db.engine, prestamos.db.engine)  # los reales, aunque una prueba los cambie
    yield
    for motor in motores:
        await motor.dispose()
