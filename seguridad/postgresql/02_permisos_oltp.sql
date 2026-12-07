-- =============================================================================
-- Permisos en la base fuente aerolinea_oltp (esquema operaciones)
-- =============================================================================
\set ON_ERROR_STOP on
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA operaciones FROM PUBLIC;

GRANT USAGE ON SCHEMA operaciones TO rol_lectura_fuente, rol_app_operaciones;

-- NiFi (extracción incremental): solo lectura de las tablas que se llevan al lake.
GRANT SELECT ON operaciones.aeropuertos, operaciones.rutas, operaciones.aeronaves, operaciones.vuelos
    TO rol_lectura_fuente;
-- Minimización (Ley 8968, art. 6): de tripulantes solo puede ver columnas no personales.
GRANT SELECT (id_tripulante, cargo, actualizado_en) ON operaciones.tripulantes TO rol_lectura_fuente;

-- Aplicación de operaciones (simulador en vivo): registra y actualiza vuelos; lee catálogos.
GRANT SELECT ON ALL TABLES IN SCHEMA operaciones TO rol_app_operaciones;
GRANT INSERT, UPDATE ON operaciones.vuelos TO rol_app_operaciones;

-- Vista para consultas de recursos humanos sin exponer identidad completa
CREATE OR REPLACE VIEW operaciones.v_tripulantes_protegida AS
SELECT id_tripulante,
       LEFT(nombre, 1) || '. ' || LEFT(apellidos, 1) || '.'      AS iniciales,
       cargo,
       'LIC-***-' || RIGHT(licencia, 2)                           AS licencia_enmascarada
FROM operaciones.tripulantes;
GRANT SELECT ON operaciones.v_tripulantes_protegida TO rol_lectura_fuente;
