# Declaración de uso de herramientas — ServiLibros

**Grupo:** G__ · **Integrantes:** ______________________ · ______________________

| Herramienta | Para qué se usó | Parte del trabajo |
|---|---|---|
| Código de referencia BiblioLab (docente) | Modelo de la estructura de `nucleo/` (config, salud, resiliencia, telemetría, seguridad) y de las pruebas. | Se adaptó al dominio de préstamo de libros y se amplió (ver abajo). |
| Claude (IA generativa, Anthropic) | Generación de un primer borrador del código, las pruebas, los diagramas Mermaid y este documento técnico, a partir del enunciado, la rúbrica y el código de referencia. | Borrador inicial. **Completar:** qué partes revisaron, modificaron o reescribieron ustedes. |
| Docker, Traefik, Jaeger, pytest, Mermaid CLI | Ejecución, pruebas y exportación de diagramas. | — |
| [Otras] | | |

**Diferencias frente al código de referencia** (decisiones que el grupo debe poder defender):
configuración sin valores por defecto para URLs, claves y umbrales; invariante de presupuesto de
tiempo validada al arrancar; base SQLite real por servicio para que la readiness falle de verdad;
emisor de tokens con JWKS (la referencia no tenía clave en Docker); el edge enruta a catálogo para
demostrar el balanceo; criticidad inversa en dos vistas del BFF; logs y trazas conectados en todos
los servicios; métricas RED con plantilla de ruta; seudonimización del usuario en logs.

**Parte propia del grupo:** [describir con honestidad: elección del dominio, revisión línea a línea,
ejecución y evidencias, experimento de caos, cambios hechos, explicación preparada por cada integrante].

Declaramos que cada integrante puede explicar y modificar en vivo cualquier línea entregada.

Firma integrante 1: ____________________ Firma integrante 2: ____________________ Fecha: ___/___/2026
