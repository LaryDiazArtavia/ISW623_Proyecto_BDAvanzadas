# Imagen de utilidades del proyecto: productor de streaming, configuración
# automática de NiFi y Metabase, y pruebas de rendimiento para la matriz de SGBD.
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /proyecto
