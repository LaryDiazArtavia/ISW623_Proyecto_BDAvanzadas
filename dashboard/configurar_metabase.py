"""Configura Metabase desde cero y crea el dashboard de decisiones (idempotente).

1. Completa el asistente inicial (usuario administrador, idioma español).
2. Registra el data warehouse con el usuario de solo lectura ``usr_metabase``, limitado al
   esquema ``bi`` (capa semántica sin datos personales).
3. Crea (o recrea) la colección, las preguntas y el dashboard definidos en este archivo.
4. Exporta la definición resultante de Metabase a ``dashboard/exportacion/``.

Ejecutado por el servicio ``metabase-init`` del docker compose.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import requests

URL = os.environ.get("METABASE_URL", "http://localhost:3000").rstrip("/")
CORREO = os.environ.get("METABASE_ADMIN_CORREO", "admin@aerolinea.local")
CLAVE = os.environ.get("METABASE_ADMIN_CLAVE", "Metabase2026!")
PG_CLAVE = os.environ.get("PG_PW_METABASE", "MetabaseBi2026")
NOMBRE_BD = "Aerolínea Regional - DW"
COLECCION = "Aerolínea Regional"
NOMBRE_DASHBOARD = "Operaciones y decisiones — Aerolínea Regional"
EXPORTACION = Path(__file__).resolve().parent / "exportacion"

s = requests.Session()


def api(metodo, ruta, **kw):
    r = s.request(metodo, f"{URL}/api{ruta}", timeout=120, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{metodo} {ruta}: {r.status_code} {r.text[:400]}")
    return r.json() if r.text else None


def esperar_metabase():
    for i in range(120):
        try:
            if s.get(f"{URL}/api/health", timeout=5).json().get("status") == "ok":
                return
        except Exception:  # noqa: BLE001
            pass
        if i % 10 == 0:
            print("esperando a Metabase...", flush=True)
        time.sleep(3)
    raise RuntimeError("Metabase no respondió")


DETALLES_BD = {
    "host": "postgres", "port": 5432, "dbname": "aerolinea_dw", "user": "usr_metabase", "password": PG_CLAVE,
    "ssl": False, "schema-filters-type": "inclusion", "schema-filters-patterns": "bi",
}


def configurar_inicial():
    props = api("GET", "/session/properties")
    if props.get("has-user-setup"):
        return
    api("POST", "/setup", json={
        "token": props["setup-token"],
        "user": {"first_name": "Grupo", "last_name": "Cinco", "email": CORREO, "password": CLAVE,
                 "site_name": "Aerolínea Regional"},
        "prefs": {"site_name": "Aerolínea Regional", "site_locale": "es", "allow_tracking": False},
    })
    print("asistente inicial completado", flush=True)


def base_de_datos() -> int:
    for bd in api("GET", "/database")["data"]:
        if bd["name"] == NOMBRE_BD:
            return bd["id"]
    bd = api("POST", "/database", json={"engine": "postgres", "name": NOMBRE_BD, "details": DETALLES_BD,
                                         "is_full_sync": True, "auto_run_queries": True})
    print("base de datos registrada (usuario usr_metabase, esquema bi)", flush=True)
    return bd["id"]


def campos(bd: int) -> dict:
    """{(tabla, columna): field_id} del esquema bi, esperando a que termine la sincronización."""
    api("POST", f"/database/{bd}/sync_schema")
    necesarias = {"vuelos", "reservas", "calidad_ultima_ejecucion"}
    for _ in range(90):
        meta = api("GET", f"/database/{bd}/metadata")
        mapa = {(t["name"], f["name"]): f["id"] for t in meta["tables"] for f in t["fields"]}
        if necesarias <= {t["name"] for t in meta["tables"]} and ("vuelos", "fecha") in mapa:
            return mapa
        time.sleep(2)
    raise RuntimeError("Metabase no terminó de sincronizar el esquema bi")


# ---------------------------------------------------------------------------
# Definición del dashboard (fuente de verdad versionada)
# ---------------------------------------------------------------------------
FILTRO_V = "WHERE 1 = 1 [[AND {{fecha}}]] [[AND {{ruta}}]] [[AND {{clima}}]]"
FILTRO_R = "WHERE 1 = 1 [[AND {{fecha}}]] [[AND {{ruta}}]]"

PREGUNTAS = [
    # --- KPI ---
    {"clave": "kpi_vuelos", "nombre": "Vuelos programados", "display": "scalar", "tabla": "vuelos",
     "sql": f"SELECT SUM(cantidad_vuelos) AS vuelos FROM bi.vuelos {FILTRO_V}",
     "viz": {"scalar.field": "vuelos"}, "pos": (0, 0, 5, 3)},
    {"clave": "kpi_puntualidad", "nombre": "Puntualidad (salida ≤ 15 min)", "display": "scalar", "tabla": "vuelos",
     "sql": f"SELECT ROUND(100.0 * SUM(vuelos_puntuales) / NULLIF(SUM(vuelos_operados), 0), 1) AS puntualidad_pct FROM bi.vuelos {FILTRO_V}",
     "viz": {"column_settings": {'["name","puntualidad_pct"]': {"suffix": " %"}}}, "pos": (5, 0, 5, 3)},
    {"clave": "kpi_ocupacion", "nombre": "Ocupación (pasajeros / asientos)", "display": "scalar", "tabla": "vuelos",
     "sql": f"SELECT ROUND(100.0 * SUM(pasajeros) / NULLIF(SUM(asientos_ofertados), 0), 1) AS ocupacion_pct FROM bi.vuelos {FILTRO_V}",
     "viz": {"column_settings": {'["name","ocupacion_pct"]': {"suffix": " %"}}}, "pos": (10, 0, 5, 3)},
    {"clave": "kpi_cancelacion", "nombre": "Cancelación", "display": "scalar", "tabla": "vuelos",
     "sql": f"SELECT ROUND(100.0 * SUM(vuelos_cancelados) / NULLIF(SUM(cantidad_vuelos), 0), 2) AS cancelacion_pct FROM bi.vuelos {FILTRO_V}",
     "viz": {"column_settings": {'["name","cancelacion_pct"]': {"suffix": " %"}}}, "pos": (15, 0, 4, 3)},
    {"clave": "kpi_ingresos", "nombre": "Ingresos (USD)", "display": "scalar", "tabla": "vuelos",
     "sql": f"SELECT SUM(ingresos_usd) AS ingresos_usd FROM bi.vuelos {FILTRO_V}",
     "viz": {"column_settings": {'["name","ingresos_usd"]': {"prefix": "$", "decimals": 0}}}, "pos": (19, 0, 5, 3)},
    # --- P1: retrasos por ruta y horario ---
    {"clave": "ruta_retraso", "nombre": "P1. Retraso promedio y puntualidad por ruta", "display": "combo", "tabla": "vuelos",
     "sql": f"""SELECT ruta,
       ROUND(SUM(retraso_minutos)::numeric / NULLIF(SUM(vuelos_operados), 0), 1) AS retraso_promedio_min,
       ROUND(100.0 * SUM(vuelos_puntuales) / NULLIF(SUM(vuelos_operados), 0), 1) AS puntualidad_pct
