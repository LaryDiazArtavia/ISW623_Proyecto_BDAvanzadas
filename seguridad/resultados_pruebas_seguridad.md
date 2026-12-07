# Resultados de las pruebas de seguridad

Ejecutado: 2026-12-04 04:29 — `docker compose --profile pruebas run --rm pruebas-seguridad`

**30 de 30 pruebas con el resultado esperado.**

| Área | Prueba | Esperado | Obtenido | | Detalle |
|---|---|---|---|---|---|
| PostgreSQL | usr_metabase lee la capa semántica bi.vuelos | PERMITIDO | PERMITIDO | ✅ | `(1617,)` |
| PostgreSQL | usr_metabase lee tablas internas dw.fact_vuelos | DENEGADO | DENEGADO | ✅ | `permission denied for schema dw` |
| PostgreSQL | usr_metabase modifica datos (UPDATE dw.dim_ruta) | DENEGADO | DENEGADO | ✅ | `permission denied for schema dw` |
| PostgreSQL | usr_metabase se conecta a la fuente aerolinea_oltp | DENEGADO | DENEGADO | ✅ | `connection failed: connection to server at "172.18.0.6", port 5432 failed: FATAL:  permission denied for datab` |
| PostgreSQL | usr_analista consulta el modelo dimensional (dw.fact_vuelos) | PERMITIDO | PERMITIDO | ✅ | `(1617,)` |
| PostgreSQL | usr_analista borra hechos (DELETE dw.fact_vuelos) | DENEGADO | DENEGADO | ✅ | `permission denied for table fact_vuelos` |
| PostgreSQL | usr_airflow inserta en dimensiones (transacción revertida) | PERMITIDO | PERMITIDO | ✅ | `(9,)` |
| PostgreSQL | usr_airflow borra hechos (DELETE dw.fact_vuelos) | DENEGADO | DENEGADO | ✅ | `permission denied for table fact_vuelos` |
| PostgreSQL | usr_airflow ejecuta DDL (DROP TABLE dw.fact_reservas) | DENEGADO | DENEGADO | ✅ | `must be owner of table fact_reservas` |
| PostgreSQL | usr_airflow refresca el cubo vía dw.refrescar_cubo() | PERMITIDO | PERMITIDO | ✅ | `('mv_cubo_vuelos', 780)` |
| PostgreSQL | usr_airflow lee la fuente aerolinea_oltp | DENEGADO | DENEGADO | ✅ | `connection failed: connection to server at "172.18.0.6", port 5432 failed: FATAL:  permission denied for datab` |
| PostgreSQL | usr_nifi lee operaciones.vuelos (extracción) | PERMITIDO | PERMITIDO | ✅ | `(1680,)` |
| PostgreSQL | usr_nifi modifica la fuente (UPDATE operaciones.vuelos) | DENEGADO | DENEGADO | ✅ | `permission denied for table vuelos` |
| PostgreSQL | usr_nifi lee nombres de tripulantes (columna nombre) | DENEGADO | DENEGADO | ✅ | `permission denied for table tripulantes` |
| PostgreSQL | usr_nifi lee columnas no personales de tripulantes | PERMITIDO | PERMITIDO | ✅ | `('T001', 'Piloto')` |
| PostgreSQL | Vista v_tripulantes_protegida enmascara nombre y licencia | PERMITIDO | PERMITIDO | ✅ | `('E. H.', 'LIC-***-57')` |
| MongoDB | usr_analista consulta la colección reservas (datos en claro) | DENEGADO | DENEGADO | ✅ | `not authorized on aerolinea to execute command { find: "reservas", filter: {}, projection: { _id: 0, id_reserv` |
| MongoDB | usr_analista consulta vista_reservas_protegida (enmascarada) | PERMITIDO | PERMITIDO | ✅ | `nombre=M*** J*** M*** pasaporte=******231 telefono=+506 ****-4639` |
| MongoDB | usr_nifi inserta documentos en reservas | DENEGADO | DENEGADO | ✅ | `not authorized on aerolinea to execute command { insert: "reservas", ordered: true, lsid: { id: UUID("c0a52524` |
| MongoDB | usr_nifi lee reservas (ingesta) | PERMITIDO | PERMITIDO | ✅ | `31391` |
| MongoDB | usr_simulador elimina reservas | DENEGADO | DENEGADO | ✅ | `not authorized on aerolinea to execute command { delete: "reservas", ordered: true, lsid: { id: UUID("04a5da9f` |
| MinIO | nifi-ingesta escribe en raw | PERMITIDO | PERMITIDO | ✅ | `` |
| MinIO | nifi-ingesta lee de raw (solo escribe) | DENEGADO | DENEGADO | ✅ | `An error occurred (AccessDenied) when calling the GetObject operation: Access Denied.` |
| MinIO | nifi-ingesta escribe en curated | DENEGADO | DENEGADO | ✅ | `An error occurred (AccessDenied) when calling the PutObject operation: Access Denied.` |
| MinIO | etl-airflow lee raw y escribe curated | PERMITIDO | PERMITIDO | ✅ | `` |
| MinIO | etl-airflow modifica raw (inmutable para el ETL) | DENEGADO | DENEGADO | ✅ | `An error occurred (AccessDenied) when calling the PutObject operation: Access Denied.` |
| MinIO | analista-lago lee curated | PERMITIDO | PERMITIDO | ✅ | `` |
| MinIO | analista-lago lee raw (contiene datos personales) | DENEGADO | DENEGADO | ✅ | `An error occurred (AccessDenied) when calling the GetObject operation: Access Denied.` |
| Datos personales | curated/reservas no contiene datos personales (seudonimizado) | PERMITIDO | PERMITIDO | ✅ | `columnas=['actualizado_en', 'canal', 'estado', 'fecha_reserva', 'fecha_vuelo', 'id_operacion']... seudónimo=bd50cbd24c92c17cb611` |
| Datos personales | La capa bi (Metabase) no expone columnas personales | PERMITIDO | PERMITIDO | ✅ | `58 columnas revisadas en el esquema bi, ninguna personal` |
