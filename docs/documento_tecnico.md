---
title: "ServiLibros — Documento técnico del parcial final"
subtitle: "Despliegue en la nube con bases de datos funcionales · Fundamentos de Arquitectura (1419) · Tercer corte (50 %)"
author: "Grupo G07 · Nicolás Ponce de León (trabajo individual) · npo831734@gmail.com"
date: "7 de diciembre de 2026"
lang: es
---

# 1. Resumen

**Dominio.** ServiLibros es el sistema de préstamo de libros de una biblioteca. El **lector** consulta el catálogo y pide libros prestados; el **bibliotecario** administra el catálogo. Un libro tiene *N* ejemplares y no se presta si todos están prestados; cada lector tiene máximo 3 préstamos activos de hasta 15 días.

**Evolución desde el Parcial 2.** Se conservan los dos servicios core (catálogo y préstamos), el BFF y los requerimientos no funcionales. Cambia la puesta en producción: cada servicio core tiene ahora su **propia base PostgreSQL gestionada en Neon**, los tres servicios están **publicados en Render con HTTPS**, la clave pública del JWT llega por variable de entorno y el repositorio tiene integración continua.

| | |
|---|---|
| **Punto de entrada (BFF)** | <https://servilibros-bff.onrender.com> |
| **Catálogo (core)** | <https://servilibros-catalogo.onrender.com> |
| **Préstamos (core)** | <https://servilibros-prestamos.onrender.com> |
| **Repositorio** | <https://github.com/npo831734-cpu/servilibros> · etiqueta `entrega-final` |
| **Bases de datos** | Neon (PostgreSQL 17, AWS us-east-1): proyectos `servilibros-catalogo` y `servilibros-prestamos` |

# 2. Arquitectura final

![C4 nivel 2 — contenedores desplegados (fuente: docs/c4_contenedores.mmd)](c4_contenedores.png){width=82%}

| Servicio | Tipo | Responsabilidad | Base propia |
|---|---|---|---|
| `servilibros-bff` | **Compuesto** (punto de entrada) | API a la medida de la app: agrega catálogo y préstamos en paralelo, degrada de forma declarada, enruta la administración del catálogo | Ninguna |
| `servilibros-catalogo` | **Core** | Libros y número de ejemplares; CRUD completo | Neon `servilibros-catalogo`, tabla `libros` |
| `servilibros-prestamos` | **Core** | Préstamos por lector, reglas de negocio, devolución, anti-BOLA | Neon `servilibros-prestamos`, tabla `prestamos` |

**Rutas públicas del punto de entrada (el cliente solo necesita la URL del BFF).**

| Método y ruta | Scope | Descripción |
|---|---|---|
| `GET /v1/lector/inicio` | `prestamos:leer` | Catálogo (crítico) + mis préstamos (opcional) |
| `GET /v1/lector/prestamos` | `prestamos:leer` | Mis préstamos (crítico) + títulos del catálogo (opcional) |
| `POST /v1/lector/prestamos` | `prestamos:escribir` | Pedir un libro |
| `GET /v1/lector/prestamos/{id}` | `prestamos:leer` | Ver un préstamo propio (ajeno → 404) |
| `POST /v1/lector/prestamos/{id}/devolucion` | `prestamos:escribir` | Devolver |
| `POST · PATCH · DELETE /v1/biblioteca/libros[/{codigo}]` | `catalogo:admin` | Administración del catálogo |
| `GET /v0/lector/inicio` | `prestamos:leer` | Versión antigua: cabeceras `Deprecation`, `Sunset` y `Link` |

**Versionado.** Todas las rutas llevan `/v1`. La `/v0` sigue funcionando pero anuncia su retiro (`Sunset: 31 Mar 2027`) y apunta a la sucesora.

**Diferencia con el Parcial 2.** En el plan gratuito no hay red privada ni edge propio: Render termina el HTTPS y los servicios core **también son públicos**. Por eso cada core valida el JWT por su cuenta (confianza cero) y la lectura pública se limita al catálogo, que no es dato de ningún usuario.

# 3. Diagrama de despliegue

![Despliegue: Render (servicios) + Neon (bases) + GitHub (código y CI). Fuente: docs/despliegue.mmd](despliegue.png){width=100%}

**Variables de entorno por servicio (sin valores).** (S) = secreto, solo en el panel de Render (`sync: false` en `render.yaml`).

