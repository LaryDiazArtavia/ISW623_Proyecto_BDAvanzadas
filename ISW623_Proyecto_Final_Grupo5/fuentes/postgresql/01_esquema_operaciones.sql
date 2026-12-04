-- Fuente relacional: sistema de operaciones de la aerolínea (OLTP)
-- Generado por fuentes/generador/generar_datos.py. No editar a mano.
CREATE SCHEMA IF NOT EXISTS operaciones;

CREATE TABLE IF NOT EXISTS operaciones.aeropuertos (
    codigo_iata     CHAR(3) PRIMARY KEY,
    nombre          VARCHAR(120) NOT NULL,
    ciudad          VARCHAR(80)  NOT NULL,
    provincia       VARCHAR(80)  NOT NULL,
    region          VARCHAR(40)  NOT NULL,
    actualizado_en  TIMESTAMP    NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS operaciones.rutas (
    codigo_ruta      VARCHAR(5) PRIMARY KEY,
    origen           CHAR(3) NOT NULL REFERENCES operaciones.aeropuertos(codigo_iata),
    destino          CHAR(3) NOT NULL REFERENCES operaciones.aeropuertos(codigo_iata),
    distancia_km     INTEGER NOT NULL,
    tarifa_base_usd  NUMERIC(8,2) NOT NULL,
    actualizado_en   TIMESTAMP NOT NULL DEFAULT now(),
    CHECK (origen <> destino)
);

CREATE TABLE IF NOT EXISTS operaciones.aeronaves (
    matricula         VARCHAR(10) PRIMARY KEY,
    modelo            VARCHAR(60) NOT NULL,
    capacidad         INTEGER NOT NULL CHECK (capacidad > 0),
    anio_fabricacion  INTEGER NOT NULL,
    actualizado_en    TIMESTAMP NOT NULL DEFAULT now()
);

-- Contiene datos personales de empleados (nombre, licencia): ver seguridad/clasificacion_datos.md
CREATE TABLE IF NOT EXISTS operaciones.tripulantes (
    id_tripulante   VARCHAR(6) PRIMARY KEY,
    nombre          VARCHAR(60) NOT NULL,
    apellidos       VARCHAR(80) NOT NULL,
    cargo           VARCHAR(20) NOT NULL,
    licencia        VARCHAR(20) NOT NULL,
    actualizado_en  TIMESTAMP NOT NULL DEFAULT now()
);

-- El sistema de captura de operaciones es antiguo y no valida pasajeros ni el
-- formato de los textos: esas anomalías se corrigen o rechazan en la zona curated.
CREATE TABLE IF NOT EXISTS operaciones.vuelos (
    id_operacion            VARCHAR(20) PRIMARY KEY,
    codigo_vuelo            VARCHAR(12) NOT NULL,
    fecha                   DATE NOT NULL,
    hora_salida_programada  TIME NOT NULL,
    codigo_ruta             VARCHAR(5) NOT NULL REFERENCES operaciones.rutas(codigo_ruta),
    matricula               VARCHAR(10) NOT NULL REFERENCES operaciones.aeronaves(matricula),
    id_piloto               VARCHAR(6) NOT NULL REFERENCES operaciones.tripulantes(id_tripulante),
    id_copiloto             VARCHAR(6) NOT NULL REFERENCES operaciones.tripulantes(id_tripulante),
    pasajeros               INTEGER,
    estado                  VARCHAR(20) NOT NULL,
    actualizado_en          TIMESTAMP NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_vuelos_actualizado ON operaciones.vuelos(actualizado_en);
CREATE INDEX IF NOT EXISTS idx_vuelos_fecha ON operaciones.vuelos(fecha);

-- Cualquier actualización mueve la marca de agua usada por la extracción incremental de NiFi
CREATE OR REPLACE FUNCTION operaciones.marcar_actualizacion() RETURNS trigger AS $$
BEGIN
    NEW.actualizado_en := clock_timestamp();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['aeropuertos','rutas','aeronaves','tripulantes','vuelos'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_%1$s_actualizado ON operaciones.%1$s', t);
        EXECUTE format('CREATE TRIGGER trg_%1$s_actualizado BEFORE UPDATE ON operaciones.%1$s
                        FOR EACH ROW EXECUTE FUNCTION operaciones.marcar_actualizacion()', t);
    END LOOP;
END $$;
