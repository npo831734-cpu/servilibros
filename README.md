# ServiLibros — préstamo de libros con microservicios, publicado en la nube

Parcial final (tercer corte) de Fundamentos de Arquitectura (1419). Evolución del proyecto
del Parcial 2: el mismo dominio y los mismos servicios, ahora con **PostgreSQL gestionado
(Neon), una base por servicio core**, y publicados en **Render** con HTTPS.

| Servicio | Tipo | Responsabilidad | Base de datos |
|---|---|---|---|
| `servilibros-bff` | compuesto · **punto de entrada** | API de la app del lector y del bibliotecario | ninguna |
| `servilibros-catalogo` | core | Libros y ejemplares (CRUD) | Neon: proyecto `servilibros-catalogo` |
| `servilibros-prestamos` | core | Préstamos, reglas, devolución, anti-BOLA | Neon: proyecto `servilibros-prestamos` |

URLs públicas: ver `docs/ficha_entrega_anexo_A.md`.

## Pruebas

```bash
python -m venv .venv && .venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q                                    # SQLite temporal (72 pruebas; 4 se saltan)
```

Contra **PostgreSQL real** (corre todo, incluidas las 4 pruebas exclusivas de PostgreSQL):

```bash
docker compose up -d db
set SL_CATALOGO_DATABASE_URL=postgresql://postgres:CAMBIEME_clave_local@localhost:5433/catalogo
set SL_PRESTAMOS_DATABASE_URL=postgresql://postgres:CAMBIEME_clave_local@localhost:5433/prestamos
python -m pytest -q -rs
```

GitHub Actions (`.github/workflows/pruebas.yml`) ejecuta ambas corridas en cada push.

## Despliegue (runbook resumido; el completo está en el documento técnico)

1. **Claves JWT** (una sola vez, en el equipo del grupo):
   `python tools/emitir_token.py claves` → copia la clave pública (una línea con `\n`).
   La privada queda en `.claves/` (ignorada por Git). **Nunca se sube.**
2. **Neon**: un proyecto por servicio core (`servilibros-catalogo`, `servilibros-prestamos`),
   región AWS us-east-1, cadena de conexión **sin pooling**.
3. **Render** → New → **Blueprint** → este repositorio (`render.yaml`). Render pide los
   valores `sync: false`: cadenas de Neon, clave pública y URLs de los servicios.
4. Cuando los tres estén *Live*: `python tools/calentar.py <url-catalogo> <url-prestamos> <url-bff>`
5. Demostración: `python scripts/demo.py basico --bff https://servilibros-bff.onrender.com`

| Tarea | Cómo |
|---|---|
| Reiniciar un servicio | Render → servicio → Manual Deploy → *Restart service* |
| Revertir | Render → servicio → Events → despliegue anterior → *Rollback* |
| Calentar antes de sustentar | `python tools/calentar.py ...` (10 min antes; nunca en bucle) |
| Ver logs con trace_id | Render → servicio → Logs (buscar el `trace_id`) |
| Token para el docente | `python tools/emitir_token.py token --sub docente --hasta 2026-12-31` |

## Plan B (Anexo D): el mismo sistema en local con PostgreSQL

```bash
copy .env.example .env        # pegue SL_JWT_CLAVE_PUBLICA
docker compose up -d --build
python scripts/demo.py basico --bff http://localhost:8005
```

## Mapa del código

```
nucleo/        config.py (SecretStr, frozen) · bd.py (Neon/asyncpg, pool_pre_ping) · salud.py
               seguridad.py (JWT RS256 por PEM) · resiliencia.py · telemetria.py · metricas.py
catalogo_service/   modelo.py (tabla libros) · main.py (CRUD)
prestamos_service/  modelo.py (tabla prestamos, índice único parcial) · main.py (anti-BOLA)
bff_lector/         main.py (agregación, degradación, rutas del bibliotecario, /v0 deprecada)
tools/              emitir_token.py · calentar.py
scripts/demo.py     demostración en vivo sobre la URL pública
render.yaml         despliegue como código · .github/workflows/pruebas.yml  CI
docker-compose.yml  plan B local con PostgreSQL 17
```
