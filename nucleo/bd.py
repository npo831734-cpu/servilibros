"""Persistencia: UNA base PostgreSQL por servicio core (SQLAlchemy 2 asíncrono).

- Producción: PostgreSQL gestionado en Neon (driver asyncpg).
- Pruebas locales rápidas: SQLite (aiosqlite). Las mismas pruebas corren contra
  PostgreSQL real cambiando la variable de entorno (ver README y CI).
- Ningún servicio tiene la cadena de conexión de la base de otro.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

log = logging.getLogger("servilibros.bd")


def normalizar_url(url: str, timeout_conexion_s: int) -> tuple[str, dict[str, Any]]:
    """Adapta la cadena que entrega Neon al driver asyncpg.

    Neon entrega:  postgresql://u:p@host/neondb?sslmode=require&channel_binding=require
    asyncpg no entiende `sslmode` ni `channel_binding`: se traducen a `ssl=True`.
    """
    u = make_url(url)
    if u.get_backend_name() != "postgresql":
        return url, {}
    q = dict(u.query)
    sslmode = q.pop("sslmode", None)
    q.pop("channel_binding", None)
    conectar: dict[str, Any] = {
        "timeout": timeout_conexion_s,  # tolera el despertar de Neon
        "statement_cache_size": 0,  # compatible con el pooler de Neon (PgBouncer)
    }
    if sslmode in ("require", "verify-ca", "verify-full"):
        conectar["ssl"] = True
    nueva = u.set(drivername="postgresql+asyncpg", query=q)
    return nueva.render_as_string(hide_password=False), conectar


class BaseDatos:
    def __init__(
        self,
        url: str,
        metadata: Any,
        timeout_conexion_s: int,
        pool_tamano: int,
        pool_extra: int,
        pool_reciclar_s: int,
    ) -> None:
        dsn, conectar = normalizar_url(url, timeout_conexion_s)
        opciones: dict[str, Any] = {"connect_args": conectar}
        if not dsn.startswith("sqlite"):
            opciones.update(
                pool_pre_ping=True,  # descarta conexiones que Neon cerró al dormirse
                pool_recycle=pool_reciclar_s,  # renueva antes del cierre por inactividad
                pool_size=pool_tamano,
                max_overflow=pool_extra,
                pool_timeout=timeout_conexion_s,
            )
        self.motor_nombre = make_url(dsn).get_backend_name()
        self.engine: AsyncEngine = create_async_engine(dsn, **opciones)
        self.fabrica = async_sessionmaker(self.engine, expire_on_commit=False)
        self.metadata = metadata
        self.esquema_listo = False

    async def crear_esquema(self) -> None:
        """Esquema reproducible desde el código: tablas, restricciones e índices."""
        async with self.engine.begin() as c:
            await c.run_sync(self.metadata.create_all)
        self.esquema_listo = True

    async def sesion(self) -> AsyncIterator[AsyncSession]:
        """Dependencia de FastAPI: una sesión por petición."""
        async with self.fabrica() as s:
            yield s

    async def sonda(self) -> bool:
        """Readiness: ¿responde MI base? Si el esquema no se pudo crear al arrancar
        (base dormida o caída), se reintenta aquí sin reiniciar el proceso."""
        if not self.esquema_listo:
            await self.crear_esquema()
        async with self.engine.connect() as c:
            await c.execute(text("SELECT 1"))
        return True

    async def cerrar(self) -> None:
        await self.engine.dispose()

