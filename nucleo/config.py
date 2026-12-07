"""Configuración externalizada, tipada e inmutable (Twelve-Factor, factor III).

Reglas de ServiLibros:
- Prefijo de variables: SL_  (ServiLibros).
- Un campo SIN valor por defecto es OBLIGATORIO: si falta, pydantic lanza
  ValidationError y el servicio NO arranca.
- frozen=True: nadie puede mutar la configuración en tiempo de ejecución.
- SecretStr: la cadena de conexión (lleva la contraseña) y la sal no salen en logs.
- En producción (Render) los valores viven en las variables de entorno de cada
  servicio; en el repositorio solo hay .env.example con valores evidentes.
"""

from __future__ import annotations

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PREFIJO = "SL_"


class AjustesBase(BaseSettings):
    """Lo que necesita CUALQUIER servicio de ServiLibros."""

    model_config = SettingsConfigDict(
        env_prefix=PREFIJO,
        env_file=".env",
        frozen=True,
        extra="ignore",
    )

    entorno: str = Field(pattern=r"^(dev|pruebas|prod)$")
    # Sal para seudonimizar el `sub` del usuario en los logs (Ley 1581 de 2012).
    sal_seudonimo: SecretStr
    nivel_log: str = "INFO"

    @model_validator(mode="after")
    def _sin_secretos_de_ejemplo_en_prod(self) -> "AjustesBase":
        if self.entorno == "prod":
            for nombre, valor in self:
                if isinstance(valor, SecretStr) and valor.get_secret_value().startswith(
                    "CAMBIEME"
                ):
                    raise ValueError(f"{nombre}: secreto de ejemplo en prod")
        return self


class AjustesJWT(AjustesBase):
    """Validación de tokens. La clave PÚBLICA llega por variable de entorno (PEM).

    La clave privada nunca está en los servicios: solo la tiene el emisor
    (tools/emitir_token.py, en el equipo del grupo, carpeta .claves/ ignorada por Git).
    """

    jwt_emisor: str  # iss esperado
    jwt_audiencia: str  # aud esperado
    jwt_algoritmo: str = Field(pattern=r"^(RS256|RS384|RS512)$")
    jwt_kid: str  # kid con el que firma el emisor; otro kid -> 401
    jwt_clave_publica: str  # PEM; en Render se pega en una línea con \n
    jwt_tolerancia_s: int = Field(ge=0, le=120)

    @field_validator("jwt_clave_publica")
    @classmethod
    def _pem_en_una_linea(cls, v: str) -> str:
        v = v.strip().replace("\\n", "\n")
        if not v.startswith("-----BEGIN PUBLIC KEY-----"):
            raise ValueError("SL_JWT_CLAVE_PUBLICA debe ser un PEM de clave pública")
        return v


class AjustesBD(BaseSettings):
    """Tolerancia a la base gratuita que se duerme (B4)."""

    model_config = SettingsConfigDict(
        env_prefix=PREFIJO, env_file=".env", frozen=True, extra="ignore"
    )

    bd_timeout_conexion_s: int = Field(gt=0)  # Neon tarda en despertar
    bd_pool_tamano: int = Field(ge=1)
    bd_pool_extra: int = Field(ge=0)
    bd_pool_reciclar_s: int = Field(gt=0)  # renovar antes de que Neon la cierre


class AjustesReintento(BaseSettings):
    """Retry (D2). Solo lo usa el BFF: es la ÚNICA capa que reintenta."""

    model_config = SettingsConfigDict(
        env_prefix=PREFIJO, env_file=".env", frozen=True, extra="ignore"
    )

    retry_intentos: int = Field(ge=1, le=5)
    retry_base_ms: int = Field(gt=0)
    retry_tope_ms: int = Field(gt=0)


class AjustesBreaker(BaseSettings):
    """Circuit breaker (D3). Lo usa todo el que llame a otro servicio."""

    model_config = SettingsConfigDict(
        env_prefix=PREFIJO, env_file=".env", frozen=True, extra="ignore"
    )

    breaker_umbral: float = Field(gt=0, le=1)
    breaker_minimo: int = Field(ge=1)
    breaker_ventana_s: float = Field(gt=0)
    breaker_reposo_s: float = Field(gt=0)
    breaker_pruebas: int = Field(ge=1)


def url_servicio(v: str) -> str:
    """Acepta 'https://x.onrender.com' o solo 'x.onrender.com' (se asume HTTPS)."""
    v = v.strip().rstrip("/")
    return v if v.startswith(("http://", "https://")) else f"https://{v}"


def peor_caso_get_ms(
    conexion_ms: int,
    lectura_ms: int,
    intentos: int,
    base_ms: int,
    tope_ms: int,
) -> int:
    """Peor tiempo de una llamada con reintentos.

    intentos x (conexión + lectura) + suma de las esperas máximas entre intentos.
    La espera n-ésima es como mucho min(tope, base * 2^n) (jitter completo: 0..ese valor).
    """
    esperas = sum(min(tope_ms, base_ms * 2**n) for n in range(intentos - 1))
    return intentos * (conexion_ms + lectura_ms) + esperas
