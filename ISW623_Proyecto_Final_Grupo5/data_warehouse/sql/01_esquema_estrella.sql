-- =============================================================================
-- Data Warehouse de la Aerolínea Regional — esquema estrella (constelación)
-- Base de datos: aerolinea_dw   Esquema: dw
--
-- Hechos:
--   dw.fact_vuelos    granularidad: UNA FILA POR OPERACIÓN DE VUELO (id_operacion)
--   dw.fact_reservas  granularidad: UNA FILA POR RESERVA (id_reserva)
-- Dimensiones conformadas: dim_fecha (tiempo, con roles), dim_hora, dim_ruta,
--   dim_aeronave, dim_clima (con roles origen/destino), dim_canal.
--
-- Todas las medidas de los hechos son ADITIVAS (conteos y sumas). Los indicadores
-- no aditivos (ocupación, puntualidad, retraso promedio, tarifa promedio) se
-- calculan SIEMPRE como cociente de sumas después de agregar (ver 02_cubo_olap.sql).
--
-- Claves: cada dimensión tiene clave sustituta entera (IDENTITY) independiente de
-- la clave natural de la fuente. dim_fecha usa la clave inteligente AAAAMMDD,
-- práctica estándar de Kimball para la dimensión tiempo. Los miembros "desconocido"
-- usan la clave 0 para no dejar claves foráneas nulas.
-- Idempotente: puede ejecutarse varias veces.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS dw;

-- ---------------------------------------------------------------------------
-- Dimensión tiempo (calendario precargado 2025-2027)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_fecha (
    fecha_key        INTEGER PRIMARY KEY,           -- AAAAMMDD
    fecha            DATE NOT NULL UNIQUE,
    anio             SMALLINT NOT NULL,
    trimestre        SMALLINT NOT NULL,
    mes              SMALLINT NOT NULL,
    nombre_mes       VARCHAR(12) NOT NULL,
    anio_mes         CHAR(7) NOT NULL,              -- '2026-03'
    semana_iso       SMALLINT NOT NULL,
    dia              SMALLINT NOT NULL,
    dia_semana       SMALLINT NOT NULL,             -- 1 = lunes ... 7 = domingo
    nombre_dia       VARCHAR(12) NOT NULL,
    es_fin_semana    BOOLEAN NOT NULL,
    es_feriado       BOOLEAN NOT NULL DEFAULT FALSE,
    nombre_feriado   VARCHAR(80),
    es_semana_santa  BOOLEAN NOT NULL DEFAULT FALSE,
    temporada        VARCHAR(20) NOT NULL           -- 'Seca (alta)' / 'Lluviosa (baja)'
);

-- Función que puebla el calendario para un rango (la usa también la carga ETL cuando
-- llegan fechas fuera del rango precargado).
CREATE OR REPLACE FUNCTION dw.poblar_fechas(desde DATE, hasta DATE) RETURNS INTEGER
LANGUAGE sql AS $$
    WITH nuevas AS (
        INSERT INTO dw.dim_fecha (fecha_key, fecha, anio, trimestre, mes, nombre_mes, anio_mes,
                                  semana_iso, dia, dia_semana, nombre_dia, es_fin_semana, temporada)
        SELECT TO_CHAR(d, 'YYYYMMDD')::INTEGER,
               d::DATE,
               EXTRACT(YEAR FROM d),
               EXTRACT(QUARTER FROM d),
               EXTRACT(MONTH FROM d),
               (ARRAY['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto',
                      'Septiembre','Octubre','Noviembre','Diciembre'])[EXTRACT(MONTH FROM d)],
               TO_CHAR(d, 'YYYY-MM'),
               EXTRACT(WEEK FROM d),
               EXTRACT(DAY FROM d),
               EXTRACT(ISODOW FROM d),
               (ARRAY['Lunes','Martes','Miércoles','Jueves','Viernes','Sábado','Domingo'])[EXTRACT(ISODOW FROM d)],
               EXTRACT(ISODOW FROM d) IN (6, 7),
               CASE WHEN EXTRACT(MONTH FROM d) BETWEEN 5 AND 11 THEN 'Lluviosa (baja)' ELSE 'Seca (alta)' END
        FROM generate_series(desde, hasta, INTERVAL '1 day') AS d
        ON CONFLICT (fecha_key) DO NOTHING
        RETURNING 1)
    SELECT COUNT(*)::INTEGER FROM nuevas;