FROM bi.vuelos {FILTRO_V}
GROUP BY ruta ORDER BY retraso_promedio_min DESC""",
     "viz": {"graph.dimensions": ["ruta"], "graph.metrics": ["retraso_promedio_min", "puntualidad_pct"],
             "series_settings": {"retraso_promedio_min": {"display": "bar", "title": "Retraso promedio (min)"},
                                 "puntualidad_pct": {"display": "line", "axis": "right", "title": "Puntualidad (%)"}},
             "graph.x_axis.title_text": "Ruta"},
     "pos": (0, 3, 12, 7)},
    {"clave": "hora_retraso", "nombre": "P1. Retraso promedio según la hora de salida programada", "display": "combo", "tabla": "vuelos",
     "sql": f"""SELECT LPAD(hora_salida::text, 2, '0') || ':00' AS hora,
       ROUND(SUM(retraso_minutos)::numeric / NULLIF(SUM(vuelos_operados), 0), 1) AS retraso_promedio_min,
       ROUND(100.0 * SUM(vuelos_puntuales) / NULLIF(SUM(vuelos_operados), 0), 1) AS puntualidad_pct
FROM bi.vuelos {FILTRO_V}
GROUP BY hora_salida ORDER BY hora_salida""",
     "viz": {"graph.dimensions": ["hora"], "graph.metrics": ["retraso_promedio_min", "puntualidad_pct"],
             "series_settings": {"retraso_promedio_min": {"display": "bar", "title": "Retraso promedio (min)"},
                                 "puntualidad_pct": {"display": "line", "axis": "right", "title": "Puntualidad (%)"}},
             "graph.x_axis.title_text": "Hora de salida programada"},
     "pos": (12, 3, 12, 7)},
    # --- P2: clima ---
    {"clave": "clima", "nombre": "P2. Efecto del clima en el aeropuerto de origen", "display": "combo", "tabla": "vuelos",
     "sql": f"""SELECT clima_origen,
       SUM(cantidad_vuelos) AS vuelos,
       ROUND(SUM(retraso_minutos)::numeric / NULLIF(SUM(vuelos_operados), 0), 1) AS retraso_promedio_min,
       ROUND(100.0 * SUM(vuelos_cancelados) / NULLIF(SUM(cantidad_vuelos), 0), 1) AS cancelacion_pct
