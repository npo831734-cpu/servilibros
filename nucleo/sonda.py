"""Sonda para el HEALTHCHECK de Compose y utilidad de diagnóstico.

    python -m nucleo.sonda 8001                    -> /health/ready (sale con 1 si no 200)
    python -m nucleo.sonda 8005 /operacion/breakers -> imprime el cuerpo (estado del breaker)

Usa solo la biblioteca estándar: no depende de nada que pueda estar roto.
"""

import sys
import urllib.error
import urllib.request

puerto = sys.argv[1] if len(sys.argv) > 1 else "8000"
ruta = sys.argv[2] if len(sys.argv) > 2 else "/health/ready"
try:
    with urllib.request.urlopen(f"http://localhost:{puerto}{ruta}", timeout=2) as r:
        if len(sys.argv) > 2:
            print(r.read().decode())
except urllib.error.HTTPError as e:
    print(f"{e.code} {e.read().decode()}", file=sys.stderr)
    sys.exit(1)
except Exception as e:
    print(f"sonda fallida: {type(e).__name__}", file=sys.stderr)
    sys.exit(1)
