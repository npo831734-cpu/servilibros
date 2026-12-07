# Evidencias del parcial final (todas con fecha visible)

| Archivo | Qué prueba | Cómo se obtiene |
|---|---|---|
| `render_servicios_live.png` | A1: los 3 servicios *Live* | Panel de Render (Dashboard), con la fecha del equipo visible |
| `neon_tablas_catalogo.png` / `neon_tablas_prestamos.png` | A2/B1/B2: una base por servicio con sus tablas y datos | Neon → SQL Editor → `SELECT * FROM libros;` / `SELECT * FROM prestamos ORDER BY id DESC;` |
| `persistencia_tras_reinicio.png` | A2: el dato sigue tras *Restart service* | Misma consulta antes y después del reinicio |
| `demo_basico.txt` | A1, B3, C1, C3 | `python scripts/demo.py basico --bff <URL del BFF>` (se guarda solo, con fecha) |
| `demo_caos.txt` + `caos_render.png` | C2: degradación con un servicio suspendido | `python scripts/demo.py caos --bff <URL>` |
| `logs_trace_id.png` | C4: JSON con trace_id en el panel de logs | Render → servilibros-bff → Logs → buscar un trace_id; el mismo en catálogo y préstamos |
| `pytest_sqlite.txt` / `pytest_postgresql.txt` | D2 | Salida de pytest (ver README) |
| `github_actions.png` | D3 | Pestaña Actions del repositorio, ejecución en verde |
| `metrics_bff.txt` | C4: SLI medidos | `curl https://<bff>/metrics` |

Las evidencias del Parcial 2 (sistema local con Docker y Traefik) están en `parcial2/`.
