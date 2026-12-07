"""Batería de pruebas de seguridad (mínimo privilegio, enmascarado y protección de datos).

    docker compose --profile pruebas run --rm pruebas-seguridad

Cada prueba indica qué se espera (PERMITIDO / DENEGADO / condición) y el resultado real.
Genera ``seguridad/resultados_pruebas_seguridad.md`` como evidencia.
"""

from __future__ import annotations

import io
import os
import re
from datetime import datetime
from pathlib import Path

import boto3
import psycopg
import pyarrow.parquet as pq
from botocore.exceptions import ClientError
from pymongo import MongoClient
from pymongo.errors import OperationFailure

CLAVES_PG = {
    "usr_nifi": os.environ.get("PG_PW_NIFI", "NifiLectura2026"),
    "usr_airflow": os.environ.get("PG_PW_AIRFLOW", "AirflowEtl2026"),
    "usr_metabase": os.environ.get("PG_PW_METABASE", "MetabaseBi2026"),
    "usr_analista": os.environ.get("PG_PW_ANALISTA", "Analista2026"),
}
CLAVES_MONGO = {
    "usr_nifi": os.environ.get("MONGO_PW_NIFI", "NifiMongo2026"),
    "usr_analista": os.environ.get("MONGO_PW_ANALISTA", "AnalistaMongo2026"),
    "usr_simulador": os.environ.get("MONGO_PW_SIMULADOR", "SimuladorMongo2026"),
}
CLAVES_MINIO = {
    "nifi-ingesta": os.environ.get("MINIO_CLAVE_NIFI", "NifiIngesta2026"),
    "etl-airflow": os.environ.get("MINIO_CLAVE_ETL", "AirflowLake2026"),
    "analista-lago": os.environ.get("MINIO_CLAVE_ANALISTA", "AnalistaLake2026"),
}
PII = {"nombre", "apellidos", "pasaporte", "correo", "telefono", "fecha_nacimiento", "licencia"}
resultados = []


def prueba(area, descripcion, esperado, funcion):
    try:
        detalle = funcion()
        obtenido = "PERMITIDO"
    except (psycopg.errors.InsufficientPrivilege, psycopg.OperationalError, OperationFailure, ClientError) as exc:
        obtenido, detalle = "DENEGADO", str(exc).strip().splitlines()[0][:110]
    except AssertionError as exc:
        obtenido, detalle = "FALLA", str(exc)
    ok = obtenido == esperado
    resultados.append((area, descripcion, esperado, obtenido, "✅" if ok else "❌", detalle or ""))
    print(f"{'OK ' if ok else 'ERR'} [{area}] {descripcion}: esperado={esperado} obtenido={obtenido}", flush=True)


def pg(usuario, base, sql, rollback=True):
    def f():
        with psycopg.connect(host="postgres", dbname=base, user=usuario, password=CLAVES_PG[usuario],
                             connect_timeout=5) as c:
            cur = c.execute(sql)
            fila = cur.fetchone() if cur.description else None
            if rollback:
                c.rollback()
            return str(fila)[:110] if fila else ""
    return f


def mongo(usuario):
    return MongoClient(f"mongodb://{usuario}:{CLAVES_MONGO[usuario]}@mongo:27017/aerolinea?authSource=aerolinea",
                       serverSelectionTimeoutMS=5000)["aerolinea"]


def s3(usuario):
    return boto3.client("s3", endpoint_url="http://minio:9000", aws_access_key_id=usuario,
                        aws_secret_access_key=CLAVES_MINIO[usuario], region_name="us-east-1")


def primer_objeto(bucket, prefijo):
    cliente = s3("etl-airflow")
    return cliente.list_objects_v2(Bucket=bucket, Prefix=prefijo, MaxKeys=1)["Contents"][0]["Key"]


