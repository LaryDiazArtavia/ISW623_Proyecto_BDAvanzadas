-- =============================================================================
-- Roles del clúster PostgreSQL (mínimo privilegio). Se ejecuta como superusuario.
-- Las contraseñas llegan como variables de psql (-v) desde variables de entorno.
-- Modelo: roles de GRUPO (NOLOGIN) que concentran permisos + usuarios de
-- SERVICIO (LOGIN) que solo heredan el grupo que necesitan.
-- =============================================================================
\set ON_ERROR_STOP on

SELECT 'CREATE ROLE ' || r || ' NOLOGIN'
FROM unnest(ARRAY['rol_lectura_fuente','rol_app_operaciones','rol_etl','rol_analista','rol_lectura_bi','rol_respaldo']) AS r
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r)
\gexec

SELECT format('CREATE ROLE %I LOGIN', u)
FROM unnest(ARRAY['usr_nifi','usr_simulador','usr_airflow','usr_metabase','usr_analista','usr_respaldo']) AS u
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = u)
\gexec

ALTER ROLE usr_nifi      PASSWORD :'pw_nifi'      CONNECTION LIMIT 10;
ALTER ROLE usr_simulador PASSWORD :'pw_simulador' CONNECTION LIMIT 5;
ALTER ROLE usr_airflow   PASSWORD :'pw_airflow'   CONNECTION LIMIT 20;
ALTER ROLE usr_metabase  PASSWORD :'pw_metabase'  CONNECTION LIMIT 15;
ALTER ROLE usr_analista  PASSWORD :'pw_analista'  CONNECTION LIMIT 5;
ALTER ROLE usr_respaldo  PASSWORD :'pw_respaldo'  CONNECTION LIMIT 2;

GRANT rol_lectura_fuente  TO usr_nifi;
GRANT rol_app_operaciones TO usr_simulador;
GRANT rol_etl             TO usr_airflow;
GRANT rol_lectura_bi      TO usr_metabase;
GRANT rol_analista        TO usr_analista;
GRANT rol_respaldo        TO usr_respaldo;
-- Rol predefinido de PostgreSQL 14+: lectura de todos los datos (solo para respaldos)
GRANT pg_read_all_data    TO rol_respaldo;

-- Cada usuario de servicio solo puede conectarse a la base que necesita
REVOKE CONNECT ON DATABASE aerolinea_oltp FROM PUBLIC;
REVOKE CONNECT ON DATABASE aerolinea_dw   FROM PUBLIC;
GRANT  CONNECT ON DATABASE aerolinea_oltp TO rol_lectura_fuente, rol_app_operaciones, rol_respaldo;
GRANT  CONNECT ON DATABASE aerolinea_dw   TO rol_etl, rol_analista, rol_lectura_bi, rol_respaldo;