| Variable | BFF | Catálogo | Préstamos |
|---|:-:|:-:|:-:|
| `SL_CATALOGO_DATABASE_URL` (S) | — | ✔ | — |
| `SL_PRESTAMOS_DATABASE_URL` (S) | — | — | ✔ |
| `SL_JWT_CLAVE_PUBLICA` (PEM en una línea) | ✔ | ✔ | ✔ |
| `SL_SAL_SEUDONIMO` (S) (generada por Render) | ✔ | ✔ | ✔ |
| `SL_URL_CATALOGO` / `SL_URL_PRESTAMOS` | ✔ / ✔ | — | ✔ / — |
| `SL_JWT_EMISOR · AUDIENCIA · ALGORITMO · KID · TOLERANCIA_S` | ✔ | ✔ | ✔ |
| `SL_BD_TIMEOUT_CONEXION_S · POOL_TAMANO · POOL_EXTRA · POOL_RECICLAR_S` | — | ✔ | ✔ |
| Timeouts, presupuesto, retry (`SL_RETRY_*`) y breaker (`SL_BREAKER_*`) | ✔ | — | breaker y timeouts |
| `SL_ENTORNO=prod`, reglas (`SL_MAX_PRESTAMOS_ACTIVOS`, `SL_DIAS_MAXIMOS`), `SL_V0_*` | ✔ | ✔ | ✔ |

**B1 verificable:** ningún servicio tiene la cadena de la base de otro; el BFF no tiene ninguna. Una prueba automatizada lo comprueba sobre `render.yaml` y sobre las clases de configuración.

# 4. Modelo de datos

![Entidad-relación: dos bases independientes, unidas solo por la API (fuente: docs/modelo_er.mmd)](modelo_er.png){width=46%}

**Catálogo — `libros`.** `codigo` es la clave primaria natural (identificador de negocio estable que usan préstamos y la app). `CHECK (ejemplares >= 0)` y `CHECK (anio BETWEEN 1450 AND 2100)`: la base rechaza datos imposibles aunque un error se salte la validación de la API. Índices en `categoria` y `autor`, que son los filtros de búsqueda. La siembra es idempotente: un redespliegue no duplica libros.

**Préstamos — `prestamos`.** `id` autoincremental. `codigo_libro` es una **referencia lógica sin clave foránea**: son bases distintas, y la existencia del libro se valida llamando a la API de catálogo. Índices `(dueno, estado)` para "mis préstamos activos" y `(codigo_libro, estado)` para contar ejemplares prestados. **Índice único parcial** `(dueno, codigo_libro) WHERE estado = 'ACTIVO'`: un lector no puede tener dos préstamos activos del mismo libro, aunque dos peticiones lleguen a la vez. CHECK de estado, de días (1–60) y de fechas (`vence > creado`). Las fechas son `TIMESTAMPTZ`. Al crear un préstamo se toma un `pg_advisory_xact_lock` por libro, para que dos lectores no se lleven el último ejemplar.

**Esquema reproducible.** Las tablas, restricciones e índices se crean desde el código al arrancar (`metadata.create_all`, idempotente). Para cambios futuros de esquema se usarían migraciones con Alembic.

**Tolerancia a la base que se duerme (B4).** Neon suspende el cómputo a los 5 minutos de inactividad. `nucleo/bd.py` traduce la cadena de Neon a asyncpg (`sslmode` → `ssl=True`), usa `timeout` de conexión de 30 s, `pool_pre_ping=True` (descarta conexiones muertas), `pool_recycle=240 s` (renueva antes del cierre) y un pool pequeño (3 + 2). Si la base no responde al arrancar, el proceso sigue vivo, `/health/ready` da 503 y la sonda reintenta crear el esquema. Los errores de base se traducen a **503** (nunca 500) y los de integridad a **409**.

**CRUD y códigos (B3).** Catálogo: crear (201/409/422), leer (200/404), actualizar con PATCH parcial (200/404/422) y eliminar (204/404). Préstamos: crear (201; 404 si el libro no existe; 409 por reglas; 422 por cuerpo inválido o plazo excesivo), leer (200/404) y devolver (200/404/409).

# 5. Resiliencia en el plan gratuito

