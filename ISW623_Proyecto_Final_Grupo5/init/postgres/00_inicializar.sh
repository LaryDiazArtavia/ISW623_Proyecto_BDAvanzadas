#!/bin/bash
# Inicialización de PostgreSQL (se ejecuta una sola vez, con el volumen vacío).
# Crea: base fuente aerolinea_oltp, data warehouse aerolinea_dw, bases internas
# de Airflow y Metabase, el modelo dimensional, el cubo, la capa BI y la seguridad.
set -euo pipefail
P=/proyecto
psql_su() { psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" "$@"; }

echo ">> Bases de datos"
psql_su -d postgres <<SQL
CREATE DATABASE aerolinea_oltp;
CREATE DATABASE aerolinea_dw;
CREATE ROLE airflow_meta LOGIN PASSWORD '${AIRFLOW_DB_PASSWORD}';
CREATE DATABASE airflow_meta OWNER airflow_meta;
CREATE ROLE metabase_app LOGIN PASSWORD '${METABASE_DB_PASSWORD}';
CREATE DATABASE metabase_app OWNER metabase_app;
REVOKE CONNECT ON DATABASE airflow_meta, metabase_app FROM PUBLIC;
SQL

echo ">> Fuente relacional (aerolinea_oltp)"
psql_su -d aerolinea_oltp -f $P/fuentes/postgresql/01_esquema_operaciones.sql
psql_su -d aerolinea_oltp -q -f $P/fuentes/postgresql/02_datos_operaciones.sql

echo ">> Data warehouse (aerolinea_dw)"
psql_su -d aerolinea_dw -q -f $P/data_warehouse/sql/01_esquema_estrella.sql
psql_su -d aerolinea_dw -q -f $P/data_warehouse/sql/02_cubo_olap.sql
psql_su -d aerolinea_dw -q -f $P/dashboard/sql/vistas_bi.sql

echo ">> Seguridad"
psql_su -d postgres \
  -v pw_nifi="$PG_PW_NIFI" -v pw_simulador="$PG_PW_SIMULADOR" -v pw_airflow="$PG_PW_AIRFLOW" \
  -v pw_metabase="$PG_PW_METABASE" -v pw_analista="$PG_PW_ANALISTA" -v pw_respaldo="$PG_PW_RESPALDO" \
  -f $P/seguridad/postgresql/01_roles_cluster.sql
psql_su -d aerolinea_oltp -f $P/seguridad/postgresql/02_permisos_oltp.sql
psql_su -d aerolinea_dw   -f $P/seguridad/postgresql/03_permisos_dw.sql

psql_su -d aerolinea_oltp -At -c "SELECT 'vuelos en la fuente: ' || COUNT(*) FROM operaciones.vuelos"
echo ">> PostgreSQL inicializado"
