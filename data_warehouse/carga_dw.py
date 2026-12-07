"""Carga del data warehouse (aerolinea_dw) desde la zona curated de MinIO.

Funciones usadas por las tareas del DAG ``aerolinea_pipeline``:

* ``cargar_dimensiones``  upsert (SCD tipo 1) de dim_ruta, dim_aeronave y miembros nuevos de
                          dim_clima / dim_canal / dim_fecha.
* ``cargar_hechos``       upsert de fact_vuelos y fact_reservas por su clave natural.
* ``validar_cuadre``      compara curated contra el DW (conteos y sumas) y falla si no cuadra.
* ``registrar_calidad``   guarda el reporte de calidad en dw.calidad_resultados.
* ``refrescar_cubo``      refresca las vistas materializadas (dw.refrescar_cubo()).

Idempotencia: toda carga es ``INSERT ... ON CONFLICT (clave natural) DO UPDATE ... WHERE
los valores cambiaron``. Repetir la carga con el mismo curated no cambia ninguna fila.
"""

from __future__ import annotations

import os
from collections import defaultdict
from decimal import Decimal

import psycopg2
from psycopg2.extras import execute_values

from calidad.calidad import cliente_s3, leer_parquet_prefijo


def conexion():
    return psycopg2.connect(
        host=os.environ.get("DW_HOST", "localhost"),
        port=int(os.environ.get("DW_PUERTO", "5432")),
        dbname=os.environ.get("DW_BASE", "aerolinea_dw"),
        user=os.environ.get("DW_USUARIO", "usr_airflow"),
        password=os.environ.get("DW_CLAVE", "AirflowEtl2026"),
        application_name="airflow-carga-dw",
    )


def leer_curated():
    s3 = cliente_s3()
    return {
        "vuelos": leer_parquet_prefijo(s3, "curated", "vuelos/"),
        "reservas": leer_parquet_prefijo(s3, "curated", "reservas/"),
        "rutas": leer_parquet_prefijo(s3, "curated", "catalogos/rutas/"),
        "aeropuertos": leer_parquet_prefijo(s3, "curated", "catalogos/aeropuertos/"),
        "aeronaves": leer_parquet_prefijo(s3, "curated", "catalogos/aeronaves/"),
    }


def _hechos_desde_curated(datos):
    """Calcula las filas de hechos a partir de curated (la misma lógica sirve para cuadrar)."""
    vuelos = {v["id_operacion"]: v for v in datos["vuelos"]}
    por_vuelo = defaultdict(lambda: {"ingresos": Decimal("0"), "confirmadas": 0, "no_show": 0})
    reservas = []
    for r in datos["reservas"]:
        v = vuelos.get(r["id_operacion"])
        if v is None:      # reserva de un vuelo aún pendiente de validar: se cargará luego
            continue
        reservas.append(r)
        if v["cancelado"]:  # vuelo cancelado: se reembolsa, no genera ingreso
            continue
        agg = por_vuelo[r["id_operacion"]]
        agg["ingresos"] += Decimal(str(r["monto_usd"]))
        if r["estado"] == "confirmada":
            agg["confirmadas"] += 1
        elif r["estado"] == "no_show":
            agg["no_show"] += r["pasajeros"]
    filas = []
    for v in vuelos.values():
        agg = por_vuelo[v["id_operacion"]]
        operado = 0 if v["cancelado"] else 1
        filas.append({
            "id_operacion": v["id_operacion"], "codigo_vuelo": v["codigo_vuelo"], "fecha": v["fecha"],
            "hora": int(v["hora_salida"][:2]), "codigo_ruta": v["codigo_ruta"], "matricula": v["matricula"],
            "clima_origen": v["clima_origen"], "clima_destino": v["clima_destino"],
            "operados": operado, "cancelados": 1 - operado,
            "puntuales": 1 if operado and v["retraso_minutos"] <= 15 else 0,
            "retrasados": 1 if operado and v["retraso_minutos"] > 15 else 0,
            "pasajeros": v["pasajeros"], "asientos": v["capacidad"] * operado,
            "retraso": v["retraso_minutos"], "confirmadas": agg["confirmadas"], "no_show": agg["no_show"],
            "ingresos": agg["ingresos"], "atipico": v["retraso_atipico"], "sin_dato": v["clima_sin_dato"],
        })
    return filas, reservas