| Parámetro | Valor | Justificación |
|---|---|---|
| Conexión BFF → core | 10 s | El proxy de Render acepta la conexión rápido aunque el servicio duerma |
| Lectura BFF → core | 60 s | Un servicio dormido tarda cerca de un minuto en despertar |
| Retry (solo BFF, solo GET) | 2 intentos, base 500 ms, tope 2 s, jitter completo | Transitorios: timeouts, conexión, 502/503/504. Un 4xx nunca se reintenta; un POST tampoco |
| Préstamos → catálogo | 10 s / 60 s, **sin retry** | Una sola capa reintenta (el BFF) |
| Presupuesto de préstamos | 85 s | Debe caber su llamada a catálogo: 10 + 60 = 70 s < 85 s |
| Presupuesto del BFF | 150 s | Peor GET = 2 × (10 + 60) + 0,5 = 140,5 s; peor POST = 10 + 85 = 95 s |
| Límite de la plataforma (supuesto) | 300 s | Se valida 150 s < 300 s; verificar el límite de Render el día del despliegue |
| Breaker | umbral 50 %, mínimo 3, ventana 120 s, reposo 30 s, 2 pruebas | Ventana más larga porque las llamadas son lentas; mínimo 3 para abrir rápido ante un servicio suspendido |
| Base de datos | timeout 30 s, pre-ping, reciclado 240 s | Neon tarda en reactivarse |

La **invariante de tiempo se verifica al arrancar**: si alguien sube un timeout y un hijo supera al padre, el servicio no arranca (`model_validator`; prueba `test_los_valores_de_produccion_cumplen_el_presupuesto`). La desventaja aceptada es que, con un servicio dormido, la primera respuesta puede tardar más de un minuto; por eso se calientan los servicios antes de usarlos (`tools/calentar.py`) y nunca se hacen *pings* continuos, porque agotarían las 750 horas mensuales.

**Experimento de caos en producción** (`python scripts/demo.py caos`, salida en `evidencias/demo_caos.txt`).

- **Hipótesis:** con `servilibros-prestamos` suspendido en Render, `GET /v1/lector/inicio` sigue en 200 con `X-Degradado: prestamos` y `mis_prestamos: null`; el breaker de préstamos pasa a OPEN y desde ahí la respuesta degradada no espera al servicio caído; la vista donde préstamos es crítico responde 503; al reanudar, el breaker vuelve a CLOSED sin reiniciar el BFF.
- **Falla inyectada:** Render → servilibros-prestamos → *Suspend Web Service*.
- **Resultado observado:** la hipótesis **se confirma** (7/12/2026, 17:34–17:39, sobre las URL públicas).

| Momento | Código | X-Degradado | Tiempo | Breaker `prestamos` |
|---|---|---|---|---|
| Antes de la falla | 200 | — | — | CLOSED |
| 17:36:16 préstamos suspendido · #1 | 200 | prestamos | 631 ms | CLOSED |
| #2 | 200 | prestamos | 501 ms | **OPEN** |
| #3 a #8 | 200 | prestamos | 135–149 ms | OPEN |
| `/v1/lector/prestamos` (préstamos es crítico) | **503** | — | — | OPEN |
| 17:37:15 reanudado · recuperación #1 | 200 | — | — | **HALF_OPEN** |
| Recuperación #2 y #3 | 200 | — | — | **CLOSED** |

**Análisis.** El inicio respondió 8 de 8 veces con 200 y declaró la degradación. El breaker abrió en la segunda petición fallida: la ventana ya tenía la llamada exitosa previa, así que con 2 fallos se llegó a la muestra mínima (3) con 67 % de fallos (≥ 50 %). Con el circuito abierto la latencia bajó de ~600 ms a ~145 ms: se dejó de llamar a un servicio caído. El radio de impacto fue el previsto: solo "mis préstamos" y la vista donde préstamos es crítico. Al reanudar, el breaker pasó por HALF_OPEN y cerró tras 2 éxitos, sin reiniciar el BFF. Detalle: Render responde al instante cuando un servicio está suspendido, así que el fallo fue rápido; con un servicio **dormido** (no suspendido) la espera sería de hasta 60 s antes de degradar, y por eso se calienta antes de demostrar.

# 6. Seguridad

