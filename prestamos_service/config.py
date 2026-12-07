from functools import lru_cache

from pydantic import Field, SecretStr, field_validator, model_validator

from nucleo.config import AjustesBD, AjustesBreaker, AjustesJWT, url_servicio


class AjustesPrestamos(AjustesJWT, AjustesBD, AjustesBreaker):
    # SOLO la base de préstamos. No tiene credenciales de la base de catálogo (B1):
    # lo que necesita de catálogo lo pide por su API.
    prestamos_database_url: SecretStr
    url_catalogo: str
    catalogo_conexion_ms: int = Field(gt=0)
    catalogo_lectura_ms: int = Field(gt=0)
    catalogo_max_conexiones: int = Field(gt=0)
    # Presupuesto que el padre (BFF) le concede a préstamos para crear un préstamo.
    presupuesto_ms: int = Field(gt=0)
    # Reglas de negocio
    max_prestamos_activos: int = Field(ge=1)
    dias_maximos: int = Field(ge=1)

    @field_validator("url_catalogo")
    @classmethod
    def _normalizar_url(cls, v: str) -> str:
        return url_servicio(v)

    @model_validator(mode="after")
    def _invariante_de_tiempo(self) -> "AjustesPrestamos":
        # El peor caso del hijo (catálogo, sin reintentos) cabe en el presupuesto propio.
        hijo = self.catalogo_conexion_ms + self.catalogo_lectura_ms
        if hijo >= self.presupuesto_ms:
            raise ValueError(
                f"Presupuesto violado: catálogo {hijo} ms >= préstamos {self.presupuesto_ms} ms"
            )
        return self


@lru_cache
def ajustes() -> AjustesPrestamos:
    return AjustesPrestamos()
