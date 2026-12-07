"""Modelo de datos de catálogo (base PostgreSQL propia: servilibros-catalogo).

Tabla `libros`:
- codigo (PK): identificador de negocio estable (SL-001). Clave natural: es lo que
  usan préstamos y la app; no hace falta un id artificial.
- CHECK ejemplares >= 0 y año razonable: la base rechaza datos imposibles aunque
  un bug se salte la validación de la API.
- Índices en categoria y autor: son los filtros de búsqueda del catálogo.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def ahora() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Libro(Base):
    __tablename__ = "libros"
    __table_args__ = (
        CheckConstraint("ejemplares >= 0", name="ck_libros_ejemplares_no_negativos"),
        CheckConstraint("anio BETWEEN 1450 AND 2100", name="ck_libros_anio_valido"),
    )

    codigo: Mapped[str] = mapped_column(String(12), primary_key=True)
    titulo: Mapped[str] = mapped_column(String(200))
    autor: Mapped[str] = mapped_column(String(120), index=True)
    anio: Mapped[int] = mapped_column(Integer)
    categoria: Mapped[str] = mapped_column(String(20), index=True)
    ejemplares: Mapped[int] = mapped_column(Integer)
    # timezone=True: PostgreSQL guarda TIMESTAMPTZ (SQLite lo tolera, PostgreSQL no perdona mezclas).
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    actualizado: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=ahora, onupdate=ahora
    )


SEMILLA = [
    ("SL-001", "Cien años de soledad", "Gabriel García Márquez", 1967, "novela", 3),
    ("SL-002", "La vorágine", "José Eustasio Rivera", 1924, "novela", 2),
    ("SL-003", "María", "Jorge Isaacs", 1867, "novela", 2),
    ("SL-004", "Delirio", "Laura Restrepo", 2004, "novela", 1),
    ("SL-005", "El olvido que seremos", "Héctor Abad Faciolince", 2006, "cronica", 2),
    ("SL-006", "Fundamentals of Software Architecture", "Mark Richards y Neal Ford", 2020, "tecnologia", 2),
    ("SL-007", "Building Microservices", "Sam Newman", 2021, "tecnologia", 1),
    ("SL-008", "Release It!", "Michael T. Nygard", 2018, "tecnologia", 1),
]
