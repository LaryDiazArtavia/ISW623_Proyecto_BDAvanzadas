# Evidencias de ejecución

Capturas tomadas el 2026-12-03, con la plataforma levantada desde cero (`docker compose down -v && docker compose up -d --build`).

| Archivo | Qué demuestra |
|---|---|
| `01_dashboard_completo.png` | Dashboard de Metabase: 5 indicadores, 8 gráficos y 2 tablas que responden P1–P5, más la tabla de calidad del pipeline |
| `02_dashboard_filtros_ruta_clima_fecha.png` | Los 3 filtros aplicados a la vez (fecha ene–abr 2026, ruta LIO → SJO, clima Lluvia): todas las tarjetas se recalculan (56 vuelos, puntualidad 12.7 %) |
| `03_airflow_dag_grafo.png` | DAG `aerolinea_pipeline` con 7 tareas y dependencias; todas en *success* |
| `04_airflow_dag_ejecuciones.png` | Resumen del DAG: ejecuciones programadas (cada 15 min) y manuales, todas exitosas; 7 tareas |
| `05_nifi_flujo_subgrupos.png` | Flujo de NiFi con un subgrupo por fuente y 20 procesadores en ejecución, ninguno inválido ni detenido |
| `06_nifi_kafka_microlotes.png` | ConsumeKafka → MergeContent (micro-lote) → UpdateAttribute → PutS3Object |
| `07_minio_raw_vuelos.png` | Ingesta incremental en `raw/postgresql/vuelos/fecha_ingesta=AAAA-MM-DD/`: una carga inicial (438 KB) y luego un archivo pequeño cada 30 s, solo con los cambios |
| `08_minio_curated_particiones.png` | Zona curated en Parquet particionado `anio=/mes=` |

Otras evidencias en texto (salida real de los scripts):

- `seguridad/resultados_pruebas_seguridad.md`: 30/30 pruebas de mínimo privilegio y enmascarado.
- `seguridad/resultados_respaldos.md`: respaldo, restauración verificada por SHA-256 y huellas, prueba negativa y retención.
- `seleccion_sgbd/benchmark/resultados.md`: mediciones propias de la matriz de SGBD.
