"""Productor de eventos en tiempo real y simulador de la operación en vivo.

Fase 1 — histórico: si el tópico está vacío, publica en Kafka los eventos
operativos históricos (fuentes/kafka/eventos_historicos.jsonl), con clave
``id_operacion`` para conservar el orden por vuelo dentro de cada partición.

Fase 2 — operación en vivo (tiempo acelerado): cada ``INTERVALO_SEGUNDOS`` toma el
siguiente vuelo programado a partir del 1 de mayo de 2026 y:

1. lo registra en PostgreSQL (operaciones.vuelos, estado PROGRAMADO) — NiFi lo
   detecta con la extracción incremental;
2. registra sus reservas en MongoDB;
3. publica en Kafka sus eventos (programado, embarque, despegue, aterrizaje o
   cancelación) a medida que "ocurren";
4. al cerrar el vuelo actualiza su estado en PostgreSQL (OPERADO/CANCELADO), lo que
   mueve su marca de agua y NiFi vuelve a extraerlo (la calidad conserva la versión
   más reciente).

Es reanudable: continúa desde el último vuelo simulado que exista en PostgreSQL.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import random
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic
from pymongo import MongoClient

sys.path.insert(0, "/proyecto/fuentes/generador")
import modelo  # noqa: E402

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "kafka:29092")
TOPICO = os.environ.get("KAFKA_TOPICO", "vuelos.eventos")
PARTICIONES = int(os.environ.get("KAFKA_PARTICIONES", "3"))
INTERVALO = float(os.environ.get("INTERVALO_SEGUNDOS", "20"))
HISTORICO = Path("/proyecto/fuentes/kafka/eventos_historicos.jsonl")
INICIO_VIVO = date(2026, 5, 1)
DIR_METEO = Path(os.environ.get("DIRECTORIO_METEOROLOGIA", "/entrada/meteorologia"))

PG = dict(host=os.environ.get("PGHOST", "postgres"), port=5432, dbname="aerolinea_oltp",
          user=os.environ.get("PG_USUARIO", "usr_simulador"), password=os.environ["PG_CLAVE"])
MONGO_URI = os.environ["MONGO_URI"]


def log(*args):
    print(datetime.now().strftime("%H:%M:%S"), *args, flush=True)


def esperar(nombre, funcion, intentos=90):
    for i in range(intentos):
        try:
            return funcion()
        except Exception as exc:  # noqa: BLE001
            if i % 10 == 0:
                log(f"esperando {nombre}: {exc}")
            time.sleep(2)
    raise RuntimeError(f"{nombre} no está disponible")


def preparar_topico():
    admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
    existentes = admin.list_topics(timeout=10).topics
    if TOPICO not in existentes:
        futuros = admin.create_topics([NewTopic(TOPICO, num_partitions=PARTICIONES, replication_factor=1,
                                                config={"retention.ms": str(7 * 24 * 3600 * 1000)})])
        for f in futuros.values():
            f.result()
        log(f"tópico {TOPICO} creado con {PARTICIONES} particiones (retención 7 días)")


def mensajes_en_topico() -> int:
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": "productor-inspeccion"})
    meta = c.list_topics(TOPICO, timeout=10).topics[TOPICO]
    total = 0
    for p in meta.partitions:
        bajo, alto = c.get_watermark_offsets(TopicPartition(TOPICO, p), timeout=10)
        total += alto - bajo
    c.close()
    return total


def productor() -> Producer:
    return Producer({
        "bootstrap.servers": BOOTSTRAP,
        "acks": "all",                 # durabilidad: confirma solo cuando el líder escribió
        "enable.idempotence": True,    # sin duplicados por reintentos del productor
        "linger.ms": 20,
        "compression.type": "lz4",
    })


def publicar_historico(p: Producer):
    total = 0
    with HISTORICO.open(encoding="utf-8") as f:
        for linea in f:
            evento = json.loads(linea)
            p.produce(TOPICO, key=evento["id_operacion"], value=linea.strip().encode("utf-8"))
            total += 1
            if total % 1000 == 0:
                p.flush()
                log(f"histórico: {total} eventos publicados")
            p.poll(0)
    p.flush()
    log(f"histórico completo: {total} eventos publicados en {TOPICO}")


def preparar_archivo_meteorologico():
    """Deja el histórico meteorológico en la carpeta que vigila NiFi (una sola vez)."""
    DIR_METEO.mkdir(parents=True, exist_ok=True)
    destino = DIR_METEO / "meteorologia_historico_2026-01_2026-04.csv"
    if not destino.exists():
        temporal = destino.with_suffix(".tmp")
        shutil.copy("/proyecto/fuentes/archivo/meteorologia.csv", temporal)
        temporal.rename(destino)  # escritura atómica: NiFi nunca ve un archivo a medias
        log(f"histórico meteorológico disponible en {destino}")


def publicar_meteorologia_del_dia(dia: date):
    """El servicio meteorológico publica un CSV por día con el reporte de cada aeropuerto."""
    destino = DIR_METEO / f"meteorologia_{dia.isoformat()}.csv"
    if destino.exists():
        return
    temporal = destino.with_suffix(".tmp")
    with temporal.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["fecha", "aeropuerto", "condicion", "precipitacion_mm", "viento_kmh", "visibilidad_km"])
        for a in modelo.AEROPUERTOS:
            c = modelo.clima_del_dia(a[0], dia)
            w.writerow([dia.isoformat(), a[0], c["condicion"], c["precipitacion_mm"], c["viento_kmh"], c["visibilidad_km"]])
    temporal.rename(destino)


def siguiente_dia(pg) -> date:
    with pg.cursor() as cur:
        cur.execute("SELECT MAX(fecha) FROM operaciones.vuelos WHERE fecha >= %s", (INICIO_VIVO,))
        ultimo = cur.fetchone()[0]
    return INICIO_VIVO if ultimo is None else ultimo + timedelta(days=1)


def registrar_vuelo(pg, v: modelo.Vuelo):
    with pg.cursor() as cur:
        cur.execute("""
            INSERT INTO operaciones.vuelos (id_operacion, codigo_vuelo, fecha, hora_salida_programada,
                codigo_ruta, matricula, id_piloto, id_copiloto, pasajeros, estado, actualizado_en)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PROGRAMADO', clock_timestamp())
            ON CONFLICT (id_operacion) DO NOTHING""",
            (v.id_operacion, v.codigo_vuelo, v.fecha, v.hora_salida, v.codigo_ruta, v.matricula,
             v.id_piloto, v.id_copiloto, v.pasajeros))
    pg.commit()


def cerrar_vuelo(pg, v: modelo.Vuelo):
    with pg.cursor() as cur:
        cur.execute("UPDATE operaciones.vuelos SET estado = %s WHERE id_operacion = %s",
                    ("CANCELADO" if v.cancelado else "OPERADO", v.id_operacion))
    pg.commit()


def registrar_reservas(coleccion, v: modelo.Vuelo):
    reservas = modelo.reservas_del_vuelo(v)
    ahora = datetime.utcnow()
    for r in reservas:
        r["fecha_reserva"] = datetime.fromisoformat(r["fecha_reserva"])
        r["actualizado_en"] = ahora
    if reservas and not coleccion.find_one({"id_operacion": v.id_operacion}, {"_id": 1}):
        coleccion.insert_many(reservas)
    return len(reservas)


def main():
    log(f"semilla del grupo: {modelo.semilla_grupo()}")
    preparar_archivo_meteorologico()
    esperar("Kafka", preparar_topico)
    p = productor()
    existentes = mensajes_en_topico()
    if existentes == 0:
        publicar_historico(p)
    else:
        log(f"el tópico ya contiene {existentes} mensajes: no se republica el histórico")

    pg = esperar("PostgreSQL", lambda: psycopg.connect(**PG))
    mongo = esperar("MongoDB", lambda: MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000))
    reservas = mongo["aerolinea"]["reservas"]
    rnd = random.Random(modelo.semilla_grupo())

    dia = siguiente_dia(pg)
    log(f"operación en vivo desde {dia} (un vuelo cada {INTERVALO:.0f} s)")
    while True:
        publicar_meteorologia_del_dia(dia)
        for v in modelo.vuelos_del_dia(dia):
            registrar_vuelo(pg, v)
            n_reservas = registrar_reservas(reservas, v)
            eventos = modelo.eventos_del_vuelo(v)
            pausa = INTERVALO / (len(eventos) + 1)
            for e in eventos:
                time.sleep(pausa)
                p.produce(TOPICO, key=v.id_operacion, value=json.dumps(e, ensure_ascii=False).encode("utf-8"))
                if rnd.random() < 0.03:  # entrega duplicada (semántica al-menos-una-vez del emisor)
                    p.produce(TOPICO, key=v.id_operacion, value=json.dumps(e, ensure_ascii=False).encode("utf-8"))
                p.poll(0)
            p.flush()
            cerrar_vuelo(pg, v)
            estado = "CANCELADO" if v.cancelado else f"retraso {max(0, v.retraso_minutos)} min"
            log(f"{v.id_operacion} {v.codigo_vuelo} {modelo.RUTA[v.codigo_ruta][1]}->{modelo.RUTA[v.codigo_ruta][2]} "
                f"pax={v.pasajeros} reservas={n_reservas} eventos={len(eventos)} {estado}")
            time.sleep(pausa)
        dia += timedelta(days=1)


if __name__ == "__main__":
    main()
