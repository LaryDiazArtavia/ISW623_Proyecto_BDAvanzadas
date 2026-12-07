-- =============================================================================
-- Consultas OLAP de análisis (ejecutar contra aerolinea_dw):
--   docker compose exec postgres psql -U aerolinea -d aerolinea_dw -f /proyecto/data_warehouse/sql/03_consultas_olap.sql
-- Todas las razones se calculan como cociente de sumas (medidas aditivas).
-- =============================================================================
\pset footer off

\echo '=== Q1. ROLLUP año > trimestre > mes: subtotales jerárquicos de la dimensión tiempo ==='
SELECT
    CASE WHEN GROUPING(f.anio) = 1 THEN 'TOTAL GENERAL' ELSE f.anio::TEXT END                     AS anio,
    CASE WHEN GROUPING(f.trimestre) = 1 THEN CASE WHEN GROUPING(f.anio) = 0 THEN 'Subtotal año' END
         ELSE 'T' || f.trimestre END                                                                AS trimestre,
    CASE WHEN GROUPING(f.nombre_mes) = 1 THEN CASE WHEN GROUPING(f.trimestre) = 0 THEN 'Subtotal trimestre' END
         ELSE f.nombre_mes END                                                                      AS mes,
    SUM(v.cantidad_vuelos)                                                    AS vuelos,
    SUM(v.pasajeros)                                                          AS pasajeros,
    SUM(v.ingresos_usd)                                                       AS ingresos_usd,
    ROUND(100.0 * SUM(v.pasajeros) / NULLIF(SUM(v.asientos_ofertados), 0), 1) AS ocupacion_pct,
    ROUND(100.0 * SUM(v.vuelos_puntuales) / NULLIF(SUM(v.vuelos_operados), 0), 1) AS puntualidad_pct
FROM dw.fact_vuelos v
JOIN dw.dim_fecha f ON f.fecha_key = v.fecha_key
GROUP BY ROLLUP (f.anio, f.trimestre, (f.mes, f.nombre_mes))
ORDER BY f.anio NULLS LAST, f.trimestre NULLS LAST, MIN(f.mes) NULLS LAST, GROUPING(f.nombre_mes);

\echo '=== Q2. ROLLUP región de origen > ruta: retraso acumulado y promedio ==='
SELECT
    COALESCE(r.origen_region, 'TOTAL GENERAL')                                AS region_origen,
    COALESCE(r.nombre_ruta, CASE WHEN GROUPING(r.origen_region) = 0 THEN 'Subtotal región' END) AS ruta,
    SUM(v.vuelos_operados)                                                    AS vuelos_operados,
    SUM(v.retraso_minutos)                                                    AS retraso_acumulado_min,
    ROUND(SUM(v.retraso_minutos)::NUMERIC / NULLIF(SUM(v.vuelos_operados), 0), 1) AS retraso_promedio_min
FROM dw.fact_vuelos v
JOIN dw.dim_ruta r ON r.ruta_key = v.ruta_key
GROUP BY ROLLUP (r.origen_region, r.nombre_ruta)
ORDER BY r.origen_region NULLS LAST, r.nombre_ruta NULLS LAST;

\echo '=== Q3. CUBE ruta x clima de origen: todas las combinaciones con subtotales ==='
SELECT
    CASE WHEN GROUPING(r.nombre_ruta) = 1 THEN 'TODAS' ELSE r.nombre_ruta END AS ruta,
    CASE WHEN GROUPING(c.condicion) = 1 THEN 'TODOS' ELSE c.condicion END     AS clima_origen,
    SUM(v.cantidad_vuelos)                                                    AS vuelos,
    ROUND(SUM(v.retraso_minutos)::NUMERIC / NULLIF(SUM(v.vuelos_operados), 0), 1)  AS retraso_promedio_min,
    ROUND(100.0 * SUM(v.vuelos_cancelados) / NULLIF(SUM(v.cantidad_vuelos), 0), 1) AS cancelacion_pct
