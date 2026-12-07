---
title: "ServiLibros — Documento técnico"
subtitle: "Parcial 2 · Segundo corte (35 %) · Fundamentos de Arquitectura (1419)"
author: "Grupo G__ · [Integrante 1] · [Integrante 2]"
date: "Diciembre de 2026"
lang: es
---

# 1. Portada y resumen

**Repositorio:** [enlace al repositorio] · **Docente:** Edgar Humberto Angel Millán · Politécnico Internacional I.E.S.

**Dominio.** ServiLibros es el sistema de préstamo de libros de una biblioteca. El **lector** consulta el catálogo y pide libros prestados desde una app móvil; el **bibliotecario** da de alta los libros. Un libro tiene *N* ejemplares físicos y no se puede prestar si todos están prestados. Cada lector tiene como máximo 3 préstamos activos y cada préstamo dura como máximo 15 días.

**Problema arquitectónico.** La pantalla de inicio de la app mezcla dos datos con dueños distintos: el catálogo (dueño: `catalogo`) y "mis préstamos" (dueño: `prestamos`). Si `prestamos` falla, el lector debe poder seguir buscando libros. Si `catalogo` falla, no hay nada útil que mostrar en inicio.

**Solución.** Dos servicios core, cada uno con su propia base, un BFF que agrega en paralelo y degrada de forma declarada, un edge Traefik como única puerta, y validación JWT completa con autorización por scopes y por propiedad. Todo se levanta con `docker compose up -d` y se verifica con 59 casos de prueba automatizados (`python -m pytest -q`).

# 2. Requerimientos

## 2.1 Requerimientos no funcionales (A1)

| ID | Atributo | Métrica | Umbral | Cómo se verifica |
|---|---|---|---|---|
| RNF-1 | Latencia | p95 / p99 de `GET /v1/lector/inicio` medido en el edge | p95 ≤ 800 ms, p99 ≤ 1 500 ms con 20 rps | Histograma `servilibros_duracion_ms` (cubos 800 y 1500) |
| RNF-2 | Disponibilidad | Respuestas no-5xx de `/v1/lector/inicio` / total, ventana de 30 días | ≥ 99,5 % | SLI-1 (sección 7) |
| RNF-3 | Carga | Peticiones sostenidas por IP en el edge | 20 rps promedio, ráfaga de 40; exceso → 429 | Middleware `ratelimit` de Traefik; `demo.py rafaga` |
| RNF-4 | Tolerancia a fallos | Respuesta de inicio con `prestamos` caído | 200 degradado en ≤ 1 500 ms; con el breaker abierto ≤ 50 ms | Experimento de caos (sección 6) |
| RNF-5 | Protección de datos (Ley 1581 de 2012) | Identificadores personales en claro en logs y métricas | 0. El `sub` va seudonimizado (HMAC-SHA256), correos enmascarados | `test_el_usuario_va_seudonimizado_en_el_log` |
| RNF-6 | Seguridad | Endpoints de préstamo sin JWT válido; vida del token | 100 % exigen JWT; `exp` ≤ 15 min; tolerancia de reloj 30 s | `tests/test_f_seguridad.py` |
| RNF-7 | Recuperación | Tiempo en que el edge deja de enviar tráfico a una instancia cuya base cayó | ≤ 30 s (healthcheck 10 s × 3) | B2: ready → 503 |

## 2.2 Clasificación de servicios (A2)

| Servicio | Tipo | Responsabilidad | Razón (RNF ligado) |
|---|---|---|---|
| `catalogo` | **Core** | Libros y número de ejemplares. Lectura pública, alta solo con `catalogo:admin`. | Entidad propia del negocio con su base. Es fuente crítica de inicio, por eso corre con 2 réplicas (RNF-2) y es lo que balancea el edge (RNF-3). |
| `prestamos` | **Core** | Préstamos por lector, reglas (máx. 3 activos, ejemplares disponibles, 15 días), devolución. | Contiene datos personales y reglas de propiedad (RNF-5, RNF-6); se aísla para que su caída no tumbe el catálogo (RNF-4). |
| `bff-lector` | **Compuesto** | Vistas para la app del lector: agrega catálogo + préstamos en paralelo, decide criticidad y degrada. | No tiene datos propios; existe para cumplir la latencia de la app (RNF-1: una sola llamada en vez de dos) y la degradación (RNF-4). |
| `identidad-dev` | Soporte (no core) | Emite JWT RS256 y publica JWKS. Solo desarrollo; en producción se reemplaza por Keycloak. | Permite probar RNF-6 de extremo a extremo sin secretos en el repositorio. |
| `edge` | Edge | Traefik v3: única puerta, enrutamiento, balanceo y rate limit. | RNF-3 y superficie de ataque mínima. |