FROM bi.vuelos {FILTRO_V}
GROUP BY clima_origen
ORDER BY CASE clima_origen WHEN 'Soleado' THEN 1 WHEN 'Nublado' THEN 2 WHEN 'Lluvia' THEN 3 WHEN 'Tormenta' THEN 4 ELSE 5 END""",
     "viz": {"graph.dimensions": ["clima_origen"], "graph.metrics": ["retraso_promedio_min", "cancelacion_pct"],
             "series_settings": {"retraso_promedio_min": {"display": "bar", "title": "Retraso promedio (min)"},
                                 "cancelacion_pct": {"display": "line", "axis": "right", "title": "Cancelación (%)"}},
             "graph.x_axis.title_text": "Clima en el origen"},
     "pos": (0, 10, 10, 7)},
    {"clave": "franja_clima", "nombre": "P2. Puntualidad (%) por franja horaria y clima", "display": "table", "tabla": "vuelos",
     "sql": f"""SELECT franja_horaria AS "Franja horaria",
       ROUND(100.0 * SUM(vuelos_puntuales) FILTER (WHERE clima_origen = 'Soleado')  / NULLIF(SUM(vuelos_operados) FILTER (WHERE clima_origen = 'Soleado'), 0), 1)  AS "Soleado",
       ROUND(100.0 * SUM(vuelos_puntuales) FILTER (WHERE clima_origen = 'Nublado')  / NULLIF(SUM(vuelos_operados) FILTER (WHERE clima_origen = 'Nublado'), 0), 1)  AS "Nublado",
       ROUND(100.0 * SUM(vuelos_puntuales) FILTER (WHERE clima_origen = 'Lluvia')   / NULLIF(SUM(vuelos_operados) FILTER (WHERE clima_origen = 'Lluvia'), 0), 1)   AS "Lluvia",
       ROUND(100.0 * SUM(vuelos_puntuales) FILTER (WHERE clima_origen = 'Tormenta') / NULLIF(SUM(vuelos_operados) FILTER (WHERE clima_origen = 'Tormenta'), 0), 1) AS "Tormenta",
       ROUND(100.0 * SUM(vuelos_puntuales) / NULLIF(SUM(vuelos_operados), 0), 1) AS "Total"