FROM dw.fact_vuelos v
JOIN dw.dim_ruta  r ON r.ruta_key  = v.ruta_key
JOIN dw.dim_clima c ON c.clima_key = v.clima_origen_key
GROUP BY CUBE (r.nombre_ruta, c.condicion)
ORDER BY GROUPING(r.nombre_ruta), r.nombre_ruta, GROUPING(c.condicion), MIN(c.severidad);

\echo '=== Q4. CUBE franja horaria x tipo de día: puntualidad ==='
SELECT
    COALESCE(h.franja, 'TODAS')                                              AS franja,
    CASE WHEN GROUPING(f.es_fin_semana) = 1 THEN 'TODOS'
         WHEN f.es_fin_semana THEN 'Fin de semana' ELSE 'Entre semana' END  AS tipo_dia,
    SUM(v.vuelos_operados)                                                   AS vuelos_operados,
    ROUND(100.0 * SUM(v.vuelos_puntuales) / NULLIF(SUM(v.vuelos_operados), 0), 1) AS puntualidad_pct
FROM dw.fact_vuelos v
JOIN dw.dim_hora  h ON h.hora_key  = v.hora_key
JOIN dw.dim_fecha f ON f.fecha_key = v.fecha_key
GROUP BY CUBE (h.franja, f.es_fin_semana)
ORDER BY GROUPING(h.franja), MIN(h.orden_franja), GROUPING(f.es_fin_semana), f.es_fin_semana;

\echo '=== Q5. GROUPING SETS sobre fact_reservas: ingresos por canal, por ruta y total ==='
SELECT
    CASE GROUPING(c.nombre, r.nombre_ruta) WHEN 1 THEN 'Por canal' WHEN 2 THEN 'Por ruta' WHEN 3 THEN 'Total' END AS corte,
    COALESCE(c.nombre, '-')                    AS canal,
    COALESCE(r.nombre_ruta, '-')               AS ruta,
    SUM(fr.cantidad_reservas)                  AS reservas,
    SUM(fr.monto_usd)                          AS ingresos_usd,
    ROUND(SUM(fr.monto_usd) / NULLIF(SUM(fr.pasajeros), 0), 2)                  AS ingreso_por_pasajero,
    ROUND(SUM(fr.dias_anticipacion)::NUMERIC / NULLIF(SUM(fr.cantidad_reservas), 0), 1) AS anticipacion_prom_dias
FROM dw.fact_reservas fr
JOIN dw.dim_canal c ON c.canal_key = fr.canal_key
JOIN dw.dim_ruta  r ON r.ruta_key  = fr.ruta_key
WHERE fr.estado <> 'cancelada'
GROUP BY GROUPING SETS ((c.nombre), (r.nombre_ruta), ())
ORDER BY 1, ingresos_usd DESC;

\echo '=== Q6. Lectura del cubo materializado: slice (clima = Tormenta) y dice por franja ==='
SELECT anio_mes, ruta, franja_horaria, vuelos, retraso_promedio_min, puntualidad_pct, cancelacion_pct
FROM dw.mv_cubo_vuelos
WHERE clima_origen = 'Tormenta' AND anio_mes = 'TOTAL' AND ruta = 'TOTAL'
ORDER BY franja_horaria;

\echo '=== Q7. Comprobación de aditividad: el total del cubo coincide con la tabla de hechos ==='
SELECT 'cubo (nivel 15 = total general)' AS origen, vuelos, pasajeros, retraso_minutos, ingresos_usd
FROM dw.mv_cubo_vuelos WHERE nivel_agregacion = 15
UNION ALL
SELECT 'fact_vuelos', SUM(cantidad_vuelos), SUM(pasajeros), SUM(retraso_minutos), SUM(ingresos_usd)
FROM dw.fact_vuelos;