No se construyó el servicio API opcional para terceros.

# 3. Arquitectura

## 3.1 C4 nivel 2 — contenedores (A3)

![C4 nivel 2 de ServiLibros (fuente: docs/c4_contenedores.mmd)](c4_contenedores.png){width=78%}

## 3.2 Secuencia del flujo de falla (A3)

Cae `prestamos`, fuente **opcional** de `/v1/lector/inicio`. Fuente: `docs/secuencia_falla.mmd`.

![Secuencia de falla](secuencia_falla.png){width=100%}

## 3.3 Rutas expuestas por el edge

| Ruta (PathPrefix) | Destino | Autenticación | Rate limit |
|---|---|---|---|
| `/v1/catalogo` | `catalogo` (2 réplicas, round robin) | GET pública · POST `catalogo:admin` | 20 rps, ráfaga 40 |
| `/v1/lector`, `/v0/lector` | `bff` | JWT con scopes | 20 rps, ráfaga 40 |
| `/auth` | `identidad` (solo dev) | — | 5 rps, ráfaga 10 |
| `/jaeger` | interfaz de Jaeger | — (solo dev) | — |
| *(ninguna)* | `prestamos` | No es alcanzable desde afuera | — |

# 4. Cálculos (A4)

## 4.1 Disponibilidad compuesta de la ruta crítica

Supuestos (mensuales): edge 99,95 %; BFF 99,9 %; cada réplica de catálogo 99,5 % con fallas independientes; préstamos 99,5 %; el JWKS está en caché 300 s, así que `identidad` no entra en la ruta de cada petición.

Catálogo con dos réplicas en paralelo: $A_{cat} = 1-(1-0{,}995)^2 = 1-0{,}000025 = 0{,}999975$.

**Inicio** (préstamos es opcional, no entra en la ruta crítica):
$A = 0{,}9995 \times 0{,}999 \times 0{,}999975 = 0{,}99848 \approx$ **99,85 %** ≥ 99,5 % ✔.

Si préstamos fuera crítica (sin degradación): $0{,}99848 \times 0{,}995 = 0{,}99348 \approx$ **99,35 %** < 99,5 % ✘. **Conclusión:** la degradación parcial no es un adorno: sin ella no se cumple el SLO.

**Crear préstamo** (edge → BFF → préstamos → catálogo, todo crítico): $0{,}9995 \times 0{,}999 \times 0{,}995 \times 0{,}999975 \approx$ **99,35 %**. Por eso su SLO es más bajo (99,0 %).

## 4.2 Presupuesto de tiempo por salto (invariante: peor caso de los hijos ≤ padre)

Peor caso de un GET con reintentos: $T = n\,(t_c + t_l) + \sum_{k=0}^{n-2}\min(\text{tope}, \text{base}\cdot 2^k)$, con $n = 2$, base 100 ms, tope 200 ms.

| Salto | Conexión | Lectura | Reintentos | Peor caso | Padre | ¿Cumple? |
|---|---|---|---|---|---|---|
| BFF → catálogo (GET) | 100 ms | 400 ms | 2 intentos | 2·500 + 100 = **1 100 ms** | BFF 1 500 ms | ✔ |
| BFF → préstamos (GET) | 100 ms | 400 ms | 2 intentos | **1 100 ms** | BFF 1 500 ms | ✔ |
| BFF → préstamos (POST) | 100 ms | 1 000 ms | sin retry | **1 100 ms** | BFF 1 500 ms | ✔ |
| préstamos → catálogo | 100 ms | 400 ms | sin retry | **500 ms** (+ BD) | préstamos 1 000 ms | ✔ |
| BFF total | — | — | — | **1 500 ms** (`asyncio.wait_for`) | edge 3 000 ms | ✔ |

Como en inicio las dos fuentes van con `asyncio.gather`, el tiempo del BFF es el **máximo** de los hijos (1 100 ms), no la suma (2 200 ms). La invariante **se verifica al arrancar**: `AjustesBFF` y `AjustesPrestamos` tienen un `model_validator` que impide arrancar si alguien sube un timeout y rompe la cadena (prueba `test_si_un_hijo_supera_el_presupuesto_del_padre_no_arranca`).