**Emisión.** `tools/emitir_token.py claves` genera un par RSA-2048 en el equipo del grupo. La **privada** queda en `.claves/` (en `.gitignore`) y **nunca** sale de ahí; la **pública** se pega en `SL_JWT_CLAVE_PUBLICA` de los tres servicios. `emitir_token.py token` firma tokens RS256 con `kid = servilibros-1`, `iss`, `aud`, `iat`, `nbf`, `exp` y `scope`. Al docente se le entrega solo un token ya firmado, vigente hasta el 31/12/2026.

**Verificación (cada servicio, en 8 pasos).** Token presente; `alg` fijado en el servidor (RS256), nunca leído del token; `kid` presente y conocido; firma con la clave pública; `iss`; `aud`; `exp`/`nbf` con 30 s de tolerancia; claims obligatorios. Si falla cualquiera: **401** genérico. Si faltan scopes: **403**.

| Endpoint (vía BFF) | Anónimo | Lector | Bibliotecario |
|---|:-:|:-:|:-:|
| `GET /v1/lector/inicio`, `/v1/lector/prestamos`, `/v0/lector/inicio` | 401 | ✔ | ✔ |
| `POST /v1/lector/prestamos`, devolución | 401 | ✔ | ✔ |
| `GET /v1/lector/prestamos/{id}` | 401 | solo los suyos (ajeno 404) | solo los suyos |
| `POST·PATCH·DELETE /v1/biblioteca/libros` | 401 | 403 | ✔ |
| `GET /v1/catalogo/libros` (core, público) | ✔ | ✔ | ✔ |

| Riesgo OWASP API 2023 | Mitigación | Evidencia |
|---|---|---|
| API1 BOLA | El dueño se toma de `yo.sub`; toda consulta filtra por dueño; ajeno → 404 | demo: ana 200 / beto 404 |
| API2 Broken Authentication | Algoritmo fijo, `kid`, `iss`, `aud`, `exp`, `nbf` obligatorios; core públicos también validan | 6 tokens de ataque → 401 en producción |
| API3 Property Level Authorization | `extra="forbid"` (enviar `dueno` → 422); la respuesta no expone `dueno` | prueba `test_el_dueno_no_se_acepta_en_el_cuerpo` |
| API4 Resource Consumption | Paginación acotada (`limite <= 100`), pools y timeouts por dependencia. Sin rate limit en el plan gratuito: riesgo aceptado y documentado | — |
| API5 Function Level Authorization | `catalogo:admin` en BFF **y** en catálogo | demo: lector → 403 en `/v1/biblioteca/libros` |
| API8 Misconfiguration | Secretos solo en Render; `SL_ENTORNO=prod` rechaza secretos de ejemplo; sin `.env` ni claves en el repositorio | `render.yaml` con `sync: false`; prueba sobre el archivo |

**Incidente durante el despliegue (A3).** Al configurar Render, las cadenas de conexión de Neon quedaron por error en variables equivocadas y se mostraron fuera del panel. Se **rotaron de inmediato** (*Reset password* en Neon) y se actualizaron solo en el panel de Render. Las contraseñas anteriores ya no sirven y nunca estuvieron en el repositorio ni en su historial.

# 7. Observabilidad

**Dónde ver los logs.** Render → cada servicio → *Logs*. Cada línea es JSON con `ts`, `nivel`, `servicio`, `msg`, `trace_id`, `span_id` y, en el log de acceso, `metodo`, `ruta` (plantilla, sin ids), `estado`, `duracion_ms` y `usuario` **seudonimizado** (`u_` + HMAC-SHA256 con sal secreta; Ley 1581).

**Correlación.** El BFF inyecta `traceparent` (W3C) en cada llamada; catálogo y préstamos continúan la misma traza. Buscando un `trace_id` en los logs de los tres servicios se reconstruye el recorrido completo de una petición. En el plan gratuito no se exportan spans a un colector: la correlación vive en los logs (decisión consciente para no agregar un servicio más).

**Métricas RED** en `/metrics` de cada servicio (Prometheus de texto): `servilibros_peticiones_total{metodo,ruta,clase}` y el histograma `servilibros_duracion_ms` con cubos en 800 y 1500 ms. Sin etiquetas de alta cardinalidad.

