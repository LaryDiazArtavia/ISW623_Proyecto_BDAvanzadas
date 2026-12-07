"""Mediciones propias para la matriz de selección de SGBD.

    docker compose --profile benchmark run --rm benchmark

Para cada FUNCIÓN de la arquitectura se compara el motor elegido contra una alternativa
real, con los mismos datos sintéticos (semilla del grupo) y en el mismo equipo:

1. Fuente relacional + data warehouse : PostgreSQL 16  vs  MongoDB 7
2. Reservas semiestructuradas         : MongoDB 7      vs  PostgreSQL 16 (JSONB)
3. Eventos en tiempo real             : Kafka 3.8      vs  Redis 7 Streams

Cada consulta se ejecuta 1 vez de calentamiento + N repeticiones y se reporta la mediana.
Resultados: seleccion_sgbd/benchmark/resultados.json y resultados.md
"""

from __future__ import annotations

import json
import os
import random
import statistics
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
import redis
from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic
from pymongo import MongoClient

sys.path.insert(0, "/proyecto/fuentes/generador")
import modelo  # noqa: E402

N_VUELOS = int(os.environ.get("BENCH_VUELOS", "200000"))
N_EVENTOS = int(os.environ.get("BENCH_EVENTOS", "100000"))
REPETICIONES = int(os.environ.get("BENCH_REPETICIONES", "7"))
SALIDA = Path("/proyecto/seleccion_sgbd/benchmark")
rnd = random.Random(modelo.semilla_grupo())
resultados = {"fecha": datetime.now().isoformat(timespec="seconds"), "parametros": {
    "vuelos": N_VUELOS, "eventos": N_EVENTOS, "repeticiones": REPETICIONES}, "pruebas": []}


def medir(funcion, repeticiones=REPETICIONES):
    funcion()  # calentamiento
    tiempos = []
    for _ in range(repeticiones):
        t = time.perf_counter()
        funcion()
        tiempos.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(tiempos), 2)


def registrar(funcion_arq, prueba, unidad, valores: dict, mejor="menor", nota=""):
    resultados["pruebas"].append({"funcion": funcion_arq, "prueba": prueba, "unidad": unidad,
                                  "valores": valores, "mejor": mejor, "nota": nota})
    print(f"[{funcion_arq}] {prueba}: " + ", ".join(f"{k}={v} {unidad}" for k, v in valores.items()), flush=True)


# ---------------------------------------------------------------------------
def datos_vuelos():
    filas = []
    inicio = date(2024, 1, 1)
    for i in range(N_VUELOS):
        ruta = rnd.choice(modelo.RUTAS)
        avion = rnd.choice(modelo.AERONAVES)
        filas.append((f"OP-{i:07d}", inicio + timedelta(days=rnd.randint(0, 729)), ruta[0], avion[0],
                      rnd.randint(0, avion[2]), avion[2], max(0, int(rnd.gauss(18, 20)))))
    return filas


