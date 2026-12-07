"""Perfil de configuración para las pruebas. Se carga ANTES de importar los servicios.

Por defecto las bases son SQLite temporales. Para correr TODA la suite contra
PostgreSQL real basta con definir las dos cadenas antes de pytest:

    SL_CATALOGO_DATABASE_URL=postgresql://...   SL_PRESTAMOS_DATABASE_URL=postgresql://...
    python -m pytest -q

(Así lo hace el flujo de GitHub Actions, con un PostgreSQL 17 de verdad.)
"""

import os
import pathlib
import sys
import tempfile

RAIZ = pathlib.Path(__file__).parent
sys.path.insert(0, str(RAIZ))

from tests.helpers import perfil_de_pruebas  # noqa: E402

_tmp = pathlib.Path(tempfile.mkdtemp(prefix="servilibros-pruebas-")).as_posix()
os.environ.update(perfil_de_pruebas(_tmp))  # pisa cualquier .env local: pruebas deterministas
os.environ.pop("OTEL_EXPORTER_OTLP_ENDPOINT", None)