## 4.3 Presupuesto de error del SLO

SLO de inicio: 99,5 % en 30 días → presupuesto de error = 0,5 %.
En tiempo: $0{,}005 \times 30 \times 24 \times 60 = 216$ minutos al mes.
En peticiones, con un promedio supuesto de 2 rps: $2 \times 86\,400 \times 30 = 5\,184\,000$ peticiones → **25 920 peticiones fallidas** permitidas al mes.
Política: si se consume más del 50 % del presupuesto antes del día 15, se congelan los despliegues de funciones nuevas y se prioriza confiabilidad.

# 5. Decisiones de arquitectura (ADR)

**ADR-1 · El BFF es la única capa que reintenta.**
*Contexto:* la cadena edge → BFF → préstamos → catálogo tiene tres saltos. *Decisión:* reintentar solo en el BFF y solo en GET (idempotentes); préstamos no reintenta su llamada a catálogo y el edge no reintenta. *Alternativas descartadas:* reintentos en cada capa (2×2×2 = 8 llamadas por fallo, tormenta de reintentos); reintentar POST (duplicaría préstamos). *Consecuencias:* la carga ante fallos está acotada; el BFF debe distinguir lecturas de escrituras.

**ADR-2 · Criticidad por vista, no por servicio.**
*Contexto:* el mismo servicio puede ser imprescindible en una pantalla y accesorio en otra. *Decisión:* en `/v1/lector/inicio` catálogo es crítico y préstamos opcional; en `/v1/lector/prestamos` es al revés (sin catálogo los títulos van en `null`, nunca inventados). *Alternativas:* marcar un servicio como "crítico" global (tumbaría vistas que podrían degradarse). *Consecuencias:* la decisión se documenta por endpoint y se prueba en ambas direcciones.

**ADR-3 · SQLite por servicio en volúmenes separados.**
*Contexto:* cada core necesita almacenamiento propio y el sistema debe levantar con un solo comando. *Decisión:* un archivo SQLite por servicio, en su propio volumen; nadie abre la base de otro. Las dos réplicas de catálogo comparten su volumen. *Alternativas:* PostgreSQL por servicio (más realista, pero más contenedores y tiempo de arranque); una base compartida (rompe la autonomía). *Consecuencias:* la escritura concurrente se limita (aceptable: catálogo es casi solo lectura); en producción se migra a PostgreSQL sin cambiar las APIs.

**ADR-4 · JWT RS256 con JWKS y un emisor de desarrollo.**
*Contexto:* el código de referencia no traía de dónde sacar la clave pública dentro de Docker. *Decisión:* `identidad-dev` firma con una clave RSA efímera (generada al arrancar, nunca en el repositorio) y publica el JWKS; los servicios validan por `kid` con caché de 300 s. Se niega a arrancar con `SL_ENTORNO=prod`. *Alternativas:* HS256 con secreto compartido (todos los servicios podrían emitir tokens); Keycloak en Compose (pesado para el alcance). *Consecuencias:* cero secretos en el repositorio; rotar la clave no exige reiniciar los servicios.

# 6. Resiliencia y caos

| Parámetro | Valor | Justificación |
|---|---|---|
| Timeout de conexión | 100 ms | Red interna de Docker: una conexión sana tarda < 5 ms; 100 ms detecta un destino caído rápido. |
| Timeout de lectura | 400 ms | p99 observado de los core < 100 ms; 4× de margen y cabe 2 veces en el presupuesto del BFF. |
| Reintentos | 2 intentos, backoff 100 ms, tope 200 ms, jitter completo | 2 intentos caben en 1 100 ms; el jitter evita el *thundering herd*. Solo transitorios: timeouts, errores de conexión, 502/503/504. Un 4xx nunca. |
| Breaker | umbral 50 %, muestra mínima 5, ventana 30 s, reposo 15 s, 2 pruebas | 5 muestras evitan abrir por un fallo aislado; 15 s es menor que el ciclo de reinicio de un contenedor. Un 4xx no cuenta como fallo. Composición `breaker(retry(llamada))`. |
| Pools | uno por dependencia (bulkhead): 50 conexiones desde el BFF | Si catálogo se pone lento, no agota las conexiones hacia préstamos. |
| Fallback | `NoDisponible` → `null` + `X-Degradado` | Nunca datos inventados: `null` significa "no sé", una lista vacía mentiría. |

