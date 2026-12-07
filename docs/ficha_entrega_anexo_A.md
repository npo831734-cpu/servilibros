# Anexo A — Ficha de entrega · Parcial final

| Campo | Diligencie |
|---|---|
| Número de grupo | G07 |
| Integrante 1 (nombres, documento, correo) | Nicolás Ponce de León · C.C. 1015452999 · npo831734@gmail.com |
| Integrante 2 (si aplica) | No aplica (trabajo individual) |
| Nombre del proyecto y dominio | **ServiLibros** — préstamo de libros de una biblioteca |
| URL pública del BFF (punto de entrada) | https://servilibros-bff.onrender.com |
| URL de cada servicio core | Catálogo: https://servilibros-catalogo.onrender.com · Préstamos: https://servilibros-prestamos.onrender.com |
| URL del repositorio en GitHub y etiqueta | https://github.com/npo831734-cpu/servilibros · etiqueta `entrega-final` |
| Plataforma de alojamiento | Render (plan Free, región Virginia), desplegado con Blueprint (`render.yaml`) |
| Proveedor y nombre de la base de cada servicio core | Neon (PostgreSQL 17, AWS us-east-1): proyecto `servilibros-catalogo` (base `neondb`, tabla `libros`) y proyecto `servilibros-prestamos` (base `neondb`, tabla `prestamos`) |
| Token de demostración para el docente (vigencia hasta el 31/12/2026) | Ver `token_docente.txt` (scopes: `prestamos:leer prestamos:escribir catalogo:admin`) |
| Fecha y hora de cargue | 07/12/2026 __:__ |

**Cómo probar (el docente):**

```bash
BFF=https://servilibros-bff.onrender.com
T=<token del docente>
curl -i $BFF/health/ready                                  # puede tardar ~1 min si dormía
curl -s -H "Authorization: Bearer $T" $BFF/v1/lector/inicio
curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
     -d '{"codigo_libro":"SL-003","dias":7}' $BFF/v1/lector/prestamos
```
