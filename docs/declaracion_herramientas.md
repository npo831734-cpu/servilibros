# Declaración de uso de herramientas — ServiLibros (parcial final)

**Grupo:** G07 · **Integrante:** Nicolás Ponce de León (trabajo individual) · npo831734@gmail.com

| Herramienta | Para qué se usó | Parte del trabajo |
|---|---|---|
| Código de referencia BiblioLab v2 (docente) y su presentación | Modelo para la capa de persistencia (`normalizar_url`, pool tolerante a Neon), el emisor de tokens y el despliegue en Render y Neon | Se adaptó al dominio de préstamo de libros y se amplió |
| Claude (IA generativa, Anthropic) | Borrador del código (migración a PostgreSQL, CRUD, `render.yaml`, CI, pruebas), los diagramas Mermaid y este documento, a partir del enunciado, la rúbrica y el código de referencia. Guía paso a paso del despliegue y del diagnóstico de errores en producción | Borrador y guía; revisado y desplegado por mí (ver abajo) |
| GitHub, GitHub Desktop y GitHub Actions | Repositorio, historial y pruebas automáticas en cada push | — |
| Render y Neon | Publicación de los servicios y bases PostgreSQL gestionadas | Configuración hecha por el estudiante en los paneles |
| Mermaid CLI, pandoc | Exportar diagramas y el PDF | — |

**Mi trabajo propio.** Elegí el dominio de ServiLibros y lo mantuve desde el Parcial 2. Creé y configuré personalmente las cuentas y los recursos: el repositorio en GitHub (con GitHub Desktop), los dos proyectos de PostgreSQL en Neon (uno por servicio core, en la misma región que Render y con el *pooling* desactivado) y los tres servicios en Render a partir del `render.yaml`. Generé mis propias claves RSA y el token del docente; la clave privada nunca salió de mi equipo.

Durante el despliegue enfrenté y resolví problemas reales: un servicio no arrancaba porque faltaba la variable de la clave pública, y el BFF fallaba con `ConnectError` porque en las variables de URL habían quedado las cadenas de las bases de datos. Al detectarlo corregí las variables y **roté las contraseñas de las dos bases en Neon**, porque habían quedado expuestas. También borré una tabla de ejemplo que creé por error en Neon.

Ejecuté y verifiqué todas las pruebas: pytest en mi equipo (SQLite), GitHub Actions contra PostgreSQL real, la demostración sobre las URL públicas, el experimento de caos (suspendiendo y reanudando préstamos en Render), la persistencia tras reiniciar, y tomé las evidencias con fecha. Usé la IA para escribir el código y los documentos y para guiarme paso a paso; revisé lo que entregué y me preparé para explicar cada parte en la sustentación.

Declaro que puedo explicar y modificar en vivo cualquier parte entregada.

![](firma.png){width=6cm}

Nicolás Ponce de León · C.C. 1015452999 · Fecha: 07/12/2026
