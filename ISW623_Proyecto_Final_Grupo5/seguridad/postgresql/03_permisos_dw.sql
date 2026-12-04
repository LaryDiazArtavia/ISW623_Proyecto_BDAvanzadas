-- =============================================================================
-- Permisos en el data warehouse aerolinea_dw (esquemas dw y bi)
-- =============================================================================
\set ON_ERROR_STOP on
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA dw FROM PUBLIC;

-- ETL (Airflow): carga dimensiones y hechos, registra auditoría y refresca el cubo.
-- Sin DELETE, TRUNCATE ni DDL: las cargas son upsert idempotentes.
GRANT USAGE ON SCHEMA dw TO rol_etl;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA dw TO rol_etl;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA dw TO rol_etl;
GRANT EXECUTE ON FUNCTION dw.refrescar_cubo(), dw.poblar_fechas(DATE, DATE) TO rol_etl;

-- Analista: solo lectura de todo el modelo dimensional (no contiene datos personales).
GRANT USAGE ON SCHEMA dw, bi TO rol_analista;
GRANT SELECT ON ALL TABLES IN SCHEMA dw TO rol_analista;
GRANT SELECT ON ALL TABLES IN SCHEMA bi TO rol_analista;

-- Metabase: únicamente la capa semántica bi.
GRANT USAGE ON SCHEMA bi TO rol_lectura_bi;
GRANT SELECT ON ALL TABLES IN SCHEMA bi TO rol_lectura_bi;

-- Objetos futuros
ALTER DEFAULT PRIVILEGES IN SCHEMA dw GRANT SELECT, INSERT, UPDATE ON TABLES TO rol_etl;
ALTER DEFAULT PRIVILEGES IN SCHEMA dw GRANT SELECT ON TABLES TO rol_analista;
ALTER DEFAULT PRIVILEGES IN SCHEMA bi GRANT SELECT ON TABLES TO rol_analista, rol_lectura_bi;