| SLI | Definición | SLO (30 días) | Medido |
|---|---|---|---|
| Disponibilidad de inicio | No-5xx / total en `/v1/lector/inicio` (servicios despiertos) | ≥ 99 % | 100 % (todas las peticiones de inicio de las demos, incluidas las 8 degradadas) |
| Latencia caliente | % de peticiones de inicio ≤ 800 ms con los servicios despiertos | ≥ 95 % | 100 % (8/8 entre 135 y 631 ms en el caos) |
| Arranque en frío | Tiempo hasta 200 tras 15 min de inactividad | ≤ 90 s | ≈ 1 min observado en la primera llamada del caos, tras inactividad |
| Rechazo de tokens inválidos | 401 / intentos con token inválido | 100 % | 6/6 en la demo en producción |

# 8. Runbook

**Despliegue desde cero (unos 60 minutos).**

1. `python tools/emitir_token.py claves` y guardar la clave pública (una línea con `\n`).
2. Neon: crear los proyectos `servilibros-catalogo` y `servilibros-prestamos` (AWS us-east-1) → *Connect* → **Connection pooling apagado** → copiar cada cadena a un gestor de contraseñas.
3. GitHub: subir el código; comprobar que Actions sale en verde.
4. Render → *New* → **Blueprint** → repositorio `servilibros` → completar los valores `sync: false` según la tabla de la sección 3 → *Deploy Blueprint*.
5. Comprobar que los 3 servicios están *Live* y que `/health/ready` responde 200 en cada uno.
6. `python scripts/demo.py basico --bff https://servilibros-bff.onrender.com`

| Operación | Procedimiento |
|---|---|
| **Reiniciar** | Render → servicio → *Manual Deploy* → *Restart service*. Los datos siguen en Neon (verificado) |
| **Redesplegar** | `git push` a `main` (auto-deploy) o *Manual Deploy → Deploy latest commit* |
| **Revertir** | Render → servicio → *Events* → despliegue anterior → *Rollback*. Si el health check falla, Render no activa la versión nueva |
| **Cambiar una variable** | Render → *Environment* → editar → *Save, rebuild, and deploy* |
| **Rotar credencial de BD** | Neon → *Connect* → *Reset password* → actualizar la variable del servicio dueño |
| **Calentar (10 min antes de sustentar)** | `python tools/calentar.py <catálogo> <préstamos> <bff>`: primero los core, luego el BFF. Nunca en bucle |
| **Diagnóstico** | `/health/ready` de cada servicio; *Logs* filtrando por `trace_id` o `dependencia no disponible` |
| **Plan B (Anexo D)** | `docker compose up -d --build` levanta el mismo sistema con PostgreSQL 17 local |

# 9. Límites, costos y migración

| Proveedor | Límite gratuito | Riesgo | Mitigación |
|---|---|---|---|
| Render | Duerme a los 15 min; ~1 min en despertar; 750 h/mes por espacio de trabajo; disco efímero | Primera petición lenta; agotar horas con *pings* | Timeouts de 60 s, calentar antes de demostrar, nada en disco |
| Neon | 1 GB por proyecto, 100 h de cómputo al mes, suspensión a los 5 min | Primera consulta lenta | `pool_pre_ping`, timeout de 30 s, reciclado de 240 s |
| Ambos | Las condiciones cambian sin aviso | Caída general | Capturas con fecha, `docker-compose.yml` local, aviso al docente el mismo día |

**Consumo estimado.** Tres servicios sin tráfico duermen; con un uso de ~4 h diarias se gastan unas 3 × 4 × 31 ≈ 372 h de las 750 h.

**Costo de un plan de pago (estimado, verificar precios vigentes).** Render *Starter* (sin dormir) ≈ USD 7 por servicio al mes × 3 = **USD 21**. Neon *Launch* ≈ **USD 19** al mes (o un solo proyecto con dos bases). Total aproximado: **USD 40 al mes**.

**Plan de migración.** (1) Subir los tres servicios a *Starter*: desaparece el arranque en frío y se pueden bajar los timeouts a 2 s / 5 s (los del `docker-compose.yml`). (2) Activar la red privada de Render y quitar la exposición pública de los core. (3) Neon de pago con *autosuspend* más largo y copias de seguridad programadas. (4) Rate limit en un edge (Cloudflare o Traefik). (5) Alembic para migraciones. (6) Un IdP real (Keycloak) con JWKS en lugar del emisor local.

# 10. Declaración de uso de herramientas

Ver `docs/declaracion_herramientas.md`: una página firmada por los integrantes.
