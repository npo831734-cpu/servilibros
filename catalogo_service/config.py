from functools import lru_cache

from pydantic import SecretStr

from nucleo.config import AjustesBD, AjustesJWT


class AjustesCatalogo(AjustesJWT, AjustesBD):
    # SOLO la base de catálogo. Este servicio no conoce la cadena de préstamos (B1).
    catalogo_database_url: SecretStr


@lru_cache
def ajustes() -> AjustesCatalogo:
    return AjustesCatalogo()
