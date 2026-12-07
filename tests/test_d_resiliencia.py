"""D1 timeouts · D2 retry · D3 circuit breaker · D4 fallback honesto."""

import httpx
import pytest

from nucleo.resiliencia import (
    Breaker,
    CircuitoAbierto,
    NoDisponible,
    cliente_http,
    con_fallback,
    con_reintento,
)


def _error_http(codigo: int) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError(
        str(codigo), request=httpx.Request("GET", "http://x"), response=httpx.Response(codigo)
    )


class Reloj:
    """Reloj simulado: las transiciones del breaker se prueban sin esperar de verdad."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


# ---------------------------------------------------------------- D1
async def test_cada_cliente_tiene_timeouts_y_nunca_none():
    c = cliente_http("http://catalogo:8001", conexion_ms=100, lectura_ms=400, max_conexiones=20)
    t = c.timeout
    assert (t.connect, t.read) == (0.1, 0.4)
    assert None not in (t.connect, t.read, t.write, t.pool)
    await c.aclose()
    with pytest.raises(ValueError):
        cliente_http("http://x", conexion_ms=0, lectura_ms=400, max_conexiones=20)


# ---------------------------------------------------------------- D2
async def test_reintento_con_backoff_y_jitter_acotado_por_el_tope():
    esperas, n = [], {"i": 0}

    async def dormir(s: float) -> None:
        esperas.append(s)

    async def falla_dos_veces() -> str:
        n["i"] += 1
        if n["i"] < 3:
            raise httpx.ConnectError("x")
        return "ok"

    r = await con_reintento(falla_dos_veces, intentos=3, base_s=0.1, tope_s=0.15, dormir=dormir)
    assert r == "ok" and n["i"] == 3
    assert len(esperas) == 2
    assert 0 <= esperas[0] <= 0.1  # min(tope, 0.1 * 2^0)
    assert 0 <= esperas[1] <= 0.15  # min(tope, 0.1 * 2^1) = el tope manda


async def test_un_4xx_no_se_reintenta():
    n = {"i": 0}

    async def f() -> None:
        n["i"] += 1
        raise _error_http(404)

    with pytest.raises(httpx.HTTPStatusError):
        await con_reintento(f, intentos=3, base_s=0.01, tope_s=0.01)
    assert n["i"] == 1


async def test_un_503_si_se_reintenta_porque_es_transitorio():
    n = {"i": 0}

    async def dormir(_: float) -> None:
        return None

    async def f() -> str:
        n["i"] += 1
        if n["i"] == 1:
            raise _error_http(503)
        return "ok"

    assert await con_reintento(f, intentos=2, base_s=0.01, tope_s=0.01, dormir=dormir) == "ok"
    assert n["i"] == 2


# ---------------------------------------------------------------- D3
async def test_breaker_closed_open_half_open_closed():
    reloj = Reloj()
    b = Breaker("dep", umbral=0.5, minimo=4, ventana_s=30, reposo_s=10, pruebas=2, reloj=reloj)

    async def mal() -> None:
        raise httpx.ConnectError("x")

    async def bien() -> int:
        return 1

    for _ in range(4):
        with pytest.raises(httpx.ConnectError):
            await b.llamar(mal)
    assert b.estado == "OPEN"
    with pytest.raises(CircuitoAbierto):
        await b.llamar(bien)  # falla rápido, sin llamar a la dependencia
    reloj.t = 11.0  # pasa el reposo
    await b.llamar(bien)
    assert b.estado == "HALF_OPEN"
    await b.llamar(bien)
    assert b.estado == "CLOSED"


async def test_un_fallo_en_half_open_vuelve_a_open():
    reloj = Reloj()
    b = Breaker("dep", umbral=0.5, minimo=2, ventana_s=30, reposo_s=5, pruebas=2, reloj=reloj)

    async def mal() -> None:
        raise httpx.ReadTimeout("x")

    for _ in range(2):
        with pytest.raises(httpx.ReadTimeout):
            await b.llamar(mal)
    reloj.t = 6.0
    with pytest.raises(httpx.ReadTimeout):
        await b.llamar(mal)  # la llamada de prueba falla
    assert b.estado == "OPEN"


async def test_sin_muestra_minima_no_se_abre():
    b = Breaker("dep", umbral=0.5, minimo=5, ventana_s=30, reposo_s=10, pruebas=2)

    async def mal() -> None:
        raise httpx.ConnectError("x")

    for _ in range(4):  # 100 % de error, pero solo 4 de 5 muestras
        with pytest.raises(httpx.ConnectError):
            await b.llamar(mal)
    assert b.estado == "CLOSED"


async def test_los_4xx_no_abren_el_circuito():
    b = Breaker("dep", umbral=0.5, minimo=2, ventana_s=30, reposo_s=10, pruebas=2)

    async def c404() -> None:
        raise _error_http(404)

    for _ in range(10):
        with pytest.raises(httpx.HTTPStatusError):
            await b.llamar(c404)
    assert b.estado == "CLOSED"


async def test_composicion_breaker_de_retry_cuenta_una_operacion_logica():
    b = Breaker("dep", umbral=1.0, minimo=1, ventana_s=30, reposo_s=60, pruebas=1)
    intentos = {"n": 0}

    async def dormir(_: float) -> None:
        return None

    async def mal() -> None:
        intentos["n"] += 1
        raise httpx.ConnectError("x")

    def operacion():
        return b.llamar(lambda: con_reintento(mal, intentos=2, base_s=0.01, tope_s=0.01, dormir=dormir))

    with pytest.raises(httpx.ConnectError):
        await operacion()
    assert intentos["n"] == 2  # el retry hizo 2 intentos...
    assert b.estado == "OPEN"  # ...pero el breaker vio 1 fallo (minimo=1)
    with pytest.raises(CircuitoAbierto):
        await operacion()
    assert intentos["n"] == 2  # abierto: ni siquiera se intentó


# ---------------------------------------------------------------- D4
async def test_fallback_no_inventa_datos():
    async def f() -> None:
        raise httpx.ConnectError("x")

    r = await con_fallback(f, lambda e: NoDisponible("prestamos", type(e).__name__))
    assert isinstance(r, NoDisponible) and r.motivo == "ConnectError"


async def test_fallback_no_oculta_errores_de_programacion():
    async def f() -> None:
        raise ValueError("bug")  # un bug NO es una dependencia caída: debe verse

    with pytest.raises(ValueError):
        await con_fallback(f, lambda e: None)
