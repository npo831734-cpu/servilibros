"""Utilidades de prueba: claves, tokens (válidos y maliciosos) y clientes en memoria.

No importa ningún servicio: el conftest raíz la usa ANTES de cargarlos.
"""

from __future__ import annotations

import os
import random
import time
import uuid
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

CLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTRA = rsa.generate_private_key(public_exponent=65537, key_size=2048)  # la del atacante
CLAVE_PUBLICA_PEM = (
    CLAVE.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
KID = "k-pruebas"
ISS = "https://auth.servilibros.local/realms/servilibros"
AUD = "servilibros-api"
LECTOR = "prestamos:leer prestamos:escribir"
BIBLIOTECARIO = "prestamos:leer prestamos:escribir catalogo:admin"


def token(
    sub: str = "ana",
    scope: str = LECTOR,
    aud: str = AUD,
    iss: str = ISS,
    exp_en: int = 300,
    nbf_en: int = 0,
    clave: Any = CLAVE,
    alg: str = "RS256",
    kid: str | None = KID,
) -> str:
    ahora = int(time.time())
    cabecera = {"kid": kid} if kid else {}
    return jwt.encode(
        {"sub": sub, "scope": scope, "aud": aud, "iss": iss,
         "iat": ahora, "nbf": ahora + nbf_en, "exp": ahora + exp_en},
        clave,
        algorithm=alg,
        headers=cabecera,
    )


def auth(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def asgi(app: Any) -> httpx.AsyncClient:
    """Cliente que llama a la app en memoria (sin red)."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://prueba")


def caido() -> httpx.AsyncClient:
    """Cliente cuya dependencia está apagada: toda llamada da ConnectError."""

    def h(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dependencia apagada")

    return httpx.AsyncClient(transport=httpx.MockTransport(h), base_url="http://caido")


def usuario() -> str:
    """Usuario único: las pruebas no se pisan aunque la base PostgreSQL conserve datos."""
    return f"lector-{uuid.uuid4().hex[:10]}"


def codigo_nuevo() -> str:
    return f"SL-{random.randint(100000, 899999)}"  # SL-999999 queda libre: "no existe"


async def libro_de_prueba(app_catalogo: Any, ejemplares: int) -> str:
    """Crea un libro nuevo por la API de catálogo (como lo haría un bibliotecario)."""
    codigo = codigo_nuevo()
    async with asgi(app_catalogo) as c:
        r = await c.post(
            "/v1/catalogo/libros",
            json={"codigo": codigo, "titulo": f"Libro {codigo}", "autor": "Autor de prueba",
                  "anio": 2020, "categoria": "prueba", "ejemplares": ejemplares},
            headers=auth(token(sub="bibliotecaria", scope=BIBLIOTECARIO)),
        )
    assert r.status_code == 201, r.text
    return codigo


def perfil_de_pruebas(tmp: str) -> dict[str, str]:
    """Variables de entorno de las pruebas (las mismas que en Render, con valores de prueba)."""
    return {
        "SL_ENTORNO": "pruebas",
        "SL_SAL_SEUDONIMO": "sal-solo-para-pruebas",
        "SL_NIVEL_LOG": "INFO",
        "SL_JWT_EMISOR": ISS,
        "SL_JWT_AUDIENCIA": AUD,
        "SL_JWT_ALGORITMO": "RS256",
        "SL_JWT_KID": KID,
        "SL_JWT_CLAVE_PUBLICA": CLAVE_PUBLICA_PEM.replace("\n", "\\n"),  # como en Render
        "SL_JWT_TOLERANCIA_S": "30",
        "SL_BD_TIMEOUT_CONEXION_S": "30",
        "SL_BD_POOL_TAMANO": "3",
        "SL_BD_POOL_EXTRA": "2",
        "SL_BD_POOL_RECICLAR_S": "240",
        "SL_BREAKER_UMBRAL": "0.5",
        "SL_BREAKER_MINIMO": "5",
        "SL_BREAKER_VENTANA_S": "30",
        "SL_BREAKER_REPOSO_S": "15",
        "SL_BREAKER_PRUEBAS": "2",
        "SL_RETRY_INTENTOS": "2",
        "SL_RETRY_BASE_MS": "100",
        "SL_RETRY_TOPE_MS": "200",
        "SL_URL_CATALOGO": "catalogo.invalid",  # en pruebas se reemplaza por un cliente en memoria
        "SL_CATALOGO_CONEXION_MS": "100",
        "SL_CATALOGO_LECTURA_MS": "400",
        "SL_CATALOGO_MAX_CONEXIONES": "20",
        "SL_PRESUPUESTO_MS": "1000",
        "SL_MAX_PRESTAMOS_ACTIVOS": "3",
        "SL_DIAS_MAXIMOS": "15",
        "SL_URL_PRESTAMOS": "prestamos.invalid",
        "SL_PRESTAMOS_CONEXION_MS": "100",
        "SL_PRESTAMOS_LECTURA_MS": "400",
        "SL_PRESTAMOS_MAX_CONEXIONES": "50",
        "SL_PRESUPUESTO_PRESTAMOS_MS": "1000",
        "SL_PRESUPUESTO_TOTAL_MS": "1500",
        "SL_EDGE_TIMEOUT_MS": "3000",
        "SL_V0_DEPRECADA_DESDE": "2026-11-30T00:00:00Z",
        "SL_V0_RETIRO": "2027-03-31T23:59:59Z",
    } | {
        "SL_CATALOGO_DATABASE_URL": os.environ.get(
            "SL_CATALOGO_DATABASE_URL", f"sqlite+aiosqlite:///{tmp}/catalogo.db"
        ),
        "SL_PRESTAMOS_DATABASE_URL": os.environ.get(
            "SL_PRESTAMOS_DATABASE_URL", f"sqlite+aiosqlite:///{tmp}/prestamos.db"
        ),
    }
