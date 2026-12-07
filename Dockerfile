FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Usuario sin privilegios: si alguien compromete el proceso, no es root.
RUN useradd --create-home --uid 10001 app \
 && mkdir -p /datos && chown app:app /datos
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY nucleo ./nucleo
COPY catalogo_service ./catalogo_service
COPY prestamos_service ./prestamos_service
COPY bff_lector ./bff_lector
COPY tools ./tools
USER app
# La misma imagen sirve a todos los servicios: el `command` de docker-compose decide cuál.
CMD ["python", "-c", "print('Indique el servicio con command: en docker-compose.yml')"]
