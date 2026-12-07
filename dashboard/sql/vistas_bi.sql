-- =============================================================================
-- Capa semántica para Metabase (esquema bi). El usuario de Metabase solo puede
-- leer estas vistas: no ve tablas internas, auditoría ni ningún dato personal.
-- =============================================================================
CREATE SCHEMA IF NOT EXISTS bi;

CREATE OR REPLACE VIEW bi.vuelos AS
SELECT
    v.id_operacion,
    v.codigo_vuelo,
    f.fecha,
    f.anio_mes,
    f.nombre_dia                 AS dia_semana,
    f.es_fin_semana,
    f.es_feriado,
    f.es_semana_santa,
    f.temporada,
    h.hora_key                   AS hora_salida,
    h.franja                     AS franja_horaria,
    r.nombre_ruta                AS ruta,
    r.origen_iata                AS origen,
    r.origen_ciudad,
    r.destino_iata               AS destino,
    r.destino_ciudad,
    r.origen_region,
    a.matricula,
    a.modelo                     AS modelo_aeronave,
    a.categoria                  AS categoria_aeronave,
    co.condicion                 AS clima_origen,
    co.es_adverso                AS clima_origen_adverso,
    cd.condicion                 AS clima_destino,
    v.cantidad_vuelos,
    v.vuelos_operados,
    v.vuelos_cancelados,
    v.vuelos_puntuales,
    v.vuelos_retrasados,
    v.pasajeros,
    v.asientos_ofertados,
    v.retraso_minutos,
    v.reservas_confirmadas,
    v.pasajeros_no_show,
    v.ingresos_usd,
    v.retraso_atipico,
    v.clima_sin_dato
FROM dw.fact_vuelos v
JOIN dw.dim_fecha    f  ON f.fecha_key  = v.fecha_key
JOIN dw.dim_hora     h  ON h.hora_key   = v.hora_key
JOIN dw.dim_ruta     r  ON r.ruta_key   = v.ruta_key
JOIN dw.dim_aeronave a  ON a.aeronave_key = v.aeronave_key
JOIN dw.dim_clima    co ON co.clima_key = v.clima_origen_key
JOIN dw.dim_clima    cd ON cd.clima_key = v.clima_destino_key;

CREATE OR REPLACE VIEW bi.reservas AS
SELECT
    fr.id_reserva,
    fr.estado,
    fv.fecha                     AS fecha_vuelo,
    fc.fecha                     AS fecha_compra,
    r.nombre_ruta                AS ruta,
    c.nombre                     AS canal,
    c.tipo                       AS tipo_canal,
    fr.cantidad_reservas,
    fr.pasajeros,
    fr.monto_usd,
    fr.dias_anticipacion,
    CASE WHEN fr.dias_anticipacion < 3 THEN '1. Menos de 3 días'
         WHEN fr.dias_anticipacion < 10 THEN '2. 3 a 9 días'
         WHEN fr.dias_anticipacion < 30 THEN '3. 10 a 29 días'
         ELSE '4. 30 días o más' END AS rango_anticipacion
FROM dw.fact_reservas fr
JOIN dw.dim_fecha fv ON fv.fecha_key = fr.fecha_vuelo_key
JOIN dw.dim_fecha fc ON fc.fecha_key = fr.fecha_reserva_key
JOIN dw.dim_ruta  r  ON r.ruta_key   = fr.ruta_key
JOIN dw.dim_canal c  ON c.canal_key  = fr.canal_key;

CREATE OR REPLACE VIEW bi.cubo_vuelos AS
SELECT * FROM dw.mv_cubo_vuelos;

CREATE OR REPLACE VIEW bi.calidad_ultima_ejecucion AS
SELECT fuente, regla, descripcion, accion, registros, ejecutado_en
FROM dw.calidad_resultados
WHERE lote_calidad = (SELECT lote_calidad FROM dw.calidad_resultados ORDER BY ejecutado_en DESC LIMIT 1);