# ---------------------------------------------------------------------------
def cargar_dimensiones(lote: str) -> dict:
    datos = leer_curated()
    aerop = {a["codigo_iata"]: a for a in datos["aeropuertos"]}
    rutas = [(
        r["codigo_ruta"], f"{r['origen']} → {r['destino']}",
        r["origen"], aerop[r["origen"]]["ciudad"], aerop[r["origen"]]["region"],
        r["destino"], aerop[r["destino"]]["ciudad"], aerop[r["destino"]]["region"],
        int(r["distancia_km"]), Decimal(str(r["tarifa_base_usd"])),
    ) for r in datos["rutas"]]
    aeronaves = [(
        a["matricula"], a["modelo"],
        "Turbohélice regional" if int(a["capacidad"]) >= 40 else "Avioneta / commuter",
        int(a["capacidad"]), int(a["anio_fabricacion"]),
    ) for a in datos["aeronaves"]]
    fechas = [v["fecha"] for v in datos["vuelos"]] + [r["fecha_reserva"].date() for r in datos["reservas"] if r["fecha_reserva"]]
    climas = {v["clima_origen"] for v in datos["vuelos"]} | {v["clima_destino"] for v in datos["vuelos"]}
    canales = {r["canal"] for r in datos["reservas"]}

    with conexion() as db, db.cursor() as cur:
        execute_values(cur, """
            INSERT INTO dw.dim_ruta (codigo_ruta, nombre_ruta, origen_iata, origen_ciudad, origen_region,
                                     destino_iata, destino_ciudad, destino_region, distancia_km, tarifa_base_usd)
            VALUES %s
            ON CONFLICT (codigo_ruta) DO UPDATE SET
                nombre_ruta = EXCLUDED.nombre_ruta, origen_iata = EXCLUDED.origen_iata,
                origen_ciudad = EXCLUDED.origen_ciudad, origen_region = EXCLUDED.origen_region,
                destino_iata = EXCLUDED.destino_iata, destino_ciudad = EXCLUDED.destino_ciudad,
                destino_region = EXCLUDED.destino_region, distancia_km = EXCLUDED.distancia_km,
                tarifa_base_usd = EXCLUDED.tarifa_base_usd, actualizado_en = now()
            WHERE (dw.dim_ruta.nombre_ruta, dw.dim_ruta.origen_ciudad, dw.dim_ruta.destino_ciudad,
                   dw.dim_ruta.distancia_km, dw.dim_ruta.tarifa_base_usd)
               IS DISTINCT FROM (EXCLUDED.nombre_ruta, EXCLUDED.origen_ciudad, EXCLUDED.destino_ciudad,
                   EXCLUDED.distancia_km, EXCLUDED.tarifa_base_usd)""", rutas)
        execute_values(cur, """
            INSERT INTO dw.dim_aeronave (matricula, modelo, categoria, capacidad, anio_fabricacion)
            VALUES %s
            ON CONFLICT (matricula) DO UPDATE SET
                modelo = EXCLUDED.modelo, categoria = EXCLUDED.categoria, capacidad = EXCLUDED.capacidad,
                anio_fabricacion = EXCLUDED.anio_fabricacion, actualizado_en = now()
            WHERE (dw.dim_aeronave.modelo, dw.dim_aeronave.capacidad, dw.dim_aeronave.anio_fabricacion)
               IS DISTINCT FROM (EXCLUDED.modelo, EXCLUDED.capacidad, EXCLUDED.anio_fabricacion)""", aeronaves)
        execute_values(cur, """INSERT INTO dw.dim_clima (condicion, severidad, es_adverso) VALUES %s
                               ON CONFLICT (condicion) DO NOTHING""",
                       [(c, 0, False) for c in climas])
        execute_values(cur, """INSERT INTO dw.dim_canal (canal, nombre, tipo) VALUES %s
                               ON CONFLICT (canal) DO NOTHING""",
                       [(c, c.replace("_", " ").capitalize(), "Desconocido") for c in canales])
        if fechas:
            cur.execute("SELECT dw.poblar_fechas(%s, %s)", (min(fechas), max(fechas)))
        cur.execute("SELECT (SELECT COUNT(*) FROM dw.dim_ruta), (SELECT COUNT(*) FROM dw.dim_aeronave)")
        n_rutas, n_aeronaves = cur.fetchone()
    resultado = {"lote": lote, "dim_ruta": n_rutas, "dim_aeronave": n_aeronaves}
    print("Dimensiones cargadas:", resultado)
    return resultado