FROM bi.vuelos {FILTRO_V}
GROUP BY franja_horaria
ORDER BY MIN(hora_salida)""",
     "viz": {"table.column_formatting": [{"columns": ["Soleado", "Nublado", "Lluvia", "Tormenta", "Total"],
                                          "type": "range", "colors": ["#ED6E6E", "#FFFFFF", "#84BB4C"],
                                          "min_type": None, "max_type": None, "operator": "=", "highlight_row": False}]},
     "pos": (10, 10, 14, 7)},
    # --- P3: ocupación ---
    {"clave": "ocupacion_ruta", "nombre": "P3. Ocupación por ruta", "display": "row", "tabla": "vuelos",
     "sql": f"""SELECT ruta, ROUND(100.0 * SUM(pasajeros) / NULLIF(SUM(asientos_ofertados), 0), 1) AS ocupacion_pct
FROM bi.vuelos {FILTRO_V}
GROUP BY ruta ORDER BY ocupacion_pct DESC""",
     "viz": {"graph.dimensions": ["ruta"], "graph.metrics": ["ocupacion_pct"], "graph.show_values": True,
             "graph.x_axis.title_text": "Ruta", "graph.y_axis.title_text": "Ocupación (%)"},
     "pos": (0, 17, 12, 7)},
    # --- P4: evolución ---
    {"clave": "evolucion", "nombre": "P4. Evolución semanal: pasajeros e ingresos", "display": "line", "tabla": "vuelos",
     "sql": f"""SELECT DATE_TRUNC('week', fecha)::date AS semana,
       SUM(pasajeros) AS pasajeros, SUM(ingresos_usd) AS ingresos_usd
FROM bi.vuelos {FILTRO_V}
GROUP BY 1 ORDER BY 1""",
     "viz": {"graph.dimensions": ["semana"], "graph.metrics": ["pasajeros", "ingresos_usd"], "graph.x_axis.title_text": "Semana",
             "series_settings": {"ingresos_usd": {"axis": "right", "title": "Ingresos (USD)"},
                                 "pasajeros": {"title": "Pasajeros"}}},
     "pos": (0, 24, 24, 7)},
    {"clave": "ocupacion_dia", "nombre": "P3. Ocupación por día de la semana", "display": "bar", "tabla": "vuelos",
     "sql": f"""SELECT dia_semana, ROUND(100.0 * SUM(pasajeros) / NULLIF(SUM(asientos_ofertados), 0), 1) AS ocupacion_pct
FROM bi.vuelos {FILTRO_V}
GROUP BY dia_semana
ORDER BY ARRAY_POSITION(ARRAY['Lunes','Martes','Miércoles','Jueves','Viernes','Sábado','Domingo']::text[], dia_semana::text)""",
     "viz": {"graph.dimensions": ["dia_semana"], "graph.metrics": ["ocupacion_pct"], "graph.show_values": True,
             "graph.x_axis.title_text": "Día de la semana", "graph.y_axis.title_text": "Ocupación (%)"},
     "pos": (12, 17, 12, 7)},
    # --- P5: canales ---
    {"clave": "canal", "nombre": "P5. Ingresos e ingreso por pasajero según canal de venta", "display": "combo", "tabla": "reservas",
     "sql": f"""SELECT canal, SUM(monto_usd) AS ingresos_usd,
       ROUND(SUM(monto_usd) / NULLIF(SUM(pasajeros), 0), 2) AS ingreso_por_pasajero
FROM bi.reservas {FILTRO_R} AND estado <> 'cancelada'
GROUP BY canal ORDER BY ingresos_usd DESC""",
     "viz": {"graph.dimensions": ["canal"], "graph.metrics": ["ingresos_usd", "ingreso_por_pasajero"], "graph.x_axis.title_text": "Canal de venta",
             "series_settings": {"ingresos_usd": {"display": "bar", "title": "Ingresos (USD)"},
                                 "ingreso_por_pasajero": {"display": "line", "axis": "right", "title": "USD por pasajero"}}},
     "pos": (0, 31, 12, 7)},
    {"clave": "anticipacion", "nombre": "P5. Tarifa por pasajero según anticipación de la compra", "display": "bar", "tabla": "reservas",
     "sql": f"""SELECT rango_anticipacion, SUM(cantidad_reservas) AS reservas,
       ROUND(SUM(monto_usd) / NULLIF(SUM(pasajeros), 0), 2) AS tarifa_por_pasajero
