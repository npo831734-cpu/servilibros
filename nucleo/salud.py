"""B2 — Tres sondas, tres preguntas distintas.

- /health/live    ¿el proceso está vivo y no colgado?   Nunca mira nada externo.
- /health/startup ¿terminó de arrancar (BD creada, datos semilla cargados)?
- /health/ready   ¿puedo recibir tráfico AHORA?          Solo recursos PROPIOS.

La readiness NUNCA consulta otros servicios ni proveedores externos: si préstamos
dependiera de catálogo para estar "ready", una caída de catálogo sacaría también a
préstamos del balanceo y una degradación parcial se volvería caída total.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Response, status

Sonda = Callable[[], Awaitable[bool]]


class EstadoArranque:
    def __init__(self) -> None:
        self.arrancado = False


def router_salud(
    sondas_propias: dict[str, Sonda] | None = None,
    estado: EstadoArranque | None = None,
) -> APIRouter:
    r = APIRouter(tags=["operacion"])
    est = estado or EstadoArranque()

    @r.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "alive"}

    @r.get("/health/startup")
    async def startup(resp: Response) -> dict[str, str]:
        if not est.arrancado:
            resp.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "starting"}
        return {"status": "started"}

    @r.get("/health/ready")
    async def ready(resp: Response) -> dict[str, object]:
        detalle: dict[str, bool] = {}
        for nombre, sonda in (sondas_propias or {}).items():
            try:
                detalle[nombre] = bool(await sonda())
            except Exception:  # cualquier fallo de MI recurso = no estoy listo
                detalle[nombre] = False
        if not est.arrancado or not all(detalle.values()):
            resp.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "arrancado": est.arrancado, "recursos": detalle}
        return {"status": "ready", "recursos": detalle}

    return r
