#!/bin/bash
# Arranque de Airflow: migra la base de metadatos, crea el usuario administrador
# y levanta scheduler + webserver en el mismo contenedor (LocalExecutor).
set -euo pipefail
airflow db migrate
airflow users create --role Admin --username "$AIRFLOW_ADMIN_USUARIO" --password "$AIRFLOW_ADMIN_CLAVE" \
  --firstname Grupo --lastname Cinco --email admin@aerolinea.local >/dev/null 2>&1 || true
airflow scheduler &
exec airflow webserver --port 8080
