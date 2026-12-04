"""DAG principal de la plataforma de datos de la Aerolínea Regional.

    esperar_raw -> procesar_calidad -> registrar_calidad
                                    -> cargar_dimensiones -> cargar_hechos -> validar_cuadre -> refrescar_cubo

* Se ejecuta cada 15 minutos (los datos de la operación en vivo llegan continuamente).
* Cada tarea es idempotente: reintentar o re-ejecutar una corrida no duplica ni altera datos.
* ``validar_cuadre`` falla la corrida si el DW no coincide con curated, y en ese caso el
  cubo NO se refresca (el dashboard sigue mostrando la última versión consistente).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.sensors.python import PythonSensor

PREFIJOS_RAW = ["postgresql/vuelos/", "postgresql/rutas/", "postgresql/aeronaves/", "postgresql/aeropuertos/",
                "mongodb/reservas/", "meteorologia/", "kafka/"]


def _lote(context) -> str:
    return "airflow_" + context["ts_nodash"]


def raw_disponible() -> bool:
    from calidad.calidad import cliente_s3
    s3 = cliente_s3()
    faltan = [p for p in PREFIJOS_RAW if s3.list_objects_v2(Bucket="raw", Prefix=p, MaxKeys=1).get("KeyCount", 0) == 0]
    if faltan:
        print("Aún no hay datos en raw para:", faltan)
    return not faltan


def t_calidad(**context):
    from calidad.calidad import procesar
    reporte = procesar(_lote(context))
    print({k: reporte[k] for k in ("curated", "rechazados", "totales_curated")})
    return reporte


def t_registrar_calidad(**context):
    from data_warehouse.carga_dw import registrar_calidad
    reporte = context["ti"].xcom_pull(task_ids="procesar_calidad")
    return registrar_calidad(reporte)


def t_dimensiones(**context):
    from data_warehouse.carga_dw import cargar_dimensiones
    return cargar_dimensiones(_lote(context))


def t_hechos(**context):
    from data_warehouse.carga_dw import cargar_hechos
    return cargar_hechos(_lote(context))


def t_cuadre(**context):
    from data_warehouse.carga_dw import validar_cuadre
    return validar_cuadre(_lote(context))


def t_cubo(**context):
    from data_warehouse.carga_dw import refrescar_cubo
    return refrescar_cubo()


with DAG(
    dag_id="aerolinea_pipeline",
    description="raw -> calidad -> curated/rejected -> DW (dimensiones, hechos) -> cuadre -> cubo OLAP",
    start_date=datetime(2026, 1, 1),
    schedule="*/15 * * * *",
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=1), "owner": "grupo5"},
    tags=["ISW623", "aerolinea", "dw"],
    doc_md=__doc__,
) as dag:
    esperar = PythonSensor(task_id="esperar_raw", python_callable=raw_disponible,
                           poke_interval=20, timeout=1800, mode="reschedule")
    calidad = PythonOperator(task_id="procesar_calidad", python_callable=t_calidad)
    registrar = PythonOperator(task_id="registrar_calidad", python_callable=t_registrar_calidad)
    dimensiones = PythonOperator(task_id="cargar_dimensiones", python_callable=t_dimensiones)
    hechos = PythonOperator(task_id="cargar_hechos", python_callable=t_hechos)
    cuadre = PythonOperator(task_id="validar_cuadre", python_callable=t_cuadre, retries=0)
    cubo = PythonOperator(task_id="refrescar_cubo", python_callable=t_cubo)

    esperar >> calidad >> [registrar, dimensiones]
    dimensiones >> hechos >> cuadre >> cubo
