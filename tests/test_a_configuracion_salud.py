"""A3 secretos/configuración · A4 salud · B4 tolerancia de la base · presupuesto de tiempo."""

import os

import pytest
from pydantic import ValidationError

import catalogo_service.main as catalogo
import prestamos_service.main as prestamos
from bff_lector.config import AjustesBFF
from catalogo_service.config import AjustesCatalogo
from catalogo_service.modelo import Base as BaseCatalogo
from nucleo.bd import BaseDatos, normalizar_url
from nucleo.config import url_servicio
from prestamos_service.config import AjustesPrestamos
from tests.helpers import asgi, caido


# ---------------------------------------------------------------- A3: configuración y secretos
def test_config_sale_del_entorno_es_inmutable_y_oculta_secretos(monkeypatch):
    monkeypatch.setenv("SL_CATALOGO_DATABASE_URL", "postgresql://u:s3creto@host/bd")
    a = AjustesCatalogo(_env_file=None)
    assert "s3creto" not in repr(a) and "s3creto" not in str(a)  # SecretStr
    assert a.catalogo_database_url.get_secret_value().endswith("@host/bd")
    with pytest.raises(ValidationError):
        a.entorno = "prod"  # frozen=True


@pytest.mark.parametrize(
    "variable", ["SL_CATALOGO_DATABASE_URL", "SL_JWT_CLAVE_PUBLICA", "SL_JWT_AUDIENCIA", "SL_SAL_SEUDONIMO"]
)
def test_sin_variable_obligatoria_el_servicio_no_arranca(monkeypatch, variable):
    monkeypatch.delenv(variable)
    with pytest.raises(ValidationError):
        AjustesCatalogo(_env_file=None)


def test_cada_servicio_core_solo_conoce_su_propia_base():
    # B1: los ajustes de catálogo no tienen campo para la base de préstamos, y al revés.
    assert "prestamos_database_url" not in AjustesCatalogo.model_fields
    assert "catalogo_database_url" not in AjustesPrestamos.model_fields


def test_en_prod_se_rechaza_un_secreto_de_ejemplo(monkeypatch):
    monkeypatch.setenv("SL_ENTORNO", "prod")
    monkeypatch.setenv("SL_SAL_SEUDONIMO", "CAMBIEME_sal_de_ejemplo")
    with pytest.raises(ValidationError):
        AjustesCatalogo(_env_file=None)


def test_clave_publica_en_una_linea_como_en_render():
    a = AjustesCatalogo(_env_file=None)
    assert a.jwt_clave_publica.startswith("-----BEGIN PUBLIC KEY-----\n")  # el \n se restauró


def test_url_de_render_sin_esquema_se_asume_https():
    assert url_servicio("servilibros-catalogo.onrender.com/") == "https://servilibros-catalogo.onrender.com"
    assert url_servicio("http://localhost:8001") == "http://localhost:8001"


# ---------------------------------------------------------------- presupuesto de tiempo
def test_la_configuracion_respeta_el_presupuesto_de_tiempo():
    a = AjustesBFF(_env_file=None)
    assert max(a.peores_casos_ms().values()) <= a.presupuesto_total_ms < a.edge_timeout_ms


def test_si_un_hijo_supera_el_presupuesto_del_padre_no_arranca(monkeypatch):
    monkeypatch.setenv("SL_CATALOGO_LECTURA_MS", "2000")
    with pytest.raises(ValidationError, match="Presupuesto violado"):
        AjustesBFF(_env_file=None)


def test_los_valores_de_produccion_cumplen_el_presupuesto(monkeypatch):
    # Los mismos números de render.yaml (plan gratuito, despertar de ~1 min).
    for k, v in {
        "SL_CATALOGO_CONEXION_MS": "10000", "SL_CATALOGO_LECTURA_MS": "60000",
        "SL_PRESTAMOS_CONEXION_MS": "10000", "SL_PRESTAMOS_LECTURA_MS": "60000",
        "SL_PRESUPUESTO_PRESTAMOS_MS": "85000", "SL_PRESUPUESTO_TOTAL_MS": "150000",
        "SL_EDGE_TIMEOUT_MS": "300000", "SL_RETRY_BASE_MS": "500", "SL_RETRY_TOPE_MS": "2000",
    }.items():
        monkeypatch.setenv(k, v)
    a = AjustesBFF(_env_file=None)
    assert a.peores_casos_ms() == {"GET catalogo": 140500, "GET prestamos": 140500, "POST prestamos": 95000}


# ---------------------------------------------------------------- B4: cadena de Neon
def test_cadena_de_neon_se_adapta_a_asyncpg():
    dsn, conectar = normalizar_url(
        "postgresql://u:p@ep-x.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require", 30
    )
    assert dsn.startswith("postgresql+asyncpg://u:p@ep-x")
    assert "sslmode" not in dsn and "channel_binding" not in dsn
    assert conectar["ssl"] is True and conectar["timeout"] == 30


def test_sqlite_no_se_toca():
    assert normalizar_url("sqlite+aiosqlite:///./x.db", 30) == ("sqlite+aiosqlite:///./x.db", {})


# ---------------------------------------------------------------- A4: sondas
async def test_tres_sondas_diferenciadas():
    async with asgi(catalogo.app) as c:
        assert (await c.get("/health/live")).json() == {"status": "alive"}
        assert (await c.get("/health/startup")).json() == {"status": "started"}
        r = await c.get("/health/ready")
        assert r.status_code == 200 and r.json()["recursos"] == {"bd_catalogo": True}


async def test_base_propia_inaccesible_ready_503_y_live_200(monkeypatch, tmp_path):
    # Cadena errónea: carpeta que no existe -> la base no responde.
    rota = BaseDatos(f"sqlite+aiosqlite:///{(tmp_path / 'no' / 'existe' / 'x.db').as_posix()}",
                     BaseCatalogo.metadata, 5, 1, 0, 240)
    monkeypatch.setattr(catalogo, "db", rota)
    async with asgi(catalogo.app) as c:
        assert (await c.get("/health/live")).status_code == 200  # el proceso sigue vivo
        r = await c.get("/health/ready")
        assert r.status_code == 503 and r.json()["recursos"] == {"bd_catalogo": False}
    await rota.cerrar()


async def test_ready_de_prestamos_no_depende_de_catalogo(monkeypatch):
    monkeypatch.setattr(prestamos, "http_catalogo", caido())
    async with asgi(prestamos.app) as c:
        assert (await c.get("/health/ready")).status_code == 200


def test_motor_en_uso_se_informa():
    # Ayuda a leer la salida de pytest: ¿esta corrida usó SQLite o PostgreSQL real?
    esperado = "postgresql" if os.environ["SL_CATALOGO_DATABASE_URL"].startswith("postgres") else "sqlite"
    assert catalogo.db.motor_nombre == esperado
