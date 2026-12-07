"""Despierta los servicios gratuitos de Render ANTES de la sustentación.

    python tools/calentar.py https://servilibros-catalogo.onrender.com \\
                             https://servilibros-prestamos.onrender.com \\
                             https://servilibros-bff.onrender.com

Render duerme un servicio gratuito tras 15 min sin tráfico y tarda ~1 min en despertar.
Primero los core, después el BFF. NO lo ejecute en bucle ni con cron: gastaría las
750 horas del mes de la cuenta.
"""

import sys
import time

import httpx

for url in sys.argv[1:]:
    inicio = time.time()
    for _ in range(18):  # hasta ~3 minutos por servicio
        try:
            r = httpx.get(url.rstrip("/") + "/health/ready", timeout=60)
            print(f"{url}: {r.status_code} en {time.time() - inicio:.0f} s  {r.text[:80]}")
            if r.status_code == 200:
                break
        except httpx.HTTPError as exc:
            print(f"{url}: esperando ({type(exc).__name__}, {time.time() - inicio:.0f} s)")
        time.sleep(5)
