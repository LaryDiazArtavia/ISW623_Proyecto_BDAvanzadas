"""Generador del histórico de las cuatro fuentes de la Aerolínea Regional.

Uso (desde la raíz del repositorio):

    python fuentes/generador/generar_datos.py

Produce, de forma determinista a partir de la semilla del grupo:

* fuentes/postgresql/01_esquema_operaciones.sql   DDL de la fuente relacional (5 tablas)
* fuentes/postgresql/02_datos_operaciones.sql     datos de la fuente relacional
* fuentes/mongodb/reservas.jsonl                  reservas con pasajeros (semiestructurado)
* fuentes/archivo/meteorologia.csv                reporte meteorológico diario por aeropuerto
* fuentes/kafka/eventos_historicos.jsonl          eventos operativos que el productor publica en Kafka
* fuentes/generador/resumen_generacion.json       conteos y anomalías inyectadas (para auditar la calidad)

Las anomalías se inyectan a propósito, con tasas conocidas, para que las reglas de
calidad tengan algo que corregir, rechazar o marcar, y para poder verificar que el
reporte de calidad detecta exactamente lo que se inyectó.
"""

from __future__ import annotations

import csv
import json
import random
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import modelo  # noqa: E402

BASE = Path(__file__).resolve().parents[1]
FECHA_INICIO = date(2026, 1, 1)
FECHA_FIN = date(2026, 4, 30)

SEMILLA = modelo.semilla_grupo()
rnd = random.Random(SEMILLA)
anomalias = Counter()


def sql(valor) -> str:
    if valor is None:
        return "NULL"
    if isinstance(valor, bool):
        return "TRUE" if valor else "FALSE"
    if isinstance(valor, (int, float)):
        return str(valor)
    return "'" + str(valor).replace("'", "''") + "'"


def insert_multiple(tabla: str, columnas: list[str], filas: list[tuple], lote: int = 500) -> list[str]:
    salida = []
    for i in range(0, len(filas), lote):
        valores = ",\n  ".join("(" + ", ".join(sql(v) for v in f) + ")" for f in filas[i:i + lote])
        salida.append(f"INSERT INTO operaciones.{tabla} ({', '.join(columnas)}) VALUES\n  {valores};")
    return salida


DDL = """-- Fuente relacional: sistema de operaciones de la aerolínea (OLTP)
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
"""


