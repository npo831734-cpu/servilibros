"""Emisor de tokens de ServiLibros (simula al servidor de identidad).

    python tools/emitir_token.py claves
        Crea .claves/privada.pem y .claves/publica.pem (ignoradas por Git) e imprime
        la clave PÚBLICA en una sola línea para la variable SL_JWT_CLAVE_PUBLICA.

    python tools/emitir_token.py token --sub ana
    python tools/emitir_token.py token --sub carla --rol bibliotecario
    python tools/emitir_token.py token --sub docente --hasta 2026-12-31
        Imprime un token RS256 firmado con la clave privada.

La clave PRIVADA nunca se sube ni se entrega: al docente solo se le da el token firmado.
"""

from __future__ import annotations

import argparse
import pathlib
import time
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

RAIZ = pathlib.Path(__file__).resolve().parent.parent
DIR = RAIZ / ".claves"
PRIV = DIR / "privada.pem"
PUB = DIR / "publica.pem"

EMISOR = "https://auth.servilibros.local/realms/servilibros"
AUDIENCIA = "servilibros-api"
KID = "servilibros-1"
ROLES = {
    "lector": "prestamos:leer prestamos:escribir",
    "bibliotecario": "prestamos:leer prestamos:escribir catalogo:admin",
}
COLOMBIA = timezone(timedelta(hours=-5))


def crear_claves() -> None:
    if PRIV.exists():
        print(f"Ya existe {PRIV}. Bórrela a mano si de verdad quiere rotar la clave.")
    else:
        DIR.mkdir(exist_ok=True)
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        PRIV.write_bytes(
            k.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        PUB.write_bytes(
            k.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )
    una_linea = PUB.read_text().strip().replace("\n", "\\n")
    print("Pegue esto en SL_JWT_CLAVE_PUBLICA de los TRES servicios en Render:\n")
    print(una_linea)


def emitir(
    sub: str,
    scope: str,
    segundos: int,
    aud: str = AUDIENCIA,
    iss: str = EMISOR,
    kid: str = KID,
) -> str:
    ahora = int(time.time())
    return jwt.encode(
        {"sub": sub, "scope": scope, "aud": aud, "iss": iss,
         "iat": ahora, "nbf": ahora, "exp": ahora + segundos},
        PRIV.read_text(),
        algorithm="RS256",
        headers={"kid": kid},
    )


def segundos_hasta(fecha: str) -> int:
    """'2026-12-31' -> segundos hasta el 31/12/2026 23:59:59 hora de Colombia."""
    fin = datetime.strptime(fecha, "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=COLOMBIA)
    return int(fin.timestamp() - time.time())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("claves")
    t = sp.add_parser("token")
    t.add_argument("--sub", default="ana")
    t.add_argument("--rol", choices=sorted(ROLES), default="lector")
    t.add_argument("--scope", help="scopes a mano (anula --rol)")
    t.add_argument("--minutos", type=int, default=60)
    t.add_argument("--hasta", help="fecha AAAA-MM-DD (p. ej. 2026-12-31 para el docente)")
    a = ap.parse_args()
    if a.cmd == "claves":
        crear_claves()
    else:
        if not PRIV.exists():
            raise SystemExit("Primero: python tools/emitir_token.py claves")
        seg = segundos_hasta(a.hasta) if a.hasta else a.minutos * 60
        print(emitir(a.sub, a.scope if a.scope is not None else ROLES[a.rol], seg))