$$;

SELECT dw.poblar_fechas(DATE '2025-01-01', DATE '2027-12-31');

-- Miembro desconocido
INSERT INTO dw.dim_fecha VALUES (0, DATE '1900-01-01', 1900, 1, 1, 'Desconocido', '1900-01', 1, 1, 1,
                                 'Desconocido', FALSE, FALSE, NULL, FALSE, 'Desconocida')
ON CONFLICT (fecha_key) DO NOTHING;

-- Feriados de Costa Rica 2025-2027 y Semana Santa
UPDATE dw.dim_fecha f SET es_feriado = TRUE, nombre_feriado = x.nombre
FROM (VALUES
    ('2025-01-01','Año Nuevo'), ('2025-04-11','Día de Juan Santamaría'), ('2025-04-17','Jueves Santo'),
    ('2025-04-18','Viernes Santo'), ('2025-05-01','Día del Trabajador'),
    ('2025-07-25','Anexión del Partido de Nicoya'), ('2025-08-02','Virgen de los Ángeles'),
    ('2025-08-15','Día de la Madre'), ('2025-09-15','Día de la Independencia'),
    ('2025-12-01','Abolición del Ejército'), ('2025-12-25','Navidad'),
    ('2026-01-01','Año Nuevo'), ('2026-04-02','Jueves Santo'), ('2026-04-03','Viernes Santo'),
    ('2026-04-11','Día de Juan Santamaría'), ('2026-05-01','Día del Trabajador'),
    ('2026-07-25','Anexión del Partido de Nicoya'), ('2026-08-02','Virgen de los Ángeles'),
    ('2026-08-15','Día de la Madre'), ('2026-09-15','Día de la Independencia'),
    ('2026-12-01','Abolición del Ejército'), ('2026-12-25','Navidad'),
    ('2027-01-01','Año Nuevo'), ('2027-03-25','Jueves Santo'), ('2027-03-26','Viernes Santo'),
    ('2027-04-11','Día de Juan Santamaría'), ('2027-05-01','Día del Trabajador'),
    ('2027-07-25','Anexión del Partido de Nicoya'), ('2027-08-02','Virgen de los Ángeles'),
    ('2027-08-15','Día de la Madre'), ('2027-09-15','Día de la Independencia'),
    ('2027-12-01','Abolición del Ejército'), ('2027-12-25','Navidad')
) AS x(fecha, nombre)
WHERE f.fecha = x.fecha::DATE AND NOT f.es_feriado;

UPDATE dw.dim_fecha SET es_semana_santa = TRUE
WHERE (fecha BETWEEN '2025-04-13' AND '2025-04-20')
   OR (fecha BETWEEN '2026-03-29' AND '2026-04-05')
   OR (fecha BETWEEN '2027-03-21' AND '2027-03-28');

-- ---------------------------------------------------------------------------
-- Dimensión hora del día (precargada)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_hora (
    hora_key   SMALLINT PRIMARY KEY,               -- 0..23
    hora_texto CHAR(5) NOT NULL,                   -- '06:00'
    franja     VARCHAR(20) NOT NULL,
    orden_franja SMALLINT NOT NULL
);
INSERT INTO dw.dim_hora
SELECT h, LPAD(h::TEXT, 2, '0') || ':00',
       CASE WHEN h < 6 THEN 'Madrugada' WHEN h < 12 THEN 'Mañana' WHEN h < 18 THEN 'Tarde' ELSE 'Noche' END,
       CASE WHEN h < 6 THEN 1 WHEN h < 12 THEN 2 WHEN h < 18 THEN 3 ELSE 4 END
