"""Construye (por API) el flujo de ingesta de NiFi y lo exporta como definición versionada.

Herramienta de desarrollo: el resultado se guarda en ``nifi/flujo_aerolinea.json`` y ese
archivo exportado es el que ``init/nifi/configurar_nifi.py`` importa al levantar el entorno.
Así la definición versionada en Git es exactamente la que se ejecuta.

    docker compose run --rm nifi-init python init/../nifi/construir_flujo.py   # (ver README)

Flujo: grupo "Aerolinea Regional - Ingesta a raw" con un subgrupo por fuente.
Todas las fuentes terminan en el bucket ``raw`` de MinIO con la convención

    raw/<fuente>/<entidad>/fecha_ingesta=AAAA-MM-DD/<archivo>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "init" / "nifi"))
from nifi_api import NiFi  # noqa: E402

NOMBRE_GRUPO = "Aerolinea Regional - Ingesta a raw"
SALIDA = Path(__file__).resolve().parent / "flujo_aerolinea.json"
FECHA = "${now():format('yyyy-MM-dd')}"
MARCA = "${now():format('yyyyMMdd_HHmmss')}"

nifi = NiFi()
tipos_proc = {t["type"].split(".")[-1]: t for t in nifi.get("/flow/processor-types")["processorTypes"]}
tipos_serv = {t["type"].split(".")[-1]: t for t in nifi.get("/flow/controller-service-types")["controllerServiceTypes"]}


CONTEXTO = {}


def grupo(padre, nombre, x, y, comentario=""):
    return nifi.post(f"/process-groups/{padre}/process-groups", {
        "revision": nifi.rev(), "component": {"name": nombre, "position": {"x": x, "y": y}, "comments": comentario,
                                              "parameterContext": {"id": CONTEXTO["id"]}}})["id"]


def servicio(pg, tipo, nombre, props):
    t = tipos_serv[tipo]
    return nifi.post(f"/process-groups/{pg}/controller-services", {
        "revision": nifi.rev(), "component": {"type": t["type"], "bundle": t["bundle"], "name": nombre, "properties": props}})["id"]


def procesador(pg, tipo, nombre, x, y, props, periodo="0 sec", auto=(), comentario="", cron=False):
    t = tipos_proc[tipo]
    config = {"properties": props, "schedulingPeriod": periodo, "autoTerminatedRelationships": list(auto),
              "comments": comentario}
    if cron:
        config["schedulingStrategy"] = "CRON_DRIVEN"
    return nifi.post(f"/process-groups/{pg}/processors", {
        "revision": nifi.rev(), "component": {"type": t["type"], "bundle": t["bundle"], "name": nombre,
                                              "position": {"x": x, "y": y}, "config": config}})["id"]


def conectar(pg, origen, destino, relaciones, umbral=10000):
    nifi.post(f"/process-groups/{pg}/connections", {
        "revision": nifi.rev(), "component": {
            "source": {"id": origen, "groupId": pg, "type": "PROCESSOR"},
            "destination": {"id": destino, "groupId": pg, "type": "PROCESSOR"},
            "selectedRelationships": relaciones,
            "backPressureObjectThreshold": umbral, "backPressureDataSizeThreshold": "1 GB"}})


def put_s3(pg, credenciales, x, y, clave, tipo_contenido):
    pid = procesador(pg, "PutS3Object", "PutS3Object - zona raw", x, y, {
        "Bucket": "raw",
        "Object Key": clave,
        "Region": "us-east-1",
        "AWS Credentials Provider service": credenciales,
        "Endpoint Override URL": "http://minio:9000",
        "use-path-style-access": "true",
        "Content Type": tipo_contenido,
    }, auto=["success"], comentario="Escribe en raw de MinIO. Ante falla reintenta (bucle de failure).")
    conectar(pg, pid, pid, ["failure"])
    return pid


def atributos(pg, nombre, x, y, attrs):
    return procesador(pg, "UpdateAttribute", nombre, x, y, attrs,
                      comentario="Define fuente/entidad/fecha de ingesta para la ruta en raw.")


def main():
    raiz = nifi.raiz()
    existente = nifi.buscar_grupo(raiz, NOMBRE_GRUPO)
    if existente:
        raise SystemExit(f"Ya existe el grupo '{NOMBRE_GRUPO}'. Elimínelo antes de reconstruir.")
    # Contexto de parámetros para los secretos (sus valores no se exportan)
    CONTEXTO.update(nifi.post("/parameter-contexts", {"revision": nifi.rev(), "component": {
        "name": "Aerolinea - secretos",
        "description": "Credenciales de servicio. Valores inyectados por init/nifi/configurar_nifi.py",
        "parameters": [{"parameter": {"name": n, "sensitive": True, "value": "pendiente"}}
                       for n in ("PG_PW_NIFI", "MONGO_PW_NIFI", "MINIO_USUARIO_NIFI", "MINIO_CLAVE_NIFI")]}}))
    principal = grupo(raiz, NOMBRE_GRUPO, 0, 0,
                      "Ingesta de las 4 fuentes a la zona raw de MinIO. Construido por nifi/construir_flujo.py")

    # Servicios compartidos (los secretos NO se exportan: los inyecta configurar_nifi.py)
    cred = servicio(principal, "AWSCredentialsProviderControllerService", "MinIO - credenciales nifi-ingesta",
                    {"Access Key": "#{MINIO_USUARIO_NIFI}", "Secret Key": "#{MINIO_CLAVE_NIFI}"})
    json_w = servicio(principal, "JsonRecordSetWriter", "JSON writer (fechas ISO)", {
        "Date Format": "yyyy-MM-dd", "Time Format": "HH:mm:ss",
        "Timestamp Format": "yyyy-MM-dd'T'HH:mm:ss.SSS", "output-grouping": "output-array"})

    # ---------------- 1. PostgreSQL: extracción incremental ----------------
    g1 = grupo(principal, "01 PostgreSQL - extraccion incremental", 0, 0,
               "QueryDatabaseTableRecord guarda en su estado el máximo de actualizado_en de cada tabla; "
               "en cada ejecución solo trae las filas nuevas o modificadas.")
    dbcp = servicio(g1, "DBCPConnectionPool", "PostgreSQL aerolinea_oltp (usr_nifi)", {
        "Database Connection URL": "jdbc:postgresql://postgres:5432/aerolinea_oltp",
        "Database Driver Class Name": "org.postgresql.Driver",
        "database-driver-locations": "/opt/nifi/drivers/postgresql-42.7.8.jar",
        "Database User": "usr_nifi", "Password": "#{PG_PW_NIFI}",
        "Validation-query": "SELECT 1"})
    s3_pg = put_s3(g1, cred, 900, 300, "postgresql/${entidad}/fecha_ingesta=" + FECHA + "/${entidad}_" + MARCA + "_${uuid}.json",
                   "application/json")
    for i, tabla in enumerate(["aeropuertos", "rutas", "aeronaves", "vuelos"]):
        q = procesador(g1, "QueryDatabaseTableRecord", f"Incremental operaciones.{tabla}", 0, i * 160, {
            "Database Connection Pooling Service": dbcp,
            "db-fetch-db-type": "PostgreSQL",
            "Table Name": f"operaciones.{tabla}",
            "Maximum-value Columns": "actualizado_en",
            "qdbtr-record-writer": json_w,
            "qdbt-max-rows": "2000",
            "dbf-user-logical-types": "true",
        }, periodo="30 sec" if tabla == "vuelos" else "5 min",
            comentario="Marca de agua: actualizado_en (un trigger la actualiza en cada UPDATE).")
        u = atributos(g1, f"Atributos {tabla}", 450, i * 160, {"fuente": "postgresql", "entidad": tabla})
        conectar(g1, q, u, ["success"])
        conectar(g1, u, s3_pg, ["success"])

    # ---------------- 2. MongoDB: instantánea de reservas ----------------
    g2 = grupo(principal, "02 MongoDB - reservas", 600, 0,
               "Instantánea completa de la colección reservas cada 30 min (fuente semiestructurada). "
               "La zona curated se queda con la instantánea más reciente.")
    mongo = servicio(g2, "MongoDBControllerService", "MongoDB aerolinea (usr_nifi)", {
        "mongo-uri": "mongodb://mongo:27017/aerolinea?authSource=aerolinea",
        "Database User": "usr_nifi", "Password": "#{MONGO_PW_NIFI}"})
    gm = procesador(g2, "GetMongo", "GetMongo reservas", 0, 0, {
        "mongo-client-service": mongo,
        "Mongo Database Name": "aerolinea",
        "Mongo Collection Name": "reservas",
        "json-type": "Standard",
        "use-pretty-printing": "false",
        "Projection": '{"_id": 0}',
        "Batch Size": "5000",
        "results-per-flowfile": "2000000",
        "mongo-date-format": "yyyy-MM-dd'T'HH:mm:ss",
    }, periodo="30 min", auto=["original", "failure"])
    u2 = atributos(g2, "Atributos reservas", 450, 0, {"fuente": "mongodb", "entidad": "reservas"})
    s3_m = put_s3(g2, cred, 900, 0, "mongodb/${entidad}/fecha_ingesta=" + FECHA + "/reservas_snapshot_" + MARCA + ".json",
                  "application/json")
    conectar(g2, gm, u2, ["success"])
    conectar(g2, u2, s3_m, ["success"])

    # ---------------- 3. Archivo: meteorología ----------------
    g3 = grupo(principal, "03 Archivo - meteorologia", 0, 400,
               "ListFile mantiene estado de los archivos ya listados: cada CSV diario se ingesta una sola vez.")
    lf = procesador(g3, "ListFile", "ListFile meteorologia", 0, 0, {
        "Input Directory": "/opt/nifi/entrada",
        "File Filter": r"meteorologia.*\.csv",
        "Recurse Subdirectories": "true",
        "Minimum File Age": "5 sec",
    }, periodo="30 sec")
    ff = procesador(g3, "FetchFile", "FetchFile meteorologia", 450, 0, {"Completion Strategy": "None"},
                    auto=["failure", "not.found", "permission.denied"])
    u3 = atributos(g3, "Atributos meteorologia", 900, 0, {"fuente": "meteorologia", "entidad": "reporte_diario"})
    s3_a = put_s3(g3, cred, 1350, 0, "meteorologia/${entidad}/fecha_ingesta=" + FECHA + "/${filename}", "text/csv")
    conectar(g3, lf, ff, ["success"])
    conectar(g3, ff, u3, ["success"])
    conectar(g3, u3, s3_a, ["success"])

    # ---------------- 4. Kafka: streaming en micro-lotes ----------------
    g4 = grupo(principal, "04 Kafka - eventos de vuelo (micro-lotes)", 600, 400,
               "Consume el tópico vuelos.eventos y agrupa los mensajes en micro-lotes JSONL "
               "(hasta 5000 eventos o 60 s, lo que ocurra primero) antes de escribir en raw.")
    kafka = servicio(g4, "Kafka3ConnectionService", "Kafka (kafka:29092)", {"bootstrap.servers": "kafka:29092"})
    ck = procesador(g4, "ConsumeKafka", "ConsumeKafka vuelos.eventos", 0, 0, {
        "Kafka Connection Service": kafka,
        "Group ID": "nifi-lago-raw",
        "Topics": "vuelos.eventos",
        "auto.offset.reset": "earliest",
        "Processing Strategy": "DEMARCATOR",
        "Message Demarcator": "\n",
    }, periodo="1 sec")
    mc = procesador(g4, "MergeContent", "MergeContent micro-lote", 450, 0, {
        "Merge Strategy": "Bin-Packing Algorithm",
        "Merge Format": "Binary Concatenation",
        "Delimiter Strategy": "Text",
        "Demarcator File": "\n",
        "Minimum Number of Entries": "100000",
        "Maximum Number of Entries": "100000",
        "Minimum Group Size": "4 MB",
        "Maximum Group Size": "8 MB",
        "Max Bin Age": "60 sec",
        "Maximum number of Bins": "1",
    }, auto=["original", "failure"],
        comentario="Micro-lote: se cierra al llegar a 4 MB o a los 60 segundos.")
    u4 = atributos(g4, "Atributos eventos", 900, 0, {"fuente": "kafka", "entidad": "vuelos.eventos"})
    s3_k = put_s3(g4, cred, 1350, 0, "kafka/${entidad}/fecha_ingesta=" + FECHA + "/lote_" + MARCA + "_${uuid}.jsonl",
                  "application/x-ndjson")
    conectar(g4, ck, mc, ["success"])
    conectar(g4, mc, u4, ["merged"])
    conectar(g4, u4, s3_k, ["success"])

    definicion = nifi.get(f"/process-groups/{principal}/download", params={"includeReferencedServices": "true"})
    SALIDA.write_text(json.dumps(definicion, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Flujo creado y exportado en {SALIDA}")


if __name__ == "__main__":
    main()