def main():
    # Marca de agua histórica: todos los registros históricos quedan con una fecha
    # anterior al arranque, de modo que cualquier vuelo nuevo del simulador es posterior.
    marca_historica = "2026-05-01 00:00:00"

    sentencias = [
        "-- Datos históricos de la fuente relacional. Generado; no editar a mano.",
        f"-- Semilla del grupo: {SEMILLA}",
        "SET client_encoding = 'UTF8';",
    ]
    sentencias += insert_multiple(
        "aeropuertos", ["codigo_iata", "nombre", "ciudad", "provincia", "region", "actualizado_en"],
        [(*a, marca_historica) for a in modelo.AEROPUERTOS])
    sentencias += insert_multiple(
        "rutas", ["codigo_ruta", "origen", "destino", "distancia_km", "tarifa_base_usd", "actualizado_en"],
        [(r[0], r[1], r[2], r[3], r[4], marca_historica) for r in modelo.RUTAS])
    sentencias += insert_multiple(
        "aeronaves", ["matricula", "modelo", "capacidad", "anio_fabricacion", "actualizado_en"],
        [(a[0], a[1], a[2], a[3], marca_historica) for a in modelo.AERONAVES])
    sentencias += insert_multiple(
        "tripulantes", ["id_tripulante", "nombre", "apellidos", "cargo", "licencia", "actualizado_en"],
        [(*t, marca_historica) for t in modelo.TRIPULANTES])

    filas_vuelos = []
    reservas = []
    eventos = []
    vuelos_por_dia = {}
    dia = FECHA_INICIO
    while dia <= FECHA_FIN:
        vuelos_por_dia[dia] = modelo.vuelos_del_dia(dia)
        dia += timedelta(days=1)

    ids_vuelos = []
    for dia, vuelos in vuelos_por_dia.items():
        for v in vuelos:
            ids_vuelos.append(v.id_operacion)
            codigo = v.codigo_vuelo
            estado = "CANCELADO" if v.cancelado else "OPERADO"
            pasajeros = v.pasajeros
            r = rnd.random()
            # --- anomalías de la fuente relacional ---
            if r < 0.020:
                codigo = f" {codigo.lower()} "           # formato inconsistente -> corregir
                anomalias["pg_codigo_vuelo_formato"] += 1
            elif r < 0.032:
                estado = rnd.choice(["operado", "Operado ", " OPERADO"]) if not v.cancelado else "cancelado "
                anomalias["pg_estado_formato"] += 1
            elif r < 0.040 and not v.cancelado:
                pasajeros = v.capacidad + rnd.randint(1, 12)  # supera capacidad -> rechazar
                anomalias["pg_pasajeros_sobre_capacidad"] += 1
            elif r < 0.045 and not v.cancelado:
                pasajeros = -rnd.randint(1, 30)              # negativo -> rechazar
                anomalias["pg_pasajeros_negativos"] += 1
            elif r < 0.050 and not v.cancelado:
                pasajeros = None                              # obligatorio faltante -> rechazar
                anomalias["pg_pasajeros_nulos"] += 1
            actualizado = f"{v.fecha.isoformat()} {v.hora_salida.isoformat()}"
            filas_vuelos.append((
                v.id_operacion, codigo, v.fecha.isoformat(), v.hora_salida.isoformat(),
                v.codigo_ruta, v.matricula, v.id_piloto, v.id_copiloto, pasajeros, estado, actualizado,
            ))

            # --- reservas (MongoDB) ---
            for res in modelo.reservas_del_vuelo(v):
                r2 = rnd.random()
                if r2 < 0.004:
                    res["monto_usd"] = -abs(res["monto_usd"])       # monto negativo -> rechazar
                    anomalias["mongo_monto_negativo"] += 1
                elif r2 < 0.010:
                    res["pasajeros"][0]["pasaporte"] = res["pasajeros"][0]["pasaporte"][:4]  # -> marcar
                    anomalias["mongo_pasaporte_invalido"] += 1
                elif r2 < 0.014:
                    res["canal"] = res["canal"].upper() + " "        # -> corregir
                    anomalias["mongo_canal_formato"] += 1
                reservas.append(res)

            # --- eventos (Kafka) ---
            evs = modelo.eventos_del_vuelo(v)
            if rnd.random() < 0.005:
                evs = [e for e in evs if e["tipo_evento"] not in ("despegue", "vuelo_cancelado")]  # sin cierre -> rechazar
                anomalias["kafka_vuelo_sin_evento_cierre"] += 1
            for e in evs:
                r3 = rnd.random()
                if r3 < 0.006:
                    e = dict(e, ts_evento=e["ts_evento"].replace("T", " ")[:16])  # formato alterno -> corregir
                    # día/mes/año para algunos (formato regional)
                    if rnd.random() < 0.5:
                        d, h = e["ts_evento"].split(" ")
                        y, m, dd = d.split("-")
                        e["ts_evento"] = f"{dd}/{m}/{y} {h}"
                    anomalias["kafka_ts_formato_alterno"] += 1
                eventos.append(e)
                if rnd.random() < 0.03:
                    eventos.append(dict(e))                          # entrega duplicada -> deduplicar
                    anomalias["kafka_evento_duplicado"] += 1

    # reservas duplicadas (reintento del sistema de reservas) -> deduplicar
    for res in rnd.sample(reservas, 40):
        reservas.append(json.loads(json.dumps(res)))
        anomalias["mongo_reserva_duplicada"] += 1
    # reservas huérfanas (vuelo inexistente) -> rechazar
    for i in range(25):
        res = json.loads(json.dumps(rnd.choice(reservas)))
        res["id_reserva"] = f"RES-HUERFANA-{i:03d}"
        res["id_operacion"] = f"OP-20990101-{900 + i}"
        reservas.append(res)
        anomalias["mongo_reserva_huerfana"] += 1
    # eventos de vuelos inexistentes -> rechazar
    for i in range(30):
        e = dict(rnd.choice(eventos))
        e["id_evento"] = f"EV-FANTASMA-{i:03d}"
        e["id_operacion"] = f"OP-20990101-{800 + i}"
        eventos.append(e)
        anomalias["kafka_evento_vuelo_inexistente"] += 1
    # los eventos llegan aproximadamente en orden temporal (con desorden leve)
    eventos.sort(key=lambda e: (e["hora_programada"], rnd.random()))

    # --- meteorología (archivo CSV) ---
    filas_clima = []
    dia = FECHA_INICIO
    while dia <= FECHA_FIN:
        for a in modelo.AEROPUERTOS:
            c = modelo.clima_del_dia(a[0], dia)
            condicion = c["condicion"]
            r4 = rnd.random()
            if r4 < 0.05:
                condicion = rnd.choice([condicion.upper(), condicion.lower(), f" {condicion} "])  # -> corregir
                anomalias["csv_condicion_formato"] += 1
            elif r4 < 0.06:
                anomalias["csv_registro_faltante"] += 1  # el día queda sin dato -> marcar en vuelos
                continue
            elif r4 < 0.065:
                c["precipitacion_mm"] = -round(rnd.uniform(1, 20), 1)  # -> rechazar
                anomalias["csv_precipitacion_negativa"] += 1
            filas_clima.append({
                "fecha": dia.isoformat(), "aeropuerto": a[0], "condicion": condicion,
                "precipitacion_mm": c["precipitacion_mm"], "viento_kmh": c["viento_kmh"],
                "visibilidad_km": c["visibilidad_km"],
            })
        dia += timedelta(days=1)
    duplicadas = rnd.sample(filas_clima, 8)
    filas_clima += [dict(f) for f in duplicadas]
    anomalias["csv_fila_duplicada"] += len(duplicadas)

    # --- escritura ---
    (BASE / "postgresql" / "01_esquema_operaciones.sql").write_text(DDL, encoding="utf-8")
    sentencias += insert_multiple(
        "vuelos",
        ["id_operacion", "codigo_vuelo", "fecha", "hora_salida_programada", "codigo_ruta", "matricula",
         "id_piloto", "id_copiloto", "pasajeros", "estado", "actualizado_en"],
        filas_vuelos)
    (BASE / "postgresql" / "02_datos_operaciones.sql").write_text("\n".join(sentencias) + "\n", encoding="utf-8")

    with (BASE / "mongodb" / "reservas.jsonl").open("w", encoding="utf-8") as f:
        for res in reservas:
            f.write(json.dumps(res, ensure_ascii=False) + "\n")

    with (BASE / "archivo" / "meteorologia.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas_clima[0].keys()))
        w.writeheader()
        w.writerows(filas_clima)

    with (BASE / "kafka" / "eventos_historicos.jsonl").open("w", encoding="utf-8") as f:
        for e in eventos:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    resumen = {
        "semilla": SEMILLA,
        "periodo": [FECHA_INICIO.isoformat(), FECHA_FIN.isoformat()],
        "conteos": {
            "aeropuertos": len(modelo.AEROPUERTOS),
            "rutas": len(modelo.RUTAS),
            "aeronaves": len(modelo.AERONAVES),
            "tripulantes": len(modelo.TRIPULANTES),
            "vuelos": len(filas_vuelos),
            "reservas": len(reservas),
            "pasajeros_en_reservas": sum(len(r["pasajeros"]) for r in reservas),
            "registros_meteorologicos": len(filas_clima),
            "eventos_kafka": len(eventos),
        },
        "anomalias_inyectadas": dict(sorted(anomalias.items())),
    }
    (BASE / "generador" / "resumen_generacion.json").write_text(
        json.dumps(resumen, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(resumen, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