FROM bi.reservas {FILTRO_R} AND estado <> 'cancelada'
GROUP BY rango_anticipacion ORDER BY rango_anticipacion""",
     "viz": {"graph.dimensions": ["rango_anticipacion"], "graph.metrics": ["tarifa_por_pasajero"], "graph.show_values": True,
             "graph.x_axis.title_text": "Anticipación de la compra", "graph.y_axis.title_text": "Tarifa por pasajero (USD)"},
     "pos": (12, 31, 12, 7)},
    # --- Calidad ---
    {"clave": "calidad", "nombre": "Calidad de datos — última ejecución del pipeline", "display": "table", "tabla": None,
     "sql": 'SELECT regla AS "Regla", fuente AS "Fuente", accion AS "Acción", registros AS "Registros", descripcion AS "Descripción" FROM bi.calidad_ultima_ejecucion ORDER BY regla',
     "viz": {}, "pos": (0, 38, 24, 9)},
]

PARAMETROS = [
    {"id": "p_fecha", "name": "Fecha del vuelo", "slug": "fecha", "type": "date/all-options", "sectionId": "date"},
    {"id": "p_ruta", "name": "Ruta", "slug": "ruta", "type": "string/=", "sectionId": "string"},
    {"id": "p_clima", "name": "Clima en el origen", "slug": "clima", "type": "string/=", "sectionId": "string"},
]
COLUMNAS_FILTRO = {
    "vuelos": {"fecha": "fecha", "ruta": "ruta", "clima": "clima_origen"},
    "reservas": {"fecha": "fecha_vuelo", "ruta": "ruta"},
}
WIDGET = {"fecha": "date/all-options", "ruta": "string/=", "clima": "string/="}
ETIQUETA = {"fecha": "Fecha del vuelo", "ruta": "Ruta", "clima": "Clima en el origen"}


def coleccion() -> int:
    for c in api("GET", "/collection"):
        if c.get("name") == COLECCION and not c.get("archived"):
            return c["id"]
    return api("POST", "/collection", json={"name": COLECCION, "color": "#509EE3",
                                             "description": "Dashboard del proyecto ISW-623 (Grupo 5)"})["id"]


def limpiar(col: int):
    """Archiva lo creado en ejecuciones anteriores (idempotencia: siempre queda una sola versión)."""
    items = api("GET", f"/collection/{col}/items")["data"]
    for it in items:
        if it["model"] == "dashboard":
            api("PUT", f"/dashboard/{it['id']}", json={"archived": True})
        elif it["model"] == "card":
            api("PUT", f"/card/{it['id']}", json={"archived": True})


def crear_pregunta(bd, col, mapa, p) -> int:
    etiquetas = {}
    if p["tabla"]:
        for tag, columna in COLUMNAS_FILTRO[p["tabla"]].items():
            etiquetas[tag] = {"id": f"{p['clave']}_{tag}", "name": tag, "display-name": ETIQUETA[tag],
                              "type": "dimension", "dimension": ["field", mapa[(p["tabla"], columna)], None],
                              "widget-type": WIDGET[tag]}
    sql = p["sql"]
    for tag in ("fecha", "ruta", "clima"):
        if tag not in etiquetas:
            sql = sql.replace(f" [[AND {{{{{tag}}}}}]]", "")
    tarjeta = api("POST", "/card", json={
        "name": p["nombre"], "display": p["display"], "collection_id": col,
        "visualization_settings": p["viz"],
        "dataset_query": {"database": bd, "type": "native",
                          "native": {"query": sql, "template-tags": etiquetas}},
    })
    return tarjeta["id"]


def crear_dashboard(bd, col, mapa):
    ids = {p["clave"]: crear_pregunta(bd, col, mapa, p) for p in PREGUNTAS}
    tablero = api("POST", "/dashboard", json={
        "name": NOMBRE_DASHBOARD, "collection_id": col, "parameters": PARAMETROS,
        "description": "Responde las preguntas de decisión P1-P5 del caso. Filtros: fecha, ruta y clima. "
                       "Datos: capa bi del data warehouse (sin datos personales).",
    })
    tarjetas = []
    for i, p in enumerate(PREGUNTAS):
        col_, fila, ancho, alto = p["pos"]
        mapeos = []
        if p["tabla"]:
            for tag in COLUMNAS_FILTRO[p["tabla"]]:
                mapeos.append({"parameter_id": f"p_{tag}", "card_id": ids[p["clave"]],
                               "target": ["dimension", ["template-tag", tag]]})
        tarjetas.append({"id": -(i + 1), "card_id": ids[p["clave"]], "col": col_, "row": fila,
                         "size_x": ancho, "size_y": alto, "parameter_mappings": mapeos,
                         "visualization_settings": {}})
    api("PUT", f"/dashboard/{tablero['id']}", json={"dashcards": tarjetas, "parameters": PARAMETROS})
    return tablero["id"], ids


def exportar(tablero: int, ids: dict):
    EXPORTACION.mkdir(exist_ok=True)
    for viejo in EXPORTACION.glob("*.json"):
        viejo.unlink()
    dueno = Path(__file__).resolve().parent.stat()
    limpio = lambda d: {k: v for k, v in d.items() if k not in ("last-edit-info", "creator", "updated_at", "created_at",
                                                                  "view_count", "last_used_at", "result_metadata")}
    archivos = {"dashboard.json": limpio(api("GET", f"/dashboard/{tablero}"))}
    for clave, cid in ids.items():
        archivos[f"pregunta_{clave}.json"] = limpio(api("GET", f"/card/{cid}"))
    for nombre, contenido in archivos.items():
        ruta = EXPORTACION / nombre
        ruta.write_text(json.dumps(contenido, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        try:
            os.chown(ruta, dueno.st_uid, dueno.st_gid)
        except PermissionError:
            pass
    print(f"exportación guardada en {EXPORTACION} ({len(archivos)} archivos)", flush=True)


def main():
    esperar_metabase()
    configurar_inicial()
    r = s.post(f"{URL}/api/session", json={"username": CORREO, "password": CLAVE}, timeout=30)
    r.raise_for_status()
    s.headers["X-Metabase-Session"] = r.json()["id"]
    bd = base_de_datos()
    mapa = campos(bd)
    col = coleccion()
    limpiar(col)
    tablero, ids = crear_dashboard(bd, col, mapa)
    # Verificación: todas las preguntas deben ejecutarse sin error
    for clave, cid in ids.items():
        res = api("POST", f"/card/{cid}/query")
        if res.get("status") != "completed":
            raise RuntimeError(f"La pregunta {clave} falló: {res.get('error')}")
    exportar(tablero, ids)
    if os.environ.get("METABASE_ENLACE_PUBLICO", "false").lower() == "true":
        # Solo para capturas de evidencia en el entorno local: el tablero contiene únicamente agregados.
        api("PUT", "/setting/enable-public-sharing", json={"value": True})
        uuid = api("POST", f"/dashboard/{tablero}/public_link")["uuid"]
        print(f"enlace público (solo lectura): http://localhost:3000/public/dashboard/{uuid}", flush=True)
    print(f"Dashboard listo: {URL.replace('metabase', 'localhost')}/dashboard/{tablero} "
          f"({len(ids)} preguntas, {len(PARAMETROS)} filtros)", flush=True)


if __name__ == "__main__":
    main()
