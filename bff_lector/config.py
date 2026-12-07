from functools import lru_cache

from pydantic import AwareDatetime, Field, field_validator, model_validator

from nucleo.config import AjustesBreaker, AjustesJWT, AjustesReintento, peor_caso_get_ms, url_servicio


class AjustesBFF(AjustesJWT, AjustesReintento, AjustesBreaker):
    # Dependencia 1: catálogo
    url_catalogo: str
    catalogo_conexion_ms: int = Field(gt=0)
    catalogo_lectura_ms: int = Field(gt=0)
    catalogo_max_conexiones: int = Field(gt=0)
    # Dependencia 2: préstamos
    url_prestamos: str
    prestamos_conexion_ms: int = Field(gt=0)
    prestamos_lectura_ms: int = Field(gt=0)
    prestamos_max_conexiones: int = Field(gt=0)
    # Lectura de un POST a préstamos = presupuesto que se le concede a préstamos.
    presupuesto_prestamos_ms: int = Field(gt=0)
    # Presupuesto total del BFF y del padre (la plataforma: proxy de Render).
    presupuesto_total_ms: int = Field(gt=0)
    edge_timeout_ms: int = Field(gt=0)
    # Ruta antigua /v0: cuándo se deprecó y cuándo se retira (C4).
    v0_deprecada_desde: AwareDatetime  # con zona horaria, p. ej. ...Z
    v0_retiro: AwareDatetime

    @field_validator("url_catalogo", "url_prestamos")
    @classmethod
    def _normalizar_url(cls, v: str) -> str:
        return url_servicio(v)

    def peores_casos_ms(self) -> dict[str, int]:
        r = (self.retry_intentos, self.retry_base_ms, self.retry_tope_ms)
        return {
            "GET catalogo": peor_caso_get_ms(self.catalogo_conexion_ms, self.catalogo_lectura_ms, *r),
            "GET prestamos": peor_caso_get_ms(self.prestamos_conexion_ms, self.prestamos_lectura_ms, *r),
            "POST prestamos": self.prestamos_conexion_ms + self.presupuesto_prestamos_ms,
        }

    @model_validator(mode="after")
    def _invariante_de_tiempo(self) -> "AjustesBFF":
        # A4: ningún hijo (en su peor caso) supera al padre, y el padre cabe en el abuelo.
        # Si alguien sube un timeout y rompe la cadena, el BFF NO arranca.
        for salto, ms in self.peores_casos_ms().items():
            if ms > self.presupuesto_total_ms:
                raise ValueError(
                    f"Presupuesto violado: {salto} {ms} ms > BFF {self.presupuesto_total_ms} ms"
                )
        if self.presupuesto_total_ms >= self.edge_timeout_ms:
            raise ValueError("Presupuesto violado: el BFF debe responder antes que el timeout del edge")
        return self


@lru_cache
def ajustes() -> AjustesBFF:
    return AjustesBFF()
