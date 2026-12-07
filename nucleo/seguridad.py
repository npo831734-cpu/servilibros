"""Validación completa de JWT y autorización por scopes (+ base para anti-BOLA).

En el plan gratuito los servicios core TAMBIÉN son públicos: por eso cada uno valida
el token por su cuenta (confianza cero), no solo el BFF.

Pasos de validación (todos deben pasar; si uno falla -> 401 genérico):
 1. Hay cabecera Authorization: Bearer <token>.
 2. El `alg` de la cabecera es EXACTAMENTE el fijado en el servidor (adiós `alg: none`
    y adiós confusión RS256/HS256). El algoritmo nunca se toma del token.
 3. La cabecera trae `kid` y es el kid conocido del emisor.
 4. La firma es válida con la clave PÚBLICA de ese kid (llega por variable de entorno).
 5. `iss` es nuestro emisor.
 6. `aud` es nuestra audiencia.
 7. `exp` y `nbf` vigentes, con tolerancia de reloj configurada.
 8. Claims obligatorios presentes: exp, iat, nbf, iss, aud, sub.
Después, autorización: los scopes del token deben cubrir los del endpoint (si no, 403).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import jwt
from fastapi import HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, SecurityScopes
from pydantic import BaseModel, ConfigDict

from nucleo.config import AjustesJWT
from nucleo.telemetria import seudonimo

bearer = HTTPBearer(auto_error=False)  # sin token respondemos 401 nosotros

ProveedorClave = Callable[[str], Any]


@lru_cache
def ajustes_jwt() -> AjustesJWT:
    return AjustesJWT()


def _clave_desde_entorno(kid: str) -> Any:
    cfg = ajustes_jwt()
    if kid != cfg.jwt_kid:
        raise KeyError(kid)
    return cfg.jwt_clave_publica


_proveedor: ProveedorClave = _clave_desde_entorno


def fijar_proveedor_clave(p: ProveedorClave | None) -> None:
    """Las pruebas inyectan aquí su propia clave pública. None = la del entorno."""
    global _proveedor
    _proveedor = p or _clave_desde_entorno


class Identidad(BaseModel):
    model_config = ConfigDict(frozen=True)
    sub: str
    scopes: frozenset[str] = frozenset()


def decodificar(token: str) -> dict[str, Any]:
    cfg = ajustes_jwt()
    cabecera = jwt.get_unverified_header(token)  # solo para leer alg y kid, NO se confía
    if cabecera.get("alg") != cfg.jwt_algoritmo:  # paso 2
        raise jwt.InvalidAlgorithmError("algoritmo no permitido")
    kid = cabecera.get("kid")
    if not kid:  # paso 3
        raise jwt.InvalidTokenError("token sin kid")
    try:
        clave = _proveedor(str(kid))
    except jwt.PyJWTError:
        raise
    except Exception as exc:  # kid desconocido
        raise jwt.InvalidKeyError("clave no disponible para ese kid") from exc
    return jwt.decode(  # pasos 4 a 8
        token,
        clave,
        algorithms=[cfg.jwt_algoritmo],
        audience=cfg.jwt_audiencia,
        issuer=cfg.jwt_emisor,
        leeway=cfg.jwt_tolerancia_s,
        options={"require": ["exp", "iat", "nbf", "iss", "aud", "sub"]},
    )


def _no_autenticado() -> HTTPException:
    # Mensaje genérico: no revelamos si falló la firma, el emisor o la expiración.
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Token ausente o inválido",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def identidad_actual(
    alcances: SecurityScopes,
    request: Request,
    cred: HTTPAuthorizationCredentials | None = Security(bearer),
) -> Identidad:
    if cred is None or not cred.credentials:
        raise _no_autenticado()  # 401: no sé quién eres
    try:
        claims = await asyncio.to_thread(decodificar, cred.credentials)
    except jwt.PyJWTError as exc:
        raise _no_autenticado() from exc
    otorgados = frozenset(str(claims.get("scope", "")).split())
    faltan = set(alcances.scopes) - otorgados
    if faltan:
        # 403: sé quién eres, pero no te alcanza.
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Faltan scopes: {sorted(faltan)}")
    request.state.usuario = seudonimo(str(claims["sub"]))  # para el log de acceso
    return Identidad(sub=str(claims["sub"]), scopes=otorgados)