**Experimento de caos** (`python scripts/demo.py caos`, salida en `evidencias/demo_caos.txt`).

- **Hipótesis (falsable):** con `prestamos` detenido, `GET /v1/lector/inicio` sigue respondiendo 200 con `X-Degradado: prestamos` en menos de 1 500 ms; el breaker `prestamos` pasa a OPEN en máximo 5 peticiones y desde ahí la respuesta baja a menos de 50 ms; al volver el servicio, el breaker regresa a CLOSED tras el reposo sin reiniciar el BFF.
- **Falla inyectada:** `docker compose stop prestamos`.
- **Radio de impacto esperado:** solo "mis préstamos" y la vista `/v1/lector/prestamos` (que responde 503 porque ahí préstamos es crítico). Catálogo, búsqueda y alta de libros no se afectan.
- **Resultado observado** (7 de diciembre de 2026, `evidencias/demo_caos.txt`):

| Petición | Código | X-Degradado | Tiempo | Breaker `prestamos` |
|---|---|---|---|---|
| Antes de la falla | 200 | — | — | CLOSED |
| #1 | 200 | prestamos | 260 ms | CLOSED |
| #2 | 200 | prestamos | 258 ms | CLOSED |
| #3 | 200 | prestamos | 240 ms | CLOSED |
| #4 | 200 | prestamos | 301 ms | **OPEN** |
| #5 a #8 | 200 | prestamos | 10–11 ms | OPEN |
| `/v1/lector/prestamos` (préstamos es crítica) | 503 | — | — | OPEN |
| Recuperación #1 (tras `start` y 20 s) | 200 | — | — | **HALF_OPEN** |
| Recuperación #2 y #3 | 200 | — | — | **CLOSED** |

Estado interno durante la falla (`/operacion/breakers`): `{"catalogo":"CLOSED","prestamos":"OPEN"}`.

**Análisis.** (1) La disponibilidad de inicio nunca bajó: 8 de 8 respuestas en 200, todas declarando la degradación. (2) Con el breaker cerrado, cada respuesta tardó 240–301 ms (dos intentos con jitter contra un destino caído), muy por debajo del presupuesto de 1 500 ms. (3) El breaker abrió en la 4.ª petición fallida y no en la 5.ª: la ventana de 30 s ya tenía la llamada exitosa previa, así que con 4 fallos se alcanzó la muestra mínima (5 eventos) con tasa de fallo del 80 % ≥ 50 %. Es el comportamiento diseñado. (4) Con el circuito abierto la latencia cayó a 10–11 ms (≈ 25 veces menos): se dejó de esperar a un servicio caído. (5) El catálogo siguió en CLOSED: el bulkhead aisló la falla. (6) Al volver préstamos, el breaker pasó por HALF_OPEN y cerró tras 2 éxitos, sin reiniciar el BFF.

**Conclusión: la hipótesis se confirma.** Radio de impacto real = el esperado: solo "mis préstamos" y la vista donde préstamos es crítica.

# 7. Observabilidad

**Dónde está el trace_id.** Cada línea de log es JSON con `trace_id` y `span_id` del span activo (una fábrica de `LogRecord` los toma de OpenTelemetry). El edge inicia la traza y la propaga con `traceparent` (W3C) al BFF; el BFF la inyecta en sus llamadas a catálogo y préstamos, y préstamos en la suya a catálogo. Una traza de inicio cruza **edge → bff-lector → catalogo + prestamos** (prueba `test_una_traza_cruza_bff_catalogo_y_prestamos` y Jaeger en `/jaeger`).

**SLI / SLO (método RED en el BFF y en cada core)**

| SLI | Definición | SLO (30 días) | RNF |
|---|---|---|---|
| SLI-1 Disponibilidad de inicio | `peticiones_total{ruta="/v1/lector/inicio",clase!="5xx"}` / total | ≥ 99,5 % | RNF-2 |
| SLI-2 Latencia de inicio | % de peticiones con duración ≤ 800 ms (cubo `le="800"`) | ≥ 95 % (y ≤ 1 500 ms el 99 %) | RNF-1 |
| SLI-3 Éxito al crear préstamo | POST `/v1/lector/prestamos` no-5xx / total (4xx de negocio cuentan como éxito del sistema) | ≥ 99,0 % | RNF-2 |