FROM generate_series(0, 23) AS h
ON CONFLICT (hora_key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Dimensión ruta (SCD tipo 1: se sobrescriben cambios de atributos)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_ruta (
    ruta_key        INTEGER GENERATED BY DEFAULT AS IDENTITY (START WITH 1) PRIMARY KEY,
    codigo_ruta     VARCHAR(10) NOT NULL UNIQUE,   -- clave natural
    nombre_ruta     VARCHAR(40) NOT NULL,          -- 'SJO → LIR'
    origen_iata     CHAR(3) NOT NULL,
    origen_ciudad   VARCHAR(80) NOT NULL,
    origen_region   VARCHAR(40) NOT NULL,
    destino_iata    CHAR(3) NOT NULL,
    destino_ciudad  VARCHAR(80) NOT NULL,
    destino_region  VARCHAR(40) NOT NULL,
    distancia_km    INTEGER NOT NULL,
    tarifa_base_usd NUMERIC(8,2) NOT NULL,
    actualizado_en  TIMESTAMP NOT NULL DEFAULT now()
);
INSERT INTO dw.dim_ruta (ruta_key, codigo_ruta, nombre_ruta, origen_iata, origen_ciudad, origen_region,
                         destino_iata, destino_ciudad, destino_region, distancia_km, tarifa_base_usd)
VALUES (0, 'N/D', 'Desconocida', '---', 'Desconocida', 'Desconocida', '---', 'Desconocida', 'Desconocida', 0, 0)
ON CONFLICT (ruta_key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Dimensión aeronave (SCD tipo 1)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_aeronave (
    aeronave_key     INTEGER GENERATED BY DEFAULT AS IDENTITY (START WITH 1) PRIMARY KEY,
    matricula        VARCHAR(10) NOT NULL UNIQUE,  -- clave natural
    modelo           VARCHAR(60) NOT NULL,
    categoria        VARCHAR(30) NOT NULL,         -- 'Turbohélice regional' / 'Monomotor/avioneta'
    capacidad        INTEGER NOT NULL CHECK (capacidad >= 0),
    anio_fabricacion INTEGER NOT NULL,
    actualizado_en   TIMESTAMP NOT NULL DEFAULT now()
);
INSERT INTO dw.dim_aeronave (aeronave_key, matricula, modelo, categoria, capacidad, anio_fabricacion)
VALUES (0, 'N/D', 'Desconocida', 'Desconocida', 0, 1900)
ON CONFLICT (aeronave_key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Dimensión clima (rol de origen y de destino en fact_vuelos)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_clima (
    clima_key   INTEGER GENERATED BY DEFAULT AS IDENTITY (START WITH 1) PRIMARY KEY,
    condicion   VARCHAR(20) NOT NULL UNIQUE,
    severidad   SMALLINT NOT NULL,                 -- 0 sin dato, 1 soleado ... 4 tormenta
    es_adverso  BOOLEAN NOT NULL
);
INSERT INTO dw.dim_clima (clima_key, condicion, severidad, es_adverso) VALUES
    (0, 'Sin dato', 0, FALSE), (1, 'Soleado', 1, FALSE), (2, 'Nublado', 2, FALSE),
    (3, 'Lluvia', 3, TRUE), (4, 'Tormenta', 4, TRUE)
ON CONFLICT (clima_key) DO NOTHING;
SELECT setval(pg_get_serial_sequence('dw.dim_clima', 'clima_key'), GREATEST(4, (SELECT MAX(clima_key) FROM dw.dim_clima)));

-- ---------------------------------------------------------------------------
-- Dimensión canal de venta
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_canal (
    canal_key  INTEGER GENERATED BY DEFAULT AS IDENTITY (START WITH 1) PRIMARY KEY,
    canal      VARCHAR(20) NOT NULL UNIQUE,
    nombre     VARCHAR(30) NOT NULL,
    tipo       VARCHAR(20) NOT NULL                -- 'Directo' / 'Intermediario'
);
INSERT INTO dw.dim_canal (canal_key, canal, nombre, tipo) VALUES
    (0, 'desconocido', 'Desconocido', 'Desconocido'), (1, 'web', 'Sitio web', 'Directo'),
    (2, 'app', 'Aplicación móvil', 'Directo'), (3, 'agencia', 'Agencia de viajes', 'Intermediario'),
    (4, 'call_center', 'Centro de llamadas', 'Directo')
ON CONFLICT (canal_key) DO NOTHING;
SELECT setval(pg_get_serial_sequence('dw.dim_canal', 'canal_key'), GREATEST(4, (SELECT MAX(canal_key) FROM dw.dim_canal)));

-- ---------------------------------------------------------------------------
-- Hecho: operaciones de vuelo. Grano = una operación (id_operacion).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.fact_vuelos (
    vuelo_key             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_operacion          VARCHAR(20) NOT NULL UNIQUE,  -- dimensión degenerada (clave natural)
    codigo_vuelo          VARCHAR(12) NOT NULL,         -- dimensión degenerada
    fecha_key             INTEGER  NOT NULL REFERENCES dw.dim_fecha(fecha_key),
    hora_key              SMALLINT NOT NULL REFERENCES dw.dim_hora(hora_key),
    ruta_key              INTEGER  NOT NULL REFERENCES dw.dim_ruta(ruta_key),
    aeronave_key          INTEGER  NOT NULL REFERENCES dw.dim_aeronave(aeronave_key),
    clima_origen_key      INTEGER  NOT NULL REFERENCES dw.dim_clima(clima_key),
    clima_destino_key     INTEGER  NOT NULL REFERENCES dw.dim_clima(clima_key),
    -- medidas aditivas
    cantidad_vuelos       SMALLINT NOT NULL DEFAULT 1 CHECK (cantidad_vuelos = 1),
    vuelos_operados       SMALLINT NOT NULL CHECK (vuelos_operados IN (0, 1)),
    vuelos_cancelados     SMALLINT NOT NULL CHECK (vuelos_cancelados IN (0, 1)),
    vuelos_puntuales      SMALLINT NOT NULL CHECK (vuelos_puntuales IN (0, 1)),   -- retraso <= 15 min
    vuelos_retrasados     SMALLINT NOT NULL CHECK (vuelos_retrasados IN (0, 1)),  -- retraso > 15 min
    pasajeros             INTEGER  NOT NULL CHECK (pasajeros >= 0),
    asientos_ofertados    INTEGER  NOT NULL CHECK (asientos_ofertados >= 0),     -- 0 si se canceló
    retraso_minutos       INTEGER  NOT NULL CHECK (retraso_minutos >= 0),        -- 0 si se canceló
    reservas_confirmadas  INTEGER  NOT NULL DEFAULT 0 CHECK (reservas_confirmadas >= 0),
    pasajeros_no_show     INTEGER  NOT NULL DEFAULT 0 CHECK (pasajeros_no_show >= 0),
    ingresos_usd          NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (ingresos_usd >= 0),
    -- marcas de calidad (no son medidas)
    retraso_atipico       BOOLEAN NOT NULL DEFAULT FALSE,
    clima_sin_dato        BOOLEAN NOT NULL DEFAULT FALSE,
    -- auditoría
    lote_carga            VARCHAR(80) NOT NULL,
    cargado_en            TIMESTAMP NOT NULL DEFAULT now(),
    actualizado_en        TIMESTAMP NOT NULL DEFAULT now(),
    CHECK (pasajeros <= asientos_ofertados),
    CHECK (vuelos_operados + vuelos_cancelados = 1),
    CHECK (vuelos_puntuales + vuelos_retrasados = vuelos_operados)
);
CREATE INDEX IF NOT EXISTS idx_fv_fecha    ON dw.fact_vuelos(fecha_key);
CREATE INDEX IF NOT EXISTS idx_fv_hora     ON dw.fact_vuelos(hora_key);
CREATE INDEX IF NOT EXISTS idx_fv_ruta     ON dw.fact_vuelos(ruta_key);
CREATE INDEX IF NOT EXISTS idx_fv_aeronave ON dw.fact_vuelos(aeronave_key);
CREATE INDEX IF NOT EXISTS idx_fv_clima    ON dw.fact_vuelos(clima_origen_key);

-- ---------------------------------------------------------------------------
-- Hecho: reservas. Grano = una reserva (id_reserva). Sin datos personales.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.fact_reservas (
    reserva_key         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_reserva          VARCHAR(40) NOT NULL UNIQUE,   -- dimensión degenerada
    id_operacion        VARCHAR(20) NOT NULL,          -- dimensión degenerada (enlaza con fact_vuelos)
    estado              VARCHAR(12) NOT NULL CHECK (estado IN ('confirmada','cancelada','no_show')),
    fecha_vuelo_key     INTEGER NOT NULL REFERENCES dw.dim_fecha(fecha_key),   -- rol: fecha del vuelo
    fecha_reserva_key   INTEGER NOT NULL REFERENCES dw.dim_fecha(fecha_key),   -- rol: fecha de compra
    ruta_key            INTEGER NOT NULL REFERENCES dw.dim_ruta(ruta_key),
    canal_key           INTEGER NOT NULL REFERENCES dw.dim_canal(canal_key),
    -- medidas aditivas
    cantidad_reservas   SMALLINT NOT NULL DEFAULT 1 CHECK (cantidad_reservas = 1),
    pasajeros           SMALLINT NOT NULL CHECK (pasajeros > 0),
    monto_usd           NUMERIC(12,2) NOT NULL CHECK (monto_usd >= 0),
    dias_anticipacion   INTEGER NOT NULL CHECK (dias_anticipacion >= 0),   -- se promedia como SUM/SUM(cantidad)
    -- marca de calidad
    pasaporte_invalido  BOOLEAN NOT NULL DEFAULT FALSE,
    lote_carga          VARCHAR(80) NOT NULL,
    cargado_en          TIMESTAMP NOT NULL DEFAULT now(),
    actualizado_en      TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_fr_fecha_vuelo ON dw.fact_reservas(fecha_vuelo_key);
CREATE INDEX IF NOT EXISTS idx_fr_ruta        ON dw.fact_reservas(ruta_key);
CREATE INDEX IF NOT EXISTS idx_fr_canal       ON dw.fact_reservas(canal_key);
CREATE INDEX IF NOT EXISTS idx_fr_operacion   ON dw.fact_reservas(id_operacion);

-- ---------------------------------------------------------------------------
-- Auditoría de cargas y de calidad
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.control_cargas (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lote_carga       VARCHAR(80) NOT NULL,
    tabla            VARCHAR(40) NOT NULL,
    indicador        VARCHAR(40) NOT NULL,
    valor_curated    NUMERIC(16,2) NOT NULL,
    valor_dw         NUMERIC(16,2) NOT NULL,
    cuadra           BOOLEAN NOT NULL,
    ejecutado_en     TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dw.calidad_resultados (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lote_calidad     VARCHAR(80) NOT NULL,
    fuente           VARCHAR(30) NOT NULL,
    regla            VARCHAR(10) NOT NULL,
    descripcion      VARCHAR(160) NOT NULL,
    accion           VARCHAR(10) NOT NULL CHECK (accion IN ('corregir','rechazar','marcar')),
    registros        INTEGER NOT NULL,
    ejecutado_en     TIMESTAMP NOT NULL DEFAULT now(),
    UNIQUE (lote_calidad, fuente, regla)
);
