# Anexo A — Ficha de inscripción

| Campo | Diligencie |
|---|---|
| Número de grupo | (lo asigna el docente) |
| Integrante 1 | Nombres, documento, correo |
| Integrante 2 | (si aplica) |
| Nombre del proyecto | **ServiLibros** |
| Dominio y problema que resuelve | Préstamo de libros de una biblioteca. El lector consulta el catálogo y pide libros prestados desde una app; el bibliotecario da de alta libros. Controla ejemplares disponibles, máximo 3 préstamos activos por lector y plazo máximo de 15 días. |
| Servicios core | **catalogo**: libros y número de ejemplares (2 réplicas). **prestamos**: préstamos por lector, reglas de préstamo y devolución (protegido con JWT, anti-BOLA). Cada uno con su propia base SQLite. |
| Servicio compuesto (BFF) y cliente | **bff-lector**, para la app móvil del lector. |
| Fuente crítica y fuente opcional | En `/v1/lector/inicio`: crítica = catalogo, opcional = prestamos. En `/v1/lector/prestamos` se invierte: crítica = prestamos, opcional = catalogo (títulos). |
| Cinco RNF cuantificados | (1) p95 ≤ 800 ms y p99 ≤ 1 500 ms en inicio a 20 rps. (2) Disponibilidad de inicio ≥ 99,5 % mensual. (3) 20 rps por IP, ráfaga 40, exceso → 429. (4) 0 datos personales en claro en logs y métricas (Ley 1581). (5) 100 % de endpoints de préstamo con JWT; tokens de máximo 15 min. |
| Fecha de inscripción | |
| Visto bueno del docente | |
