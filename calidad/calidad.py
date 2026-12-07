"""Proceso de calidad: zona raw -> zonas curated y rejected (MinIO).

Lo ejecuta la tarea ``procesar_calidad`` del DAG de Airflow; también puede correrse a mano:

    docker compose exec airflow python -m calidad.calidad

Diseño
------
* **Reglas documentadas** en ``REGLAS`` (y en calidad/REGLAS_CALIDAD.md): cada una tiene
  identificador, fuente, acción (corregir, rechazar o marcar) y descripción.
* **Idempotente**: curated es una *fusión determinista por clave* de lo que ya estaba en
  curated con lo que hay en raw (gana la versión más reciente). Ejecutarlo dos veces con
  la misma entrada produce exactamente los mismos archivos. Como fusiona con curated, la
  historia se conserva aunque los archivos de raw expiren (retención de 30 días). Excepción:
  las reservas se reconstruyen con la última instantánea COMPLETA de MongoDB, para que una
  supresión en la fuente (Ley 8968, art. 7) se propague a curated.
* **Curated** se escribe en Parquet particionado estilo Hive (``anio=AAAA/mes=MM``).
* **Rejected** guarda cada registro rechazado con su(s) motivo(s) y la regla aplicada.
* **Reporte** JSON por ejecución en ``curated/reportes/``.
* **Protección de datos** (Ley 8968): en curated los pasajeros se seudonimizan (HMAC del
  pasaporte) y se eliminan nombre, correo, teléfono y fecha de nacimiento.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

import boto3
import pyarrow as pa
import pyarrow.parquet as pq

# ---------------------------------------------------------------------------
# Catálogo de reglas
# ---------------------------------------------------------------------------
REGLAS = {
    # vuelos (PostgreSQL, extracción incremental)
    "V01": ("vuelos", "corregir", "Versiones repetidas de un vuelo (extracciones incrementales): se conserva la más reciente por actualizado_en"),
    "V02": ("vuelos", "corregir", "codigo_vuelo con espacios o minúsculas: se normaliza (TRIM + MAYÚSCULAS)"),
    "V03": ("vuelos", "corregir", "estado con formato inconsistente: se normaliza a OPERADO/CANCELADO/PROGRAMADO"),
    "V04": ("vuelos", "rechazar", "Campo obligatorio nulo (fecha, hora, ruta, aeronave o pasajeros)"),
    "V05": ("vuelos", "rechazar", "Pasajeros negativos"),
    "V06": ("vuelos", "rechazar", "Pasajeros superan la capacidad de la aeronave asignada"),
    "V07": ("vuelos", "rechazar", "Ruta o aeronave inexistente en los catálogos"),
    "V08": ("vuelos", "rechazar", "Vuelo sin evento de cierre (despegue o cancelación): pendiente, se reevalúa en cada ejecución"),
    "V09": ("vuelos", "corregir", "Estado desactualizado respecto de los eventos en tiempo real: se toma el estado del evento de cierre"),
    "V10": ("vuelos", "corregir", "Retraso negativo (salida adelantada): se registra como 0 minutos de retraso"),
    "V11": ("vuelos", "marcar", "Retraso atípico (> 120 min): se marca retraso_atipico = true"),
    "V12": ("vuelos", "marcar", "Sin reporte meteorológico del aeropuerto ese día: clima 'Sin dato' y clima_sin_dato = true"),
    # eventos (Kafka)
    "E01": ("eventos", "corregir", "Evento duplicado (mismo id_evento, entrega al-menos-una-vez): se deduplica"),
    "E02": ("eventos", "corregir", "ts_evento en formato alterno (dd/mm/aaaa o con espacio): se normaliza a ISO-8601"),
    "E03": ("eventos", "rechazar", "ts_evento ilegible o campo obligatorio faltante"),
    "E04": ("eventos", "rechazar", "Evento de un vuelo inexistente en la fuente relacional"),
    # reservas (MongoDB)
    "R01": ("reservas", "corregir", "Reserva duplicada (mismo id_reserva): se deduplica conservando la más reciente"),
    "R02": ("reservas", "corregir", "canal con formato inconsistente: se normaliza (minúsculas, sin espacios)"),
    "R03": ("reservas", "rechazar", "Monto negativo"),
    "R04": ("reservas", "rechazar", "Reserva de un vuelo inexistente (huérfana)"),
    "R05": ("reservas", "rechazar", "Estado fuera de dominio o sin pasajeros"),
    "R06": ("reservas", "marcar", "Pasaporte con formato inválido: se marca pasaporte_invalido = true"),
    # meteorología (archivo CSV)
    "M01": ("meteorologia", "corregir", "condicion con mayúsculas/espacios inconsistentes: se normaliza"),
    "M02": ("meteorologia", "corregir", "Fila duplicada (misma fecha y aeropuerto): se deduplica"),
    "M03": ("meteorologia", "rechazar", "Precipitación negativa"),
    "M04": ("meteorologia", "rechazar", "Condición fuera de dominio, fecha inválida o aeropuerto inexistente"),
}

CONDICIONES = {"soleado": "Soleado", "nublado": "Nublado", "lluvia": "Lluvia", "tormenta": "Tormenta"}
ESTADOS_VUELO = {"OPERADO", "CANCELADO", "PROGRAMADO"}
ESTADOS_RESERVA = {"confirmada", "cancelada", "no_show"}
CANALES = {"web", "app", "agencia", "call_center"}
UMBRAL_ATIPICO = 120
RE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
RE_PASAPORTE = re.compile(r"^(\d{9}|[A-Z]{2}[A-Z]\d{7})$")


# ---------------------------------------------------------------------------
# Acceso al lago
# ---------------------------------------------------------------------------
def cliente_s3():
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("MINIO_ENDPOINT", "http://localhost:9000"),
        aws_access_key_id=os.environ.get("MINIO_USUARIO", "etl-airflow"),
        aws_secret_access_key=os.environ.get("MINIO_CLAVE", "AirflowLake2026"),
        region_name="us-east-1",
    )


def listar(s3, bucket, prefijo):
    salida = []
    for pagina in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefijo):
        salida += pagina.get("Contents", [])
    return salida


def leer_texto(s3, bucket, clave) -> str:
    return s3.get_object(Bucket=bucket, Key=clave)["Body"].read().decode("utf-8-sig")


def leer_parquet_prefijo(s3, bucket, prefijo) -> list[dict]:
    filas = []
    for obj in listar(s3, bucket, prefijo):
        if obj["Key"].endswith(".parquet"):
            cuerpo = s3.get_object(Bucket=bucket, Key=obj["Key"])["Body"].read()
            filas += pq.read_table(io.BytesIO(cuerpo)).to_pylist()
    return filas


def escribir_particionado(s3, entidad, filas, esquema, campo_fecha):
    """Reescribe curated/<entidad>/anio=AAAA/mes=MM/<entidad>.parquet y borra particiones obsoletas."""
    grupos = defaultdict(list)
    for f in filas:
        d = f[campo_fecha]
        grupos[(d.year, d.month)].append(f)
    escritas = set()
    for (anio, mes), contenido in sorted(grupos.items()):
        clave = f"{entidad}/anio={anio}/mes={mes:02d}/{entidad}.parquet"
        contenido.sort(key=lambda x: json.dumps(x, default=str, sort_keys=True))
        buf = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(contenido, schema=esquema), buf, compression="snappy")
        s3.put_object(Bucket="curated", Key=clave, Body=buf.getvalue())
        escritas.add(clave)
    for obj in listar(s3, "curated", f"{entidad}/"):
        if obj["Key"] not in escritas:
            s3.delete_object(Bucket="curated", Key=obj["Key"])
    return len(escritas)


def escribir_parquet(s3, bucket, clave, filas, esquema):
    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(filas, schema=esquema), buf, compression="snappy")
    s3.put_object(Bucket=bucket, Key=clave, Body=buf.getvalue())


def escribir_rechazados(s3, entidad, rechazados):
    """rejected/<entidad>/rechazados.jsonl: estado vigente de los rechazos (idempotente)."""
    rechazados = sorted(rechazados, key=lambda r: json.dumps(r, default=str, sort_keys=True))
    cuerpo = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rechazados)
    s3.put_object(Bucket="rejected", Key=f"{entidad}/rechazados.jsonl", Body=cuerpo.encode("utf-8"),
                  ContentType="application/x-ndjson")


# ---------------------------------------------------------------------------
# Conversión de tipos
# ---------------------------------------------------------------------------
def a_fecha(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) or str(v).isdigit():
        return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc).date()
    return date.fromisoformat(str(v)[:10])


def a_hora(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)) or str(v).isdigit():
        s = (int(v) // 1000) % 86400
        return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return str(v)[:8]


def a_timestamp(v) -> datetime | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)
    if isinstance(v, (int, float)) or str(v).isdigit():
        return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc).replace(tzinfo=None)
    return datetime.fromisoformat(str(v).replace("Z", ""))


def ts_evento(texto) -> tuple[datetime | None, bool]:
    """Devuelve (timestamp, fue_corregido). Acepta ISO, 'aaaa-mm-dd hh:mm' y 'dd/mm/aaaa hh:mm'."""
    if not texto:
        return None, False
    if RE_ISO.match(texto):
        return datetime.fromisoformat(texto), False
    for formato in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(texto, formato), True
        except ValueError:
            continue
    return None, False


def seudonimo(valor: str) -> str:
    sal = os.environ.get("SAL_SEUDONIMIZACION", "isw623-g5-sal-seudonimos").encode()
    return hmac.new(sal, valor.encode(), hashlib.sha256).hexdigest()[:20]


# ---------------------------------------------------------------------------
# Esquemas de curated
# ---------------------------------------------------------------------------
ESQ_VUELOS = pa.schema([
    ("id_operacion", pa.string()), ("codigo_vuelo", pa.string()), ("fecha", pa.date32()),
    ("hora_salida", pa.string()), ("codigo_ruta", pa.string()), ("matricula", pa.string()),
    ("capacidad", pa.int32()), ("pasajeros", pa.int32()), ("estado", pa.string()),
    ("cancelado", pa.bool_()), ("salida_real", pa.timestamp("s")), ("retraso_minutos", pa.int32()),
    ("clima_origen", pa.string()), ("clima_destino", pa.string()),
    ("retraso_atipico", pa.bool_()), ("clima_sin_dato", pa.bool_()), ("actualizado_en", pa.timestamp("ms")),
])
ESQ_EVENTOS = pa.schema([
    ("id_evento", pa.string()), ("id_operacion", pa.string()), ("tipo_evento", pa.string()),
    ("ts_evento", pa.timestamp("s")), ("codigo_vuelo", pa.string()), ("codigo_ruta", pa.string()),
    ("matricula", pa.string()), ("aeropuerto_origen", pa.string()), ("aeropuerto_destino", pa.string()),
    ("detalle", pa.string()),
])
ESQ_RESERVAS = pa.schema([
    ("id_reserva", pa.string()), ("id_operacion", pa.string()), ("fecha_vuelo", pa.date32()),
    ("canal", pa.string()), ("estado", pa.string()), ("fecha_reserva", pa.timestamp("s")),
    ("monto_usd", pa.float64()), ("pasajeros", pa.int32()), ("nacionalidades", pa.list_(pa.string())),
    ("pasajeros_seudonimo", pa.list_(pa.string())), ("pasaporte_invalido", pa.bool_()),
    ("actualizado_en", pa.timestamp("s")),
])
ESQ_METEO = pa.schema([
    ("fecha", pa.date32()), ("aeropuerto", pa.string()), ("condicion", pa.string()),
    ("precipitacion_mm", pa.float64()), ("viento_kmh", pa.float64()), ("visibilidad_km", pa.float64()),
])


# ---------------------------------------------------------------------------
# Proceso
# ---------------------------------------------------------------------------
class Contador:
    def __init__(self):
        self.reglas = Counter()
        self.rechazados = defaultdict(list)

    def aplicar(self, regla, n=1):
        self.reglas[regla] += n

    def rechazar(self, entidad, registro, reglas):
        for r in reglas:
            self.reglas[r] += 1
        self.rechazados[entidad].append({
            "reglas": reglas,
            "motivos": [REGLAS[r][2] for r in reglas],
            "registro": registro,
        })


def leer_raw_json(s3, prefijo):
    registros, archivos = [], []
    for obj in sorted(listar(s3, "raw", prefijo), key=lambda o: o["Key"]):
        texto = leer_texto(s3, "raw", obj["Key"]).strip()
        if not texto:
            continue
        archivos.append(obj["Key"])
        if texto.startswith("["):
            registros += json.loads(texto)
        else:
            registros += [json.loads(linea) for linea in texto.splitlines() if linea.strip()]
    return registros, archivos


def ultimo_por_clave(registros, clave, version):
    mejor = {}
    for r in registros:
        k = r.get(clave)
        if k is None:
            continue
        if k not in mejor or (version(r) or datetime.min) >= (version(mejor[k]) or datetime.min):
            mejor[k] = r
    return mejor


def procesar(lote: str | None = None) -> dict:
    s3 = cliente_s3()
    lote = lote or datetime.now().strftime("%Y%m%dT%H%M%S")
    c = Contador()
    fuentes = {}

    # ---------------- catálogos (PostgreSQL) ----------------
    catalogos = {}
    for entidad, clave in (("aeropuertos", "codigo_iata"), ("rutas", "codigo_ruta"), ("aeronaves", "matricula")):
        regs, arch = leer_raw_json(s3, f"postgresql/{entidad}/")
        previos = leer_parquet_prefijo(s3, "curated", f"catalogos/{entidad}/")
        todos = previos + regs
        catalogos[entidad] = ultimo_por_clave(todos, clave, lambda r: a_timestamp(r.get("actualizado_en")))
        fuentes[f"postgresql.{entidad}"] = {"archivos_raw": len(arch), "registros_raw": len(regs)}
        filas = []
        for r in catalogos[entidad].values():
            fila = {k: v for k, v in r.items()}
            fila["actualizado_en"] = a_timestamp(r.get("actualizado_en"))
            filas.append(fila)
        filas.sort(key=lambda x: x[clave])
        if filas:
            buf = io.BytesIO()
            pq.write_table(pa.Table.from_pylist(filas), buf)
            s3.put_object(Bucket="curated", Key=f"catalogos/{entidad}/{entidad}.parquet", Body=buf.getvalue())
    if not catalogos["rutas"] or not catalogos["aeronaves"]:
        raise RuntimeError("Los catálogos de rutas/aeronaves aún no están en raw (¿NiFi ya ingirió?)")
    rutas = catalogos["rutas"]
    aeronaves = catalogos["aeronaves"]
    aeropuertos = set(catalogos["aeropuertos"])

    # ---------------- vuelos (fuente para validar referencias) ----------------
    raw_vuelos, arch_v = leer_raw_json(s3, "postgresql/vuelos/")
    curated_vuelos = leer_parquet_prefijo(s3, "curated", "vuelos/")
    ids_por_version = Counter(r.get("id_operacion") for r in raw_vuelos)
    c.aplicar("V01", sum(n - 1 for n in ids_por_version.values() if n > 1))
    ultimos_raw = ultimo_por_clave(raw_vuelos, "id_operacion", lambda r: a_timestamp(r.get("actualizado_en")))
    vuelos_conocidos = set(ultimos_raw) | {v["id_operacion"] for v in curated_vuelos}
    fuentes["postgresql.vuelos"] = {"archivos_raw": len(arch_v), "registros_raw": len(raw_vuelos),
                                    "vuelos_distintos_raw": len(ultimos_raw)}

    # ---------------- meteorología (archivo) ----------------
    filas_meteo, arch_m = [], []
    for obj in sorted(listar(s3, "raw", "meteorologia/"), key=lambda o: o["Key"]):
        if obj["Key"].endswith(".csv"):
            arch_m.append(obj["Key"])
            filas_meteo += list(csv.DictReader(io.StringIO(leer_texto(s3, "raw", obj["Key"]))))
    fuentes["meteorologia"] = {"archivos_raw": len(arch_m), "registros_raw": len(filas_meteo)}
    meteo = {(m["fecha"], m["aeropuerto"]): m for m in leer_parquet_prefijo(s3, "curated", "meteorologia/")}
    vistos = set()
    for f in filas_meteo:
        motivos = []
        condicion_original = f.get("condicion") or ""
        condicion = CONDICIONES.get(condicion_original.strip().lower())
        if condicion and condicion != condicion_original:
            c.aplicar("M01")
        try:
            fecha = date.fromisoformat(f.get("fecha", ""))
            precip = float(f["precipitacion_mm"])
            viento = float(f["viento_kmh"])
            visib = float(f["visibilidad_km"])
        except (ValueError, KeyError, TypeError):
            fecha, precip = None, 0.0
        if not condicion or fecha is None or f.get("aeropuerto") not in aeropuertos:
            motivos.append("M04")
        elif precip < 0:
            motivos.append("M03")
        if motivos:
            c.rechazar("meteorologia", f, motivos)
            continue
        clave = (fecha, f["aeropuerto"])
        if clave in vistos:
            c.aplicar("M02")
        vistos.add(clave)
        meteo[clave] = {"fecha": fecha, "aeropuerto": f["aeropuerto"], "condicion": condicion,
                        "precipitacion_mm": precip, "viento_kmh": viento, "visibilidad_km": visib}

    # ---------------- eventos (Kafka) ----------------
    raw_eventos, arch_e = leer_raw_json(s3, "kafka/")
    fuentes["kafka.vuelos.eventos"] = {"archivos_raw": len(arch_e), "registros_raw": len(raw_eventos)}
    eventos = {e["id_evento"]: e for e in leer_parquet_prefijo(s3, "curated", "eventos/")}
    vistos = set()
    for e in raw_eventos:
        ts, corregido = ts_evento(e.get("ts_evento"))
        if ts is None or not e.get("id_evento") or not e.get("id_operacion") or not e.get("tipo_evento"):
            c.rechazar("eventos", e, ["E03"])
            continue
        if e["id_operacion"] not in vuelos_conocidos:
            c.rechazar("eventos", e, ["E04"])
            continue
        if e["id_evento"] in vistos:
            c.aplicar("E01")
            continue
        vistos.add(e["id_evento"])
        if corregido:
            c.aplicar("E02")
        detalle = {k: v for k, v in e.items() if k in ("motivo", "retraso_estimado_min", "pasajeros_a_bordo")}
        eventos[e["id_evento"]] = {
            "id_evento": e["id_evento"], "id_operacion": e["id_operacion"], "tipo_evento": e["tipo_evento"],
            "ts_evento": ts, "codigo_vuelo": e.get("codigo_vuelo"), "codigo_ruta": e.get("codigo_ruta"),
            "matricula": e.get("matricula"), "aeropuerto_origen": e.get("aeropuerto_origen"),
            "aeropuerto_destino": e.get("aeropuerto_destino"),
            "detalle": json.dumps(detalle, ensure_ascii=False) if detalle else None,
        }
    cierre = {}
    for e in eventos.values():
        if e["tipo_evento"] in ("despegue", "vuelo_cancelado"):
            cierre[e["id_operacion"]] = e

    # ---------------- vuelos: validación y enriquecimiento ----------------
    vuelos = {v["id_operacion"]: v for v in curated_vuelos}
    for r in ultimos_raw.values():
        motivos = []
        id_op = r["id_operacion"]
        codigo = (r.get("codigo_vuelo") or "")
        if codigo != codigo.strip().upper():
            c.aplicar("V02")
        codigo = codigo.strip().upper()
        estado = (r.get("estado") or "").strip().upper()
        if estado != r.get("estado"):
            c.aplicar("V03")
        try:
            fecha = a_fecha(r.get("fecha"))
        except ValueError:
            fecha = None
        hora = a_hora(r.get("hora_salida_programada"))
        pasajeros = r.get("pasajeros")
        if None in (fecha, hora, pasajeros) or not r.get("codigo_ruta") or not r.get("matricula"):
            motivos.append("V04")
        ruta = rutas.get(r.get("codigo_ruta"))
        avion = aeronaves.get(r.get("matricula"))
        if not ruta or not avion:
            motivos.append("V07")
        if pasajeros is not None:
            if pasajeros < 0:
                motivos.append("V05")
            elif avion and pasajeros > int(avion["capacidad"]):
                motivos.append("V06")
        evento = cierre.get(id_op)
        if not motivos and evento is None:
            motivos.append("V08")
        if not motivos and estado not in ESTADOS_VUELO:
            motivos.append("V04")
        if motivos:
            c.rechazar("vuelos", r, motivos)
            # si una versión anterior ya era válida, se conserva en curated
            continue

        estado_evento = "CANCELADO" if evento["tipo_evento"] == "vuelo_cancelado" else "OPERADO"
        if estado != estado_evento:
            c.aplicar("V09")
        cancelado = estado_evento == "CANCELADO"
        programada = datetime.combine(fecha, datetime.strptime(hora, "%H:%M:%S").time())
        if cancelado:
            retraso, salida_real = 0, None
        else:
            salida_real = evento["ts_evento"]
            retraso = int((salida_real - programada).total_seconds() // 60)
            if retraso < 0:
                c.aplicar("V10")
                retraso = 0
        atipico = retraso > UMBRAL_ATIPICO
        if atipico:
            c.aplicar("V11")
        m_origen = meteo.get((fecha, ruta["origen"]))
        m_destino = meteo.get((fecha, ruta["destino"]))
        sin_dato = m_origen is None
        if sin_dato:
            c.aplicar("V12")
        vuelos[id_op] = {
            "id_operacion": id_op, "codigo_vuelo": codigo, "fecha": fecha, "hora_salida": hora,
            "codigo_ruta": r["codigo_ruta"], "matricula": r["matricula"], "capacidad": int(avion["capacidad"]),
            "pasajeros": 0 if cancelado else int(pasajeros), "estado": estado_evento, "cancelado": cancelado,
            "salida_real": salida_real, "retraso_minutos": retraso,
            "clima_origen": m_origen["condicion"] if m_origen else "Sin dato",
            "clima_destino": m_destino["condicion"] if m_destino else "Sin dato",
            "retraso_atipico": atipico, "clima_sin_dato": sin_dato,
            "actualizado_en": a_timestamp(r.get("actualizado_en")),
        }

    # ---------------- reservas (MongoDB: instantánea más reciente) ----------------
    snaps = sorted((o for o in listar(s3, "raw", "mongodb/reservas/") if o["Key"].endswith(".json")),
                   key=lambda o: o["LastModified"])
    raw_reservas = json.loads(leer_texto(s3, "raw", snaps[-1]["Key"])) if snaps else []
    fuentes["mongodb.reservas"] = {"archivos_raw": len(snaps), "instantanea_usada": snaps[-1]["Key"] if snaps else None,
                                   "registros_raw": len(raw_reservas)}
    # Cada instantánea de MongoDB es COMPLETA: curated se reconstruye solo con la última, de modo que
    # una reserva suprimida en la fuente (Ley 8968, art. 7) desaparece también de curated. Si raw ya
    # no tiene instantáneas (caducadas), se conserva el curated vigente.
    reservas = {} if snaps else {r["id_reserva"]: r for r in leer_parquet_prefijo(s3, "curated", "reservas/")}
    conteo = Counter(r.get("id_reserva") for r in raw_reservas)
    c.aplicar("R01", sum(n - 1 for n in conteo.values() if n > 1))
    for r in ultimo_por_clave(raw_reservas, "id_reserva", lambda x: a_timestamp(x.get("actualizado_en"))).values():
        motivos = []
        canal = (r.get("canal") or "").strip().lower()
        if canal != r.get("canal"):
            c.aplicar("R02")
        if canal not in CANALES:
            canal = "desconocido"
        pax = r.get("pasajeros") or []
        if r.get("id_operacion") not in vuelos_conocidos:
            motivos.append("R04")
        if (r.get("monto_usd") or 0) < 0:
            motivos.append("R03")
        if r.get("estado") not in ESTADOS_RESERVA or not pax:
            motivos.append("R05")
        if motivos:
            # el registro rechazado tampoco expone datos personales
            protegido = {k: v for k, v in r.items() if k != "pasajeros"}
            protegido["pasajeros"] = len(pax)
            c.rechazar("reservas", protegido, motivos)
            continue
        invalido = any(not RE_PASAPORTE.match(str(p.get("pasaporte", ""))) for p in pax)
        if invalido:
            c.aplicar("R06")
        vuelo = vuelos.get(r["id_operacion"])
        fecha_vuelo = vuelo["fecha"] if vuelo else datetime.strptime(r["id_operacion"][3:11], "%Y%m%d").date()
        reservas[r["id_reserva"]] = {
            "id_reserva": r["id_reserva"], "id_operacion": r["id_operacion"], "fecha_vuelo": fecha_vuelo,
            "canal": canal, "estado": r["estado"], "fecha_reserva": a_timestamp(r.get("fecha_reserva")),
            "monto_usd": round(float(r["monto_usd"]), 2), "pasajeros": len(pax),
            "nacionalidades": [p.get("nacionalidad") for p in pax],
            "pasajeros_seudonimo": [seudonimo(str(p.get("pasaporte", ""))) for p in pax],
            "pasaporte_invalido": invalido, "actualizado_en": a_timestamp(r.get("actualizado_en")),
        }

    # ---------------- escritura ----------------
    particiones = {
        "vuelos": escribir_particionado(s3, "vuelos", list(vuelos.values()), ESQ_VUELOS, "fecha"),
        "eventos": escribir_particionado(s3, "eventos", list(eventos.values()), ESQ_EVENTOS, "ts_evento"),
        "reservas": escribir_particionado(s3, "reservas", list(reservas.values()), ESQ_RESERVAS, "fecha_vuelo"),
        "meteorologia": escribir_particionado(s3, "meteorologia", list(meteo.values()), ESQ_METEO, "fecha"),
    }
    for entidad in ("vuelos", "eventos", "reservas", "meteorologia"):
        escribir_rechazados(s3, entidad, c.rechazados.get(entidad, []))

    reporte = {
        "lote_calidad": lote,
        "ejecutado_en": datetime.now().isoformat(timespec="seconds"),
        "fuentes": fuentes,
        "curated": {
            "vuelos": len(vuelos), "eventos": len(eventos), "reservas": len(reservas), "meteorologia": len(meteo),
            "particiones": particiones,
        },
        "rechazados": {k: len(v) for k, v in c.rechazados.items()},
        "reglas": [
            {"regla": r, "fuente": f, "accion": a, "descripcion": d, "registros": c.reglas.get(r, 0)}
            for r, (f, a, d) in REGLAS.items()
        ],
        "totales_curated": {
            "vuelos": len(vuelos),
            "pasajeros": sum(v["pasajeros"] for v in vuelos.values()),
            "retraso_minutos": sum(v["retraso_minutos"] for v in vuelos.values()),
        },
    }
    cuerpo = json.dumps(reporte, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    s3.put_object(Bucket="curated", Key=f"reportes/calidad_{lote}.json", Body=cuerpo, ContentType="application/json")
    s3.put_object(Bucket="curated", Key="reportes/calidad_ultimo.json", Body=cuerpo, ContentType="application/json")
    return reporte


if __name__ == "__main__":
    print(json.dumps(procesar(), ensure_ascii=False, indent=2, default=str))