def cargar_hechos(lote: str) -> dict:
    datos = leer_curated()
    filas, reservas = _hechos_desde_curated(datos)
    with conexion() as db, db.cursor() as cur:
        cur.execute("""CREATE TEMP TABLE stg_vuelos (
            id_operacion TEXT, codigo_vuelo TEXT, fecha DATE, hora SMALLINT, codigo_ruta TEXT, matricula TEXT,
            clima_origen TEXT, clima_destino TEXT, operados SMALLINT, cancelados SMALLINT, puntuales SMALLINT,
            retrasados SMALLINT, pasajeros INT, asientos INT, retraso INT, confirmadas INT, no_show INT,
            ingresos NUMERIC(12,2), atipico BOOLEAN, sin_dato BOOLEAN) ON COMMIT DROP""")
        columnas = ["id_operacion", "codigo_vuelo", "fecha", "hora", "codigo_ruta", "matricula", "clima_origen",
                    "clima_destino", "operados", "cancelados", "puntuales", "retrasados", "pasajeros", "asientos",
                    "retraso", "confirmadas", "no_show", "ingresos", "atipico", "sin_dato"]
        execute_values(cur, f"INSERT INTO stg_vuelos ({', '.join(columnas)}) VALUES %s",
                       [tuple(f[c] for c in columnas) for f in filas], page_size=2000)
        cur.execute("""
            INSERT INTO dw.fact_vuelos (id_operacion, codigo_vuelo, fecha_key, hora_key, ruta_key, aeronave_key,
                clima_origen_key, clima_destino_key, cantidad_vuelos, vuelos_operados, vuelos_cancelados,
                vuelos_puntuales, vuelos_retrasados, pasajeros, asientos_ofertados, retraso_minutos,
                reservas_confirmadas, pasajeros_no_show, ingresos_usd, retraso_atipico, clima_sin_dato, lote_carga)
            SELECT s.id_operacion, s.codigo_vuelo, f.fecha_key, s.hora,
                   COALESCE(r.ruta_key, 0), COALESCE(a.aeronave_key, 0),
                   COALESCE(co.clima_key, 0), COALESCE(cd.clima_key, 0), 1, s.operados, s.cancelados,
                   s.puntuales, s.retrasados, s.pasajeros, s.asientos, s.retraso, s.confirmadas, s.no_show,
                   s.ingresos, s.atipico, s.sin_dato, %(lote)s
            FROM stg_vuelos s
            JOIN dw.dim_fecha f ON f.fecha = s.fecha
            LEFT JOIN dw.dim_ruta r ON r.codigo_ruta = s.codigo_ruta
            LEFT JOIN dw.dim_aeronave a ON a.matricula = s.matricula
            LEFT JOIN dw.dim_clima co ON co.condicion = s.clima_origen
            LEFT JOIN dw.dim_clima cd ON cd.condicion = s.clima_destino
            ON CONFLICT (id_operacion) DO UPDATE SET
                codigo_vuelo = EXCLUDED.codigo_vuelo, fecha_key = EXCLUDED.fecha_key, hora_key = EXCLUDED.hora_key,
                ruta_key = EXCLUDED.ruta_key, aeronave_key = EXCLUDED.aeronave_key,
                clima_origen_key = EXCLUDED.clima_origen_key, clima_destino_key = EXCLUDED.clima_destino_key,
                vuelos_operados = EXCLUDED.vuelos_operados, vuelos_cancelados = EXCLUDED.vuelos_cancelados,
                vuelos_puntuales = EXCLUDED.vuelos_puntuales, vuelos_retrasados = EXCLUDED.vuelos_retrasados,
                pasajeros = EXCLUDED.pasajeros, asientos_ofertados = EXCLUDED.asientos_ofertados,
                retraso_minutos = EXCLUDED.retraso_minutos, reservas_confirmadas = EXCLUDED.reservas_confirmadas,
                pasajeros_no_show = EXCLUDED.pasajeros_no_show, ingresos_usd = EXCLUDED.ingresos_usd,
                retraso_atipico = EXCLUDED.retraso_atipico, clima_sin_dato = EXCLUDED.clima_sin_dato,
                lote_carga = EXCLUDED.lote_carga, actualizado_en = now()
            WHERE (dw.fact_vuelos.fecha_key, dw.fact_vuelos.ruta_key, dw.fact_vuelos.aeronave_key,
                   dw.fact_vuelos.clima_origen_key, dw.fact_vuelos.clima_destino_key, dw.fact_vuelos.vuelos_operados,
                   dw.fact_vuelos.pasajeros, dw.fact_vuelos.retraso_minutos, dw.fact_vuelos.reservas_confirmadas,
                   dw.fact_vuelos.pasajeros_no_show, dw.fact_vuelos.ingresos_usd, dw.fact_vuelos.retraso_atipico,
                   dw.fact_vuelos.clima_sin_dato, dw.fact_vuelos.codigo_vuelo, dw.fact_vuelos.hora_key)
              IS DISTINCT FROM
                  (EXCLUDED.fecha_key, EXCLUDED.ruta_key, EXCLUDED.aeronave_key, EXCLUDED.clima_origen_key,
                   EXCLUDED.clima_destino_key, EXCLUDED.vuelos_operados, EXCLUDED.pasajeros, EXCLUDED.retraso_minutos,
                   EXCLUDED.reservas_confirmadas, EXCLUDED.pasajeros_no_show, EXCLUDED.ingresos_usd,
                   EXCLUDED.retraso_atipico, EXCLUDED.clima_sin_dato, EXCLUDED.codigo_vuelo, EXCLUDED.hora_key)
        """, {"lote": lote})
        vuelos_afectados = cur.rowcount

        cur.execute("""CREATE TEMP TABLE stg_reservas (
            id_reserva TEXT, id_operacion TEXT, estado TEXT, fecha_vuelo DATE, fecha_reserva DATE, canal TEXT,
            pasajeros SMALLINT, monto NUMERIC(12,2), anticipacion INT, pasaporte_invalido BOOLEAN) ON COMMIT DROP""")
        execute_values(cur, "INSERT INTO stg_reservas VALUES %s", [(
            r["id_reserva"], r["id_operacion"], r["estado"], r["fecha_vuelo"], r["fecha_reserva"].date(),
            r["canal"], r["pasajeros"], Decimal(str(r["monto_usd"])),
            max(0, (r["fecha_vuelo"] - r["fecha_reserva"].date()).days), r["pasaporte_invalido"],
        ) for r in reservas], page_size=5000)
        cur.execute("""
            INSERT INTO dw.fact_reservas (id_reserva, id_operacion, estado, fecha_vuelo_key, fecha_reserva_key,
                ruta_key, canal_key, cantidad_reservas, pasajeros, monto_usd, dias_anticipacion,
                pasaporte_invalido, lote_carga)
            SELECT s.id_reserva, s.id_operacion, s.estado, fv.fecha_key, COALESCE(fr.fecha_key, 0),
                   v.ruta_key, COALESCE(c.canal_key, 0), 1, s.pasajeros, s.monto, s.anticipacion,
                   s.pasaporte_invalido, %(lote)s
            FROM stg_reservas s
            JOIN dw.fact_vuelos v ON v.id_operacion = s.id_operacion
            JOIN dw.dim_fecha fv ON fv.fecha = s.fecha_vuelo
            LEFT JOIN dw.dim_fecha fr ON fr.fecha = s.fecha_reserva
            LEFT JOIN dw.dim_canal c ON c.canal = s.canal
            ON CONFLICT (id_reserva) DO UPDATE SET
                estado = EXCLUDED.estado, fecha_vuelo_key = EXCLUDED.fecha_vuelo_key,
                fecha_reserva_key = EXCLUDED.fecha_reserva_key, ruta_key = EXCLUDED.ruta_key,
                canal_key = EXCLUDED.canal_key, pasajeros = EXCLUDED.pasajeros, monto_usd = EXCLUDED.monto_usd,
                dias_anticipacion = EXCLUDED.dias_anticipacion, pasaporte_invalido = EXCLUDED.pasaporte_invalido,
                lote_carga = EXCLUDED.lote_carga, actualizado_en = now()
            WHERE (dw.fact_reservas.estado, dw.fact_reservas.canal_key, dw.fact_reservas.pasajeros,
                   dw.fact_reservas.monto_usd, dw.fact_reservas.dias_anticipacion, dw.fact_reservas.pasaporte_invalido)
              IS DISTINCT FROM (EXCLUDED.estado, EXCLUDED.canal_key, EXCLUDED.pasajeros, EXCLUDED.monto_usd,
                   EXCLUDED.dias_anticipacion, EXCLUDED.pasaporte_invalido)
        """, {"lote": lote})
        reservas_afectadas = cur.rowcount
    resultado = {"lote": lote, "vuelos_curated": len(filas), "vuelos_insertados_o_actualizados": vuelos_afectados,
                 "reservas_curated": len(reservas), "reservas_insertadas_o_actualizadas": reservas_afectadas}
    print("Hechos cargados:", resultado)
    return resultado