def main():
    # ---------------- PostgreSQL ----------------
    A = "PostgreSQL"
    prueba(A, "usr_metabase lee la capa semántica bi.vuelos", "PERMITIDO",
           pg("usr_metabase", "aerolinea_dw", "SELECT COUNT(*) FROM bi.vuelos"))
    prueba(A, "usr_metabase lee tablas internas dw.fact_vuelos", "DENEGADO",
           pg("usr_metabase", "aerolinea_dw", "SELECT COUNT(*) FROM dw.fact_vuelos"))
    prueba(A, "usr_metabase modifica datos (UPDATE dw.dim_ruta)", "DENEGADO",
           pg("usr_metabase", "aerolinea_dw", "UPDATE dw.dim_ruta SET distancia_km = 0"))
    prueba(A, "usr_metabase se conecta a la fuente aerolinea_oltp", "DENEGADO",
           pg("usr_metabase", "aerolinea_oltp", "SELECT 1"))
    prueba(A, "usr_analista consulta el modelo dimensional (dw.fact_vuelos)", "PERMITIDO",
           pg("usr_analista", "aerolinea_dw", "SELECT COUNT(*) FROM dw.fact_vuelos"))
    prueba(A, "usr_analista borra hechos (DELETE dw.fact_vuelos)", "DENEGADO",
           pg("usr_analista", "aerolinea_dw", "DELETE FROM dw.fact_vuelos"))
    prueba(A, "usr_airflow inserta en dimensiones (transacción revertida)", "PERMITIDO",
           pg("usr_airflow", "aerolinea_dw", "INSERT INTO dw.dim_canal (canal, nombre, tipo) VALUES ('prueba','Prueba','Directo') RETURNING canal_key"))
    prueba(A, "usr_airflow borra hechos (DELETE dw.fact_vuelos)", "DENEGADO",
           pg("usr_airflow", "aerolinea_dw", "DELETE FROM dw.fact_vuelos"))
    prueba(A, "usr_airflow ejecuta DDL (DROP TABLE dw.fact_reservas)", "DENEGADO",
           pg("usr_airflow", "aerolinea_dw", "DROP TABLE dw.fact_reservas"))
    prueba(A, "usr_airflow refresca el cubo vía dw.refrescar_cubo()", "PERMITIDO",
           pg("usr_airflow", "aerolinea_dw", "SELECT * FROM dw.refrescar_cubo()", rollback=False))
    prueba(A, "usr_airflow lee la fuente aerolinea_oltp", "DENEGADO",
           pg("usr_airflow", "aerolinea_oltp", "SELECT 1"))
    prueba(A, "usr_nifi lee operaciones.vuelos (extracción)", "PERMITIDO",
           pg("usr_nifi", "aerolinea_oltp", "SELECT COUNT(*) FROM operaciones.vuelos"))
    prueba(A, "usr_nifi modifica la fuente (UPDATE operaciones.vuelos)", "DENEGADO",
           pg("usr_nifi", "aerolinea_oltp", "UPDATE operaciones.vuelos SET pasajeros = 0"))
    prueba(A, "usr_nifi lee nombres de tripulantes (columna nombre)", "DENEGADO",
           pg("usr_nifi", "aerolinea_oltp", "SELECT nombre FROM operaciones.tripulantes LIMIT 1"))
    prueba(A, "usr_nifi lee columnas no personales de tripulantes", "PERMITIDO",
           pg("usr_nifi", "aerolinea_oltp", "SELECT id_tripulante, cargo FROM operaciones.tripulantes LIMIT 1"))

    def vista_tripulantes():
        fila = pg("usr_nifi", "aerolinea_oltp",
                  "SELECT iniciales, licencia_enmascarada FROM operaciones.v_tripulantes_protegida LIMIT 1")()
        assert "***" in fila and re.search(r"[A-Z]\. [A-Z]\.", fila), f"no enmascarado: {fila}"
        return fila
    prueba(A, "Vista v_tripulantes_protegida enmascara nombre y licencia", "PERMITIDO", vista_tripulantes)

    # ---------------- MongoDB ----------------
    A = "MongoDB"
    prueba(A, "usr_analista consulta la colección reservas (datos en claro)", "DENEGADO",
           lambda: str(mongo("usr_analista").reservas.find_one({}, {"_id": 0, "id_reserva": 1})))

    def vista_mongo():
        doc = mongo("usr_analista").vista_reservas_protegida.find_one({"pasajeros.0": {"$exists": True}})
        p = doc["pasajeros"][0]
        assert re.fullmatch(r"(\w\*\*\* ?)+", p["nombre"]), f"nombre visible: {p['nombre']}"
        assert p["pasaporte"].startswith("******") and len(p["pasaporte"]) == 9, f"pasaporte visible: {p['pasaporte']}"
        assert p["correo"] == "***@***" and "fecha_nacimiento" not in p
        return f"nombre={p['nombre']} pasaporte={p['pasaporte']} telefono={p['telefono']}"
    prueba(A, "usr_analista consulta vista_reservas_protegida (enmascarada)", "PERMITIDO", vista_mongo)
    prueba(A, "usr_nifi inserta documentos en reservas", "DENEGADO",
           lambda: str(mongo("usr_nifi").reservas.insert_one({"id_reserva": "PRUEBA"}).inserted_id))
    prueba(A, "usr_nifi lee reservas (ingesta)", "PERMITIDO",
           lambda: str(mongo("usr_nifi").reservas.count_documents({})))
    prueba(A, "usr_simulador elimina reservas", "DENEGADO",
           lambda: str(mongo("usr_simulador").reservas.delete_many({"id_reserva": "NO-EXISTE"}).deleted_count))

    # ---------------- MinIO ----------------
    A = "MinIO"
    clave_raw = primer_objeto("raw", "postgresql/")
    clave_cur = primer_objeto("curated", "vuelos/")
    prueba(A, "nifi-ingesta escribe en raw", "PERMITIDO",
           lambda: s3("nifi-ingesta").put_object(Bucket="raw", Key="pruebas/seguridad.txt", Body=b"ok") and "")
    prueba(A, "nifi-ingesta lee de raw (solo escribe)", "DENEGADO",
           lambda: s3("nifi-ingesta").get_object(Bucket="raw", Key=clave_raw) and "")
    prueba(A, "nifi-ingesta escribe en curated", "DENEGADO",
           lambda: s3("nifi-ingesta").put_object(Bucket="curated", Key="x.txt", Body=b"x") and "")
    prueba(A, "etl-airflow lee raw y escribe curated", "PERMITIDO",
           lambda: s3("etl-airflow").get_object(Bucket="raw", Key=clave_raw) and "")
    prueba(A, "etl-airflow modifica raw (inmutable para el ETL)", "DENEGADO",
           lambda: s3("etl-airflow").put_object(Bucket="raw", Key="x.txt", Body=b"x") and "")
    prueba(A, "analista-lago lee curated", "PERMITIDO",
           lambda: s3("analista-lago").get_object(Bucket="curated", Key=clave_cur) and "")
    prueba(A, "analista-lago lee raw (contiene datos personales)", "DENEGADO",
           lambda: s3("analista-lago").get_object(Bucket="raw", Key=clave_raw) and "")

    # ---------------- Protección de datos ----------------
    A = "Datos personales"

    def curated_sin_pii():
        cliente = s3("analista-lago")
        clave = cliente.list_objects_v2(Bucket="curated", Prefix="reservas/", MaxKeys=1)["Contents"][0]["Key"]
        tabla = pq.read_table(io.BytesIO(cliente.get_object(Bucket="curated", Key=clave)["Body"].read()))
        columnas = set(tabla.column_names)
        assert not (columnas & PII), f"columnas personales en curated: {columnas & PII}"
        seud = tabla.column("pasajeros_seudonimo").to_pylist()[0][0]
        assert re.fullmatch(r"[0-9a-f]{20}", seud), "seudónimo inválido"
        return f"columnas={sorted(columnas)[:6]}... seudónimo={seud}"
    prueba(A, "curated/reservas no contiene datos personales (seudonimizado)", "PERMITIDO", curated_sin_pii)

    def bi_sin_pii():
        with psycopg.connect(host="postgres", dbname="aerolinea_dw", user="usr_metabase",
                             password=CLAVES_PG["usr_metabase"]) as c:
            cols = {r[0] for r in c.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'bi'").fetchall()}
        assert not (cols & PII), f"PII en bi: {cols & PII}"
        return f"{len(cols)} columnas revisadas en el esquema bi, ninguna personal"
    prueba(A, "La capa bi (Metabase) no expone columnas personales", "PERMITIDO", bi_sin_pii)

    # ---------------- Informe ----------------
    total, ok = len(resultados), sum(1 for r in resultados if r[4] == "✅")
    lineas = [
        "# Resultados de las pruebas de seguridad",
        "",
        f"Ejecutado: {datetime.now().strftime('%Y-%m-%d %H:%M')} — `docker compose --profile pruebas run --rm pruebas-seguridad`",
        "",
        f"**{ok} de {total} pruebas con el resultado esperado.**",
        "",
        "| Área | Prueba | Esperado | Obtenido | | Detalle |",
        "|---|---|---|---|---|---|",
    ]
    for area, desc, esp, obt, marca, det in resultados:
        lineas.append(f"| {area} | {desc} | {esp} | {obt} | {marca} | `{det.replace('|', '/')}` |")
    salida = Path("/proyecto/seguridad/resultados_pruebas_seguridad.md")
    salida.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    dueno = salida.parent.stat()
    try:
        os.chown(salida, dueno.st_uid, dueno.st_gid)
    except PermissionError:
        pass
    print(f"\n{ok}/{total} pruebas correctas. Evidencia: seguridad/resultados_pruebas_seguridad.md")
    if ok != total:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