RED: *Rate* = `servilibros_peticiones_total`; *Errors* = la misma serie con `clase="5xx"`; *Duration* = histograma `servilibros_duracion_ms`. Etiquetas permitidas: servicio, método, **plantilla** de ruta (`/v1/prestamos/{prestamo_id}`) y clase de estado. **Sin** id de usuario, id de préstamo ni código de libro: cada valor distinto sería una serie nueva (prueba `test_metricas_red_usan_la_plantilla_de_ruta_no_el_id`).

**Dato personal.** El `sub` se registra como seudónimo `u_<HMAC-SHA256(sal, sub)[:12]>`: permite seguir a un usuario en los logs sin revelar quién es. La sal es un `SecretStr` que llega por entorno. Los correos se enmascaran (`a***@correo.co`).

# 8. Seguridad

## 8.1 Matriz de permisos (rol / scope × endpoint)

| Endpoint | Anónimo | Lector (`prestamos:leer prestamos:escribir`) | Bibliotecario (+ `catalogo:admin`) |
|---|---|---|---|
| `GET /v1/catalogo/libros[/{codigo}]` | ✔ | ✔ | ✔ |
| `POST /v1/catalogo/libros` | 401 | 403 | ✔ |
| `GET /v1/lector/inicio`, `GET /v1/lector/prestamos`, `GET /v0/lector/inicio` | 401 | ✔ (`prestamos:leer`) | ✔ |
| `GET /v1/lector/prestamos/{id}` | 401 | ✔ solo los suyos; ajeno → 404 | ✔ solo los suyos |
| `POST /v1/lector/prestamos` · `POST .../{id}/devolucion` | 401 | ✔ (`prestamos:escribir`); ajeno → 404 | ✔ |
| `prestamos` directo | inalcanzable desde afuera (sin ruta en el edge) | | |

Validación JWT en 8 pasos (`nucleo/seguridad.py`): token presente; `alg` fijado en el servidor (RS256), nunca leído del token; `kid` presente y conocido en el JWKS; firma; `iss`; `aud`; `exp`/`nbf` con 30 s de tolerancia; claims obligatorios `exp, iat, nbf, iss, aud, sub`. 401 genérico (no revela qué falló); 403 si faltan scopes.

## 8.2 Riesgos del OWASP API Security Top 10 (2023)

| Riesgo | Escenario en ServiLibros | Mitigación | Evidencia |
|---|---|---|---|
| **API1 Broken Object Level Authorization** | Beto cambia el id en `/v1/lector/prestamos/7` para ver el préstamo de Ana (los ids son secuenciales). | El dueño se guarda desde `yo.sub` (token); toda lectura y devolución filtra por dueño; ajeno → 404 (no confirma que existe). | `test_bola_el_usuario_b_recibe_404_sobre_el_prestamo_de_a` |
| **API2 Broken Authentication** | Token con `alg: none`, firmado con otra clave, de otra audiencia, vencido o con `kid` inventado. | Algoritmo fijo, firma por `kid` contra JWKS, `iss`/`aud`/`exp`/`nbf` obligatorios. | `test_tokens_invalidos_reciben_401` (8 casos) y `test_alg_none_rechazado` |
| **API3 Broken Object Property Level Authorization** | Mandar `{"dueno": "beto"}` en el cuerpo (mass assignment) o leer campos internos. | Modelos Pydantic con `extra="forbid"` (→ 422); la respuesta `Prestamo` no incluye `dueno`. | `test_el_dueno_no_se_acepta_en_el_cuerpo` |
| **API4 Unrestricted Resource Consumption** | Un cliente inunda el catálogo o pide miles de libros por página. | Rate limit en el edge (20 rps, 429); `limite` acotado a 100; pools y timeouts por dependencia. | `demo.py rafaga` |
| **API5 Broken Function Level Authorization** | Un lector intenta dar de alta libros. | `Security(scopes=["catalogo:admin"])` en el POST de catálogo. | `test_lector_no_puede_dar_de_alta_libros_403_bibliotecario_si_201` |

# 9. Reproducción

```bash
git clone <repositorio> servilibros && cd servilibros
docker compose up -d --build        # todo el sistema (no requiere .env)
docker compose ps                   # esperar "healthy" en todos
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q                 # 59 casos en verde
python scripts/demo.py todo         # demostración y evidencias
docker compose down -v              # apagar y borrar datos
```

# 10. Declaración de uso de herramientas

Ver `docs/declaracion_herramientas.md` (una página, firmada por los integrantes).
