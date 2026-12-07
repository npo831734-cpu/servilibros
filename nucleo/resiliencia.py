"""D1–D4 — Timeouts, retry con backoff y jitter, Circuit Breaker y fallback honesto.

Orden de composición (de afuera hacia adentro):   breaker( retry( llamada ) )
- El breaker ve UN resultado por operación lógica (no uno por intento).
- Si el circuito está abierto, ni siquiera se intenta: se falla rápido.

Reintentos en UNA sola capa de la cadena: el BFF. Préstamos NO reintenta su llamada a
catálogo y el edge no reintenta: así un fallo no se multiplica (2 x 2 x 2 = 8 llamadas).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

log = logging.getLogger("servilibros.resiliencia")

# Fallos TRANSITORIOS: vale la pena reintentar. Un 4xx nunca está aquí.
TRANSITORIOS: tuple[type[BaseException], ...] = (
    httpx.TimeoutException,  # incluye ConnectTimeout, ReadTimeout y PoolTimeout
    httpx.ConnectError,
    httpx.ReadError,
    httpx.RemoteProtocolError,
)
# Respuestas 5xx que también son transitorias (el servidor existe pero no pudo ahora).
ESTADOS_TRANSITORIOS = frozenset({502, 503, 504})


def es_transitorio(exc: BaseException) -> bool:
    if isinstance(exc, TRANSITORIOS):
        return True
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code in ESTADOS_TRANSITORIOS
    )


def culpa_del_llamador(exc: BaseException) -> bool:
    """Un 4xx es culpa de quien llama (token, datos, recurso inexistente):
    NO indica que la dependencia esté enferma, así que no cuenta para el breaker."""
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and 400 <= exc.response.status_code < 500
    )


# ---------------------------------------------------------------- D1: un pool por dependencia
def cliente_http(
    base_url: str,
    conexion_ms: int,
    lectura_ms: int,
    max_conexiones: int,
) -> httpx.AsyncClient:
    """Un cliente = un pool de conexiones = un bulkhead POR dependencia.

    Si catálogo se pone lento y agota SU pool, las llamadas a préstamos no se ven
    afectadas porque usan otro pool. Nunca timeout=None.
    """
    if min(conexion_ms, lectura_ms, max_conexiones) <= 0:
        raise ValueError("timeouts y pool deben ser positivos")
    return httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(
            connect=conexion_ms / 1000,
            read=lectura_ms / 1000,
            write=lectura_ms / 1000,
            pool=conexion_ms / 1000,  # esperar un hueco en el pool también tiene tope
        ),
        limits=httpx.Limits(
            max_connections=max_conexiones,
            max_keepalive_connections=max_conexiones,
        ),
    )


# ---------------------------------------------------------------- D2: retry
async def con_reintento(
    llamada: Callable[[], Awaitable[Any]],
    intentos: int,
    base_s: float,
    tope_s: float,
    dormir: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Any:
    """Backoff exponencial con jitter completo: espera ~ U(0, min(tope, base * 2^n)).

    Solo se reintenta lo transitorio. Un 4xx (o cualquier otro error) sale de inmediato.
    El jitter evita que mil clientes reintenten en el mismo milisegundo (thundering herd).
    """
    for n in range(intentos):
        try:
            return await llamada()
        except Exception as exc:
            if not es_transitorio(exc) or n == intentos - 1:
                raise
            espera = random.uniform(0, min(tope_s, base_s * 2**n))
            log.info(
                "reintento programado",
                extra={"campos": {"intento": n + 1, "espera_ms": round(espera * 1000, 1),
                                  "error": type(exc).__name__}},
            )
            await dormir(espera)
    raise RuntimeError("inalcanzable")  # pragma: no cover


# ---------------------------------------------------------------- D3: circuit breaker
class CircuitoAbierto(RuntimeError):
    """Se lanza SIN llamar a la dependencia: el breaker está en OPEN."""


class Breaker:
    """CLOSED -> OPEN -> HALF_OPEN -> CLOSED (o de vuelta a OPEN).

    - ventana_s: solo cuentan los resultados de los últimos N segundos.
    - minimo:    sin al menos `minimo` resultados en la ventana no se abre (evita abrir
                 por 1 fallo de 1 llamada: 100 % de error con muestra ridícula).
    - umbral:    tasa de fallo (0..1) que abre el circuito.
    - reposo_s:  tiempo en OPEN antes de dejar pasar llamadas de prueba (HALF_OPEN).
    - pruebas:   éxitos seguidos en HALF_OPEN para volver a CLOSED. Un fallo -> OPEN.
    - reloj:     inyectable para probar las transiciones sin esperar de verdad.
    """

    def __init__(
        self,
        nombre: str,
        umbral: float,
        minimo: int,
        ventana_s: float,
        reposo_s: float,
        pruebas: int,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        self.nombre = nombre
        self.umbral = umbral
        self.minimo = minimo
        self.ventana_s = ventana_s
        self.reposo_s = reposo_s
        self.pruebas = pruebas
        self._reloj = reloj
        self.estado = "CLOSED"
        self._eventos: deque[tuple[float, bool]] = deque()
        self._desde = 0.0
        self._ok_seguidos = 0

    def _cambiar(self, nuevo: str) -> None:
        if nuevo != self.estado:
            log.warning(
                "breaker cambia de estado",
                extra={"campos": {"dependencia": self.nombre, "de": self.estado, "a": nuevo}},
            )
            self.estado = nuevo

    def _tasa_fallo(self) -> tuple[int, float]:
        corte = self._reloj() - self.ventana_s
        while self._eventos and self._eventos[0][0] < corte:
            self._eventos.popleft()
        n = len(self._eventos)
        fallos = sum(1 for _, ok in self._eventos if not ok)
        return n, (fallos / n if n else 0.0)

    def _registrar(self, ok: bool) -> None:
        self._eventos.append((self._reloj(), ok))
        if ok:
            if self.estado == "HALF_OPEN":
                self._ok_seguidos += 1
                if self._ok_seguidos >= self.pruebas:
                    self._cambiar("CLOSED")
                    self._ok_seguidos = 0
                    self._eventos.clear()  # se empieza a medir de cero
            return
        n, tasa = self._tasa_fallo()
        if self.estado == "HALF_OPEN" or (n >= self.minimo and tasa >= self.umbral):
            self._cambiar("OPEN")
            self._desde = self._reloj()
            self._ok_seguidos = 0

    async def llamar(self, f: Callable[[], Awaitable[Any]]) -> Any:
        if self.estado == "OPEN":
            if self._reloj() - self._desde < self.reposo_s:
                raise CircuitoAbierto(self.nombre)
            self._cambiar("HALF_OPEN")
            self._ok_seguidos = 0
        try:
            r = await f()
        except Exception as exc:
            # 4xx: la dependencia respondió bien, el error es del llamador -> cuenta como OK.
            self._registrar(culpa_del_llamador(exc))
            raise
        self._registrar(True)
        return r


# ---------------------------------------------------------------- D4: fallback honesto
class NoDisponible:
    """Marca de "esta fuente no respondió". NO es un dato: el BFF la convierte en
    `null` + declaración de degradación. Jamás se rellena con datos inventados."""

    def __init__(self, fuente: str, motivo: str) -> None:
        self.fuente = fuente
        self.motivo = motivo


FALLOS_DE_DEPENDENCIA: tuple[type[BaseException], ...] = (
    CircuitoAbierto,
    httpx.HTTPError,  # incluye HTTPStatusError, timeouts y errores de conexión
    TimeoutError,  # presupuesto total agotado (asyncio.timeout / wait_for)
)


async def con_fallback(
    llamada: Callable[[], Awaitable[Any]],
    fallback: Callable[[BaseException], Any],
) -> Any:
    """Última línea de defensa: si la fuente falla, se devuelve el fallback."""
    try:
        return await llamada()
    except FALLOS_DE_DEPENDENCIA as exc:
        return fallback(exc)
