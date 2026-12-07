"""Modelo de datos de préstamos (base PostgreSQL propia: servilibros-prestamos).

Tabla `prestamos`:
- id (PK autoincremental).
- dueno: el `sub` del token. Índice (dueno, estado): "mis préstamos activos" es la
  consulta más frecuente.
- codigo_libro: referencia LÓGICA a catálogo. NO hay clave foránea: son bases
  distintas; la existencia del libro se valida llamando a la API de catálogo.
- Índice (codigo_libro, estado): contar ejemplares prestados de un libro.
- Índice ÚNICO PARCIAL (dueno, codigo_libro) WHERE estado = 'ACTIVO': un lector no
  puede tener dos préstamos activos del mismo libro, aunque dos peticiones lleguen a
  la vez. La regla la garantiza la base, no solo el código.
- CHECK de estado, de días y de fechas coherentes.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def ahora() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


ACTIVO = "ACTIVO"
DEVUELTO = "DEVUELTO"


class Prestamo(Base):
    __tablename__ = "prestamos"
    __table_args__ = (
        CheckConstraint("estado IN ('ACTIVO', 'DEVUELTO')", name="ck_prestamos_estado"),
        CheckConstraint("dias BETWEEN 1 AND 60", name="ck_prestamos_dias"),
        CheckConstraint("vence > creado", name="ck_prestamos_vence_despues"),
        Index("ix_prestamos_dueno_estado", "dueno", "estado"),
        Index("ix_prestamos_libro_estado", "codigo_libro", "estado"),
        Index(
            "ux_prestamos_activo_por_lector_y_libro",
            "dueno",
            "codigo_libro",
            unique=True,
            postgresql_where=text("estado = 'ACTIVO'"),
            sqlite_where=text("estado = 'ACTIVO'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dueno: Mapped[str] = mapped_column(String(80))
    codigo_libro: Mapped[str] = mapped_column(String(12))
    dias: Mapped[int] = mapped_column(Integer)
    estado: Mapped[str] = mapped_column(String(10), default=ACTIVO)
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    vence: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    devuelto: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