def validar_cuadre(lote: str) -> list:
    """Cuadre curated vs. DW. Falla (excepción) si cualquier indicador no coincide."""
    datos = leer_curated()
    filas, reservas = _hechos_desde_curated(datos)
    esperado = {
        ("fact_vuelos", "filas"): len(filas),
        ("fact_vuelos", "pasajeros"): sum(f["pasajeros"] for f in filas),
        ("fact_vuelos", "retraso_minutos"): sum(f["retraso"] for f in filas),
        ("fact_vuelos", "vuelos_cancelados"): sum(f["cancelados"] for f in filas),
        ("fact_vuelos", "ingresos_usd"): sum(f["ingresos"] for f in filas),
        ("fact_reservas", "filas"): len(reservas),
        ("fact_reservas", "monto_usd"): sum(Decimal(str(r["monto_usd"])) for r in reservas),
    }
    with conexion() as db, db.cursor() as cur:
        cur.execute("""SELECT COUNT(*), COALESCE(SUM(pasajeros),0), COALESCE(SUM(retraso_minutos),0),
                              COALESCE(SUM(vuelos_cancelados),0), COALESCE(SUM(ingresos_usd),0) FROM dw.fact_vuelos""")
        v = cur.fetchone()
        cur.execute("SELECT COUNT(*), COALESCE(SUM(monto_usd),0) FROM dw.fact_reservas")
        r = cur.fetchone()
        # Ingresos: fact_vuelos debe coincidir con fact_reservas de vuelos operados (cuadre entre hechos)
        cur.execute("""SELECT COALESCE(SUM(fr.monto_usd),0) FROM dw.fact_reservas fr
                       JOIN dw.fact_vuelos fv ON fv.id_operacion = fr.id_operacion WHERE fv.vuelos_operados = 1""")
        ingresos_reservas = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM dw.fact_vuelos WHERE ruta_key = 0 OR aeronave_key = 0")
        huerfanos = cur.fetchone()[0]
        real = {
            ("fact_vuelos", "filas"): v[0], ("fact_vuelos", "pasajeros"): v[1],
            ("fact_vuelos", "retraso_minutos"): v[2], ("fact_vuelos", "vuelos_cancelados"): v[3],
            ("fact_vuelos", "ingresos_usd"): v[4], ("fact_reservas", "filas"): r[0],
            ("fact_reservas", "monto_usd"): r[1],
        }
        resultados = []
        for (tabla, indicador), valor in esperado.items():
            obtenido = real[(tabla, indicador)]
            cuadra = Decimal(str(valor)) == Decimal(str(obtenido))
            resultados.append((lote, tabla, indicador, valor, obtenido, cuadra))
        resultados.append((lote, "fact_vuelos", "ingresos_vs_reservas", v[4], ingresos_reservas,
                           Decimal(str(v[4])) == Decimal(str(ingresos_reservas))))
        resultados.append((lote, "fact_vuelos", "claves_desconocidas", 0, huerfanos, huerfanos == 0))
        execute_values(cur, """INSERT INTO dw.control_cargas
                               (lote_carga, tabla, indicador, valor_curated, valor_dw, cuadra) VALUES %s""", resultados)
    fallidos = [x for x in resultados if not x[5]]
    for x in resultados:
        print(f"{'OK ' if x[5] else 'ERR'} {x[1]}.{x[2]}: curated={x[3]} dw={x[4]}")
    if fallidos:
        raise ValueError(f"Cuadre incorrecto en {len(fallidos)} indicador(es): {fallidos}")
    return [list(map(str, x)) for x in resultados]


def registrar_calidad(reporte: dict) -> int:
    filas = [(reporte["lote_calidad"], r["fuente"], r["regla"], r["descripcion"][:160], r["accion"], r["registros"])
             for r in reporte["reglas"]]
    with conexion() as db, db.cursor() as cur:
        execute_values(cur, """
            INSERT INTO dw.calidad_resultados (lote_calidad, fuente, regla, descripcion, accion, registros)
            VALUES %s ON CONFLICT (lote_calidad, fuente, regla) DO UPDATE SET registros = EXCLUDED.registros""", filas)
    return len(filas)


def refrescar_cubo() -> list:
    with conexion() as db, db.cursor() as cur:
        cur.execute("SELECT vista, filas FROM dw.refrescar_cubo()")
        resultado = cur.fetchall()
    print("Cubo actualizado:", resultado)
    return [list(x) for x in resultado]