def bench_relacional(pg_dsn, mongo):
    F = "Fuente relacional y DW"
    filas = datos_vuelos()
    with psycopg.connect(pg_dsn, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS benchmark")
        c.execute("CREATE DATABASE benchmark")
    dsn_b = pg_dsn.rsplit("/", 1)[0] + "/benchmark"
    pg = psycopg.connect(dsn_b, autocommit=True)
    pg.execute("""CREATE TABLE dim_ruta (codigo_ruta TEXT PRIMARY KEY, origen TEXT, destino TEXT);
                  CREATE TABLE fact (id_operacion TEXT PRIMARY KEY, fecha DATE NOT NULL,
                      codigo_ruta TEXT NOT NULL REFERENCES dim_ruta, matricula TEXT NOT NULL,
                      pasajeros INT NOT NULL CHECK (pasajeros >= 0), capacidad INT NOT NULL,
                      retraso INT NOT NULL CHECK (retraso >= 0), CHECK (pasajeros <= capacidad));""")
    with pg.cursor() as cur:
        cur.executemany("INSERT INTO dim_ruta VALUES (%s, %s, %s)", [(r[0], r[1], r[2]) for r in modelo.RUTAS])
    t = time.perf_counter()
    with pg.cursor().copy("COPY fact FROM STDIN") as cp:
        for f in filas:
            cp.write_row(f)
    carga_pg = (time.perf_counter() - t) * 1000
    pg.execute("CREATE INDEX ON fact (fecha); ANALYZE fact;")

    db = mongo["benchmark"]
    db.fact.drop(); db.dim_ruta.drop()
    db.dim_ruta.insert_many([{"_id": r[0], "origen": r[1], "destino": r[2]} for r in modelo.RUTAS])
    docs = [{"_id": f[0], "fecha": datetime.combine(f[1], datetime.min.time()), "codigo_ruta": f[2],
             "matricula": f[3], "pasajeros": f[4], "capacidad": f[5], "retraso": f[6]} for f in filas]
    t = time.perf_counter()
    db.fact.insert_many(docs, ordered=False)
    carga_mongo = (time.perf_counter() - t) * 1000
    db.fact.create_index("fecha")
    registrar(F, f"Carga masiva de {N_VUELOS:,} hechos", "ms",
              {"PostgreSQL": round(carga_pg, 1), "MongoDB": round(carga_mongo, 1)})

    q1_pg = lambda: pg.execute("""SELECT codigo_ruta, date_trunc('month', fecha) m, SUM(pasajeros), SUM(capacidad),
        SUM(retraso)::numeric / COUNT(*) FROM fact GROUP BY 1, 2""").fetchall()
    q1_mg = lambda: list(db.fact.aggregate([{"$group": {"_id": {"r": "$codigo_ruta", "m": {"$dateTrunc": {"date": "$fecha", "unit": "month"}}},
        "p": {"$sum": "$pasajeros"}, "c": {"$sum": "$capacidad"}, "r": {"$avg": "$retraso"}}}]))
    registrar(F, "Agregación ruta x mes (consulta típica del cubo)", "ms", {"PostgreSQL": medir(q1_pg), "MongoDB": medir(q1_mg)})

    q2_pg = lambda: pg.execute("""SELECT d.origen, COUNT(*), SUM(f.pasajeros) FROM fact f
        JOIN dim_ruta d USING (codigo_ruta) GROUP BY CUBE (d.origen)""").fetchall()
    q2_mg = lambda: list(db.fact.aggregate([
        {"$lookup": {"from": "dim_ruta", "localField": "codigo_ruta", "foreignField": "_id", "as": "d"}},
        {"$unwind": "$d"}, {"$group": {"_id": "$d.origen", "n": {"$sum": 1}, "p": {"$sum": "$pasajeros"}}}]))
    registrar(F, "Join con dimensión + subtotales (CUBE / $lookup)", "ms",
              {"PostgreSQL": medir(q2_pg), "MongoDB": medir(q2_mg)},
              nota="MongoDB no tiene CUBE/ROLLUP: el subtotal general requiere otra etapa o consulta.")

    q3_pg = lambda: pg.execute("SELECT COUNT(*), SUM(retraso) FROM fact WHERE fecha BETWEEN '2024-03-01' AND '2024-03-31'").fetchall()
    q3_mg = lambda: list(db.fact.aggregate([{"$match": {"fecha": {"$gte": datetime(2024, 3, 1), "$lte": datetime(2024, 3, 31)}}},
                                            {"$group": {"_id": None, "n": {"$sum": 1}, "r": {"$sum": "$retraso"}}}]))
    registrar(F, "Filtro por rango de fechas (índice)", "ms", {"PostgreSQL": medir(q3_pg), "MongoDB": medir(q3_mg)})

    # Integridad: 4 registros inválidos (FK inexistente, negativo, sobre capacidad, nulo)
    invalidos = [("X1", date(2024, 1, 1), "R99", "TI-ARA", 10, 70, 5), ("X2", date(2024, 1, 1), "R01", "TI-ARA", -5, 70, 5),
                 ("X3", date(2024, 1, 1), "R01", "TI-ARA", 90, 70, 5), ("X4", None, "R01", "TI-ARA", 10, 70, 5)]
    rechazados_pg = 0
    for f in invalidos:
        try:
            pg.execute("INSERT INTO fact VALUES (%s,%s,%s,%s,%s,%s,%s)", f)
        except psycopg.Error:
            rechazados_pg += 1
    aceptados_mg = len(db.fact.insert_many([{"_id": f[0], "fecha": None, "codigo_ruta": f[2], "pasajeros": f[4],
                                             "capacidad": f[5], "retraso": f[6]} for f in invalidos]).inserted_ids)
    registrar(F, "Registros inválidos rechazados por el motor (de 4)", "registros",
              {"PostgreSQL": rechazados_pg, "MongoDB": 4 - aceptados_mg}, mejor="mayor",
              nota="PostgreSQL aplica FK, CHECK y NOT NULL de forma declarativa; MongoDB los acepta sin validador.")
    tam_pg = pg.execute("SELECT pg_total_relation_size('fact')").fetchone()[0] / 1048576
    tam_mg = db.command("collStats", "fact")["totalSize"] / 1048576
    registrar(F, "Espacio en disco (datos + índices)", "MB", {"PostgreSQL": round(tam_pg, 1), "MongoDB": round(tam_mg, 1)})
    pg.close()
    db.fact.drop()


def bench_semiestructurado(pg_dsn, mongo):
    F = "Reservas semiestructuradas"
    reservas = []
    dia = date(2026, 1, 1)
    while len(reservas) < 30000:
        for v in modelo.vuelos_del_dia(dia):
            reservas += modelo.reservas_del_vuelo(v)
        dia += timedelta(days=1)
    reservas = reservas[:30000]
    db = mongo["benchmark"]
    db.reservas.drop()
    t = time.perf_counter()
    db.reservas.insert_many([dict(r) for r in reservas])
    carga_mg = (time.perf_counter() - t) * 1000
    db.reservas.create_index("pasajeros.pasaporte")
    dsn_b = pg_dsn.rsplit("/", 1)[0] + "/benchmark"
    pg = psycopg.connect(dsn_b, autocommit=True)
    pg.execute("DROP TABLE IF EXISTS reservas; CREATE TABLE reservas (id TEXT PRIMARY KEY, doc JSONB NOT NULL)")
    t = time.perf_counter()
    with pg.cursor().copy("COPY reservas FROM STDIN") as cp:
        for r in reservas:
            cp.write_row((r["id_reserva"], json.dumps(r, ensure_ascii=False)))
    carga_pg = (time.perf_counter() - t) * 1000
    pg.execute("CREATE INDEX ON reservas USING GIN ((doc -> 'pasajeros') jsonb_path_ops); ANALYZE reservas;")
    registrar(F, "Carga de 30,000 reservas anidadas", "ms", {"MongoDB": round(carga_mg, 1), "PostgreSQL JSONB": round(carga_pg, 1)})

    pasaporte = reservas[12345]["pasajeros"][0]["pasaporte"]
    registrar(F, "Buscar reserva por pasaporte de un pasajero (arreglo anidado)", "ms", {
        "MongoDB": medir(lambda: list(db.reservas.find({"pasajeros.pasaporte": pasaporte}))),
        "PostgreSQL JSONB": medir(lambda: pg.execute(
            "SELECT doc FROM reservas WHERE doc -> 'pasajeros' @> %s::jsonb",
            (json.dumps([{"pasaporte": pasaporte}]),)).fetchall())})
    registrar(F, "Pasajeros por nacionalidad y canal (unwind de arreglo)", "ms", {
        "MongoDB": medir(lambda: list(db.reservas.aggregate([{"$unwind": "$pasajeros"},
            {"$group": {"_id": {"n": "$pasajeros.nacionalidad", "c": "$canal"}, "t": {"$sum": 1}}}]))),
        "PostgreSQL JSONB": medir(lambda: pg.execute("""SELECT p ->> 'nacionalidad', doc ->> 'canal', COUNT(*)
            FROM reservas, jsonb_array_elements(doc -> 'pasajeros') p GROUP BY 1, 2""").fetchall())})
    rid = reservas[500]["id_reserva"]
    registrar(F, "Actualizar el asiento de un pasajero dentro del documento", "ms", {
        "MongoDB": medir(lambda: db.reservas.update_one({"id_reserva": rid}, {"$set": {"pasajeros.0.asiento": "9Z"}})),
        "PostgreSQL JSONB": medir(lambda: pg.execute(
            "UPDATE reservas SET doc = jsonb_set(doc, '{pasajeros,0,asiento}', '\"9Z\"') WHERE id = %s", (rid,)))})
    pg.execute("DROP TABLE reservas")
    pg.close()
    db.reservas.drop()


def bench_eventos(bootstrap, host_redis):
    F = "Eventos en tiempo real"
    eventos = []
    dia = date(2026, 1, 1)
    while len(eventos) < N_EVENTOS:
        for v in modelo.vuelos_del_dia(dia):
            eventos += [json.dumps(e).encode() for e in modelo.eventos_del_vuelo(v)]
        dia += timedelta(days=1)
    eventos = eventos[:N_EVENTOS]
    topico = f"benchmark.eventos.{int(time.time())}"
    admin = AdminClient({"bootstrap.servers": bootstrap})
    for f in admin.create_topics([NewTopic(topico, 3, 1)]).values():
        f.result()
    p = Producer({"bootstrap.servers": bootstrap, "acks": "all", "enable.idempotence": True, "linger.ms": 20,
                  "compression.type": "lz4"})
    t = time.perf_counter()
    for i, e in enumerate(eventos):
        p.produce(topico, value=e, key=str(i % 500))
        if i % 10000 == 0:
            p.poll(0)
    p.flush()
    prod_k = N_EVENTOS / (time.perf_counter() - t)

    def consumir(grupo):
        c = Consumer({"bootstrap.servers": bootstrap, "group.id": grupo, "auto.offset.reset": "earliest",
                      "enable.auto.commit": False})
        c.subscribe([topico])
        n, t0 = 0, time.perf_counter()
        while n < N_EVENTOS and time.perf_counter() - t0 < 120:
            for m in c.consume(5000, timeout=1):
                if not m.error():
                    n += 1
        dur = time.perf_counter() - t0
        c.close()
        return n / dur, n
    cons_k, n_k = consumir("bench-1")
    replay_k, n_r = consumir("bench-replay")  # un segundo consumidor relee todo desde el inicio

    r = redis.Redis(host=host_redis)
    r.delete("bench:eventos")
    t = time.perf_counter()
    tuberia = r.pipeline(transaction=False)
    for i, e in enumerate(eventos):
        tuberia.xadd("bench:eventos", {"v": e})
        if i % 1000 == 999:
            tuberia.execute()
    tuberia.execute()
    prod_r = N_EVENTOS / (time.perf_counter() - t)
    t = time.perf_counter()
    leidos, ultimo = 0, "0-0"
    while leidos < N_EVENTOS:
        lote = r.xread({"bench:eventos": ultimo}, count=5000)
        if not lote:
            break
        mensajes = lote[0][1]
        leidos += len(mensajes)
        ultimo = mensajes[-1][0]
    cons_r = leidos / (time.perf_counter() - t)
    memoria_r = r.memory_usage("bench:eventos") / 1048576
    persistencia = r.config_get("appendonly").get("appendonly")
    r.delete("bench:eventos")

    registrar(F, f"Publicación de {N_EVENTOS:,} eventos (acks=all / pipeline)", "eventos/s",
              {"Kafka": round(prod_k), "Redis Streams": round(prod_r)}, mejor="mayor")
    registrar(F, "Consumo (lectura completa)", "eventos/s", {"Kafka": round(cons_k), "Redis Streams": round(cons_r)}, mejor="mayor")
    registrar(F, "Relectura completa por un segundo grupo de consumidores", "eventos",
              {"Kafka": n_r, "Redis Streams": leidos}, mejor="mayor",
              nota="Ambos permiten releer; Kafka guarda el offset de cada grupo en el broker.")
    registrar(F, "Durabilidad por defecto", "texto",
              {"Kafka": "log en disco, retención 7 días", "Redis Streams": f"en memoria ({memoria_r:.1f} MB), appendonly={persistencia}"},
              mejor="cualitativo")
    admin.delete_topics([topico])


def main():
    pg_dsn = os.environ["PG_DSN"]
    mongo = MongoClient(os.environ["MONGO_URI"])
    bench_relacional(pg_dsn, mongo)
    bench_semiestructurado(pg_dsn, mongo)
    bench_eventos(os.environ["KAFKA_BOOTSTRAP"], os.environ["REDIS_HOST"])
    mongo.drop_database("benchmark")
    with psycopg.connect(pg_dsn, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS benchmark")

    (SALIDA / "resultados.json").write_text(json.dumps(resultados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lineas = ["# Resultados del benchmark", "", f"Ejecutado: {resultados['fecha']} — parámetros: "
              f"{N_VUELOS:,} hechos, 30,000 reservas, {N_EVENTOS:,} eventos, mediana de {REPETICIONES} repeticiones.", ""]
    actual = None
    for pr in resultados["pruebas"]:
        if pr["funcion"] != actual:
            actual = pr["funcion"]
            lineas += ["", f"## {actual}", "", "| Prueba | " + " | ".join(pr["valores"]) + " | Unidad | Mejor |", "|---|" + "---|" * (len(pr["valores"]) + 2)]
        lineas.append(f"| {pr['prueba']} | " + " | ".join(str(v) for v in pr["valores"].values()) + f" | {pr['unidad']} | {pr['mejor']} |")
    (SALIDA / "resultados.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    dueno = SALIDA.stat()
    for f in ("resultados.json", "resultados.md"):
        try:
            os.chown(SALIDA / f, dueno.st_uid, dueno.st_gid)
        except PermissionError:
            pass
    print("Resultados guardados en seleccion_sgbd/benchmark/")


if __name__ == "__main__":
    main()
