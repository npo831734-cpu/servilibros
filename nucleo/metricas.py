"""E3 — Métricas RED (Rate, Errors, Duration) sin etiquetas de alta cardinalidad.

Etiquetas permitidas: servicio, método, PLANTILLA de ruta y CLASE de estado (2xx, 4xx...).
Prohibido como etiqueta: id de usuario, id de préstamo, código de libro, ruta cruda,
trace_id. Cada valor distinto de etiqueta crea una serie nueva: con ids, millones.
El usuario va (seudonimizado) en el log y en la traza, nunca en la métrica.

Se expone en formato de texto Prometheus en /metrics (red interna; el edge no la publica).
"""

from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from starlette.routing import Match

# Límites de los cubos del histograma (ms). Incluyen los umbrales del SLO (800 y 1500 ms)
# para poder calcular "porcentaje de peticiones por debajo del umbral" directamente.
CUBOS_MS: tuple[float, ...] = (25, 50, 100, 250, 500, 800, 1500, 3000)

Clave = tuple[str, str, str]  # (método, plantilla de ruta, clase de estado)


# Rutas fijas de operación (sin parámetros): se pueden usar tal cual como etiqueta.
RUTAS_OPERACION = ("/health/live", "/health/ready", "/health/startup", "/metrics", "/operacion/breakers")


def _buscar(rutas: list, scope: dict) -> str | None:
    for ruta in rutas:
        coincide, hijo = ruta.matches(scope)
        if coincide != Match.FULL:
            continue
        sub = getattr(ruta, "routes", None)  # routers incluidos o montados
        if sub:
            encontrada = _buscar(sub, {**scope, **hijo})
            if encontrada:
                return encontrada
        plantilla = getattr(ruta, "path", None)
        if plantilla:
            return plantilla
    return None


def plantilla_ruta(request: Request) -> str:
    """'/v1/prestamos/{prestamo_id}' en vez de '/v1/prestamos/42'."""
    ruta = request.scope.get("route")  # la deja el router al despachar, si la versión lo hace
    if getattr(ruta, "path", None):
        return ruta.path
    if request.url.path in RUTAS_OPERACION:
        return request.url.path
    # 404 de rutas inexistentes: una sola serie "sin_ruta", no una por URL
    return _buscar(list(request.app.router.routes), request.scope) or "sin_ruta"


class RegistroRED:
    def __init__(self, servicio: str) -> None:
        self.servicio = servicio
        self.peticiones: dict[Clave, int] = defaultdict(int)
        self.cubos: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0] * len(CUBOS_MS))
        self.suma_ms: dict[tuple[str, str], float] = defaultdict(float)
        self.conteo: dict[tuple[str, str], int] = defaultdict(int)

    def observar(self, metodo: str, ruta: str, estado: int, duracion_ms: float) -> None:
        clase = f"{estado // 100}xx"
        self.peticiones[(metodo, ruta, clase)] += 1
        k = (metodo, ruta)
        for i, limite in enumerate(CUBOS_MS):
            if duracion_ms <= limite:
                self.cubos[k][i] += 1
        self.suma_ms[k] += duracion_ms
        self.conteo[k] += 1

    def etiquetas(self) -> set[str]:
        return {"servicio", "metodo", "ruta", "clase", "le"}

    def exportar(self) -> str:
        s = self.servicio
        lineas = [
            "# HELP servilibros_peticiones_total Peticiones atendidas (Rate y Errors de RED).",
            "# TYPE servilibros_peticiones_total counter",
        ]
        for (m, r, c), v in sorted(self.peticiones.items()):
            lineas.append(
                f'servilibros_peticiones_total{{servicio="{s}",metodo="{m}",ruta="{r}",clase="{c}"}} {v}'
            )
        lineas += [
            "# HELP servilibros_duracion_ms Duración de las peticiones (Duration de RED).",
            "# TYPE servilibros_duracion_ms histogram",
        ]
        for (m, r), cubos in sorted(self.cubos.items()):
            base = f'servicio="{s}",metodo="{m}",ruta="{r}"'
            for limite, v in zip(CUBOS_MS, cubos):
                lineas.append(f'servilibros_duracion_ms_bucket{{{base},le="{limite:g}"}} {v}')
            lineas.append(f'servilibros_duracion_ms_bucket{{{base},le="+Inf"}} {self.conteo[(m, r)]}')
            lineas.append(f"servilibros_duracion_ms_sum{{{base}}} {self.suma_ms[(m, r)]:.1f}")
            lineas.append(f"servilibros_duracion_ms_count{{{base}}} {self.conteo[(m, r)]}")
        return "\n".join(lineas) + "\n"


def router_metricas(registro: RegistroRED) -> APIRouter:
    r = APIRouter(tags=["operacion"])

    @r.get("/metrics", response_class=PlainTextResponse)
    async def metricas() -> str:
        return registro.exportar()

    return r
