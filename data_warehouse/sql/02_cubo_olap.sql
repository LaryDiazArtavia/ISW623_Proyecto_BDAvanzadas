-- =============================================================================
-- Cubo OLAP materializado + vistas de resumen
-- Las medidas se almacenan como SUMAS (aditivas). Los indicadores derivados
-- (ocupación, puntualidad, retraso promedio) se calculan como cociente de sumas,
-- nunca como promedio de promedios, por lo que son correctos en cualquier nivel
-- de agregación (incluidos los subtotales de CUBE/ROLLUP).
-- Idempotente.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. Cubo materializado: CUBE(mes, ruta, clima de origen, franja horaria)
--    Se materializan TODAS las combinaciones de agregación (2^4 = 16 grupos).
--    Los niveles agregados se rotulan 'TOTAL' para poder indexar y para que la
--    actualización CONCURRENTLY sea posible (requiere índice único sin nulos).
-- ---------------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS dw.mv_cubo_vuelos AS
SELECT
    GROUPING(f.anio_mes, r.nombre_ruta, c.condicion, h.franja)::SMALLINT AS nivel_agregacion,
    COALESCE(f.anio_mes, 'TOTAL')                           AS anio_mes,
    COALESCE(r.nombre_ruta, 'TOTAL')                        AS ruta,
    COALESCE(c.condicion, 'TOTAL')                          AS clima_origen,
    COALESCE(h.franja, 'TOTAL')                             AS franja_horaria,
    SUM(v.cantidad_vuelos)::BIGINT                          AS vuelos,
    SUM(v.vuelos_operados)::BIGINT                          AS vuelos_operados,
    SUM(v.vuelos_cancelados)::BIGINT                        AS vuelos_cancelados,
    SUM(v.vuelos_puntuales)::BIGINT                         AS vuelos_puntuales,
    SUM(v.pasajeros)::BIGINT                                AS pasajeros,
    SUM(v.asientos_ofertados)::BIGINT                       AS asientos_ofertados,
    SUM(v.retraso_minutos)::BIGINT                          AS retraso_minutos,
    SUM(v.ingresos_usd)::NUMERIC(14,2)                      AS ingresos_usd,
    -- indicadores derivados (cociente de sumas)
    ROUND(100.0 * SUM(v.pasajeros) / NULLIF(SUM(v.asientos_ofertados), 0), 2)       AS ocupacion_pct,
    ROUND(100.0 * SUM(v.vuelos_puntuales) / NULLIF(SUM(v.vuelos_operados), 0), 2)   AS puntualidad_pct,
    ROUND(SUM(v.retraso_minutos)::NUMERIC / NULLIF(SUM(v.vuelos_operados), 0), 2)   AS retraso_promedio_min,
    ROUND(100.0 * SUM(v.vuelos_cancelados) / NULLIF(SUM(v.cantidad_vuelos), 0), 2)  AS cancelacion_pct
FROM dw.fact_vuelos v
JOIN dw.dim_fecha f ON f.fecha_key = v.fecha_key
JOIN dw.dim_ruta  r ON r.ruta_key  = v.ruta_key
JOIN dw.dim_clima c ON c.clima_key = v.clima_origen_key
JOIN dw.dim_hora  h ON h.hora_key  = v.hora_key
GROUP BY CUBE (f.anio_mes, r.nombre_ruta, c.condicion, h.franja)
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_cubo_vuelos
    ON dw.mv_cubo_vuelos (nivel_agregacion, anio_mes, ruta, clima_origen, franja_horaria);

-- ---------------------------------------------------------------------------
-- 2. Resumen mensual por ruta (consulta frecuente del dashboard)
-- ---------------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS dw.mv_resumen_mensual_ruta AS
SELECT
    f.anio, f.mes, f.anio_mes, r.codigo_ruta, r.nombre_ruta,
    SUM(v.cantidad_vuelos)::BIGINT     AS vuelos,
    SUM(v.vuelos_operados)::BIGINT     AS vuelos_operados,
    SUM(v.vuelos_cancelados)::BIGINT   AS vuelos_cancelados,
    SUM(v.vuelos_puntuales)::BIGINT    AS vuelos_puntuales,
    SUM(v.pasajeros)::BIGINT           AS pasajeros,
    SUM(v.asientos_ofertados)::BIGINT  AS asientos_ofertados,
    SUM(v.retraso_minutos)::BIGINT     AS retraso_minutos,
    SUM(v.ingresos_usd)::NUMERIC(14,2) AS ingresos_usd,
    ROUND(100.0 * SUM(v.pasajeros) / NULLIF(SUM(v.asientos_ofertados), 0), 2)     AS ocupacion_pct,
    ROUND(100.0 * SUM(v.vuelos_puntuales) / NULLIF(SUM(v.vuelos_operados), 0), 2) AS puntualidad_pct,
    ROUND(SUM(v.retraso_minutos)::NUMERIC / NULLIF(SUM(v.vuelos_operados), 0), 2) AS retraso_promedio_min
FROM dw.fact_vuelos v
JOIN dw.dim_fecha f ON f.fecha_key = v.fecha_key
JOIN dw.dim_ruta  r ON r.ruta_key  = v.ruta_key
GROUP BY f.anio, f.mes, f.anio_mes, r.codigo_ruta, r.nombre_ruta
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_resumen_mensual_ruta
    ON dw.mv_resumen_mensual_ruta (anio, mes, codigo_ruta);

-- ---------------------------------------------------------------------------
-- 3. Refresco del cubo. REFRESH exige ser dueño de la vista; esta función
--    SECURITY DEFINER permite que el rol ETL refresque sin ser dueño (mínimo
--    privilegio). La primera vez (sin datos) no se puede usar CONCURRENTLY.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION dw.refrescar_cubo() RETURNS TABLE (vista TEXT, filas BIGINT)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dw, pg_temp AS $$
DECLARE
    v TEXT;
BEGIN
    FOREACH v IN ARRAY ARRAY['mv_cubo_vuelos', 'mv_resumen_mensual_ruta'] LOOP
        IF (SELECT relispopulated FROM pg_class WHERE oid = ('dw.' || v)::regclass) THEN
            EXECUTE format('REFRESH MATERIALIZED VIEW CONCURRENTLY dw.%I', v);
        ELSE
            EXECUTE format('REFRESH MATERIALIZED VIEW dw.%I', v);
        END IF;
        vista := v;
        EXECUTE format('SELECT COUNT(*) FROM dw.%I', v) INTO filas;
        RETURN NEXT;
    END LOOP;
END;
$$;
REVOKE ALL ON FUNCTION dw.refrescar_cubo() FROM PUBLIC;
