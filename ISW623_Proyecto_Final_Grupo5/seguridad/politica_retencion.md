# Política de retención y respaldo

**Principio:** cada dato se conserva solo el tiempo necesario para su finalidad (Ley 8968, art. 6). La retención se aplica **automáticamente**, mediante reglas del motor, sin depender de tareas manuales. Los datos identificables tienen los plazos más cortos.

## 1. Plazos por zona

| Zona / objeto | Contenido (nivel máximo) | Plazo | Mecanismo automático | Justificación |
|---|---|---|---|---|
| Kafka `vuelos.eventos` | Eventos de vuelo (Interno) | **7 días** | `retention.ms = 604800000` en el tópico (`streaming/productor.py`) | Permite volver a consumir una semana si NiFi falla; después el dato ya está en raw |
| MinIO `raw/` | Copia fiel de las fuentes, **con datos personales** (Restringido) | **30 días** | Regla ILM `expire-days 30` en el bucket `raw` | Permite reprocesar un mes completo con reglas nuevas. Es el único lugar del lago con datos identificables, por eso tiene el plazo más corto |
| MinIO `curated/` versión vigente | Parquet seudonimizado (Confidencial) | **Mientras exista la finalidad analítica** (revisión anual) | Sin expiración. El bucket tiene versionado | Fuente de verdad del DW; permite reconstruirlo desde cero |
| MinIO `curated/` versiones anteriores | Versiones reemplazadas por el ETL idempotente | **30 días** | Regla ILM `noncurrent-expire-days 30` | Permite revertir una carga defectuosa sin acumular copias |
| MinIO `curated/reportes/` | Informes de calidad por ejecución | **365 días** | Regla ILM con prefijo `reportes/`, `expire-days 365` | Trazabilidad anual de la calidad de los datos |
| MinIO `rejected/` | Registros rechazados y sus motivos, sin pasajeros (Interno) | **60 días** | Regla ILM `expire-days 60` en el bucket `rejected` | Tiempo para corregir en la fuente y auditar |
| DW `dw.fact_*`, `dw.dim_*` | Hechos y dimensiones (Interno) | **5 años** (revisión anual) | Purga manual por `fecha_key` cuando corresponda | Análisis de tendencias multianuales |
| DW `dw.control_cargas`, `dw.calidad_resultados` | Auditoría del ETL | **2 años** | Purga manual | Auditoría de cuadre y de calidad |
| Respaldos (`seguridad/respaldos/archivos/`) | Volcados de DW, OLTP y MongoDB (Restringido) | **30 días** (`RETENCION_DIAS`) | `respaldo.sh` borra al final de cada respaldo las carpetas con más de N días (`find -mtime +N`) | Recuperación ante desastre de un mes, sin conservar indefinidamente copias con datos personales |
| Metadatos de Airflow (logs de tareas) | Registros técnicos | 30 días | `airflow db clean` (recomendado, mensual) | Operación |

Las reglas ILM se crean en `init/minio/configurar_minio.sh` y se pueden verificar así:

```bash
docker exec aerolinea-minio sh -c 'mc alias set lago http://localhost:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null && for b in raw curated rejected; do mc ilm rule ls lago/$b; done'
```

## 2. Respaldo y restauración

| Aspecto | Definición |
|---|---|
| Qué se respalda | `aerolinea_dw` (data warehouse), `aerolinea_oltp` (fuente relacional) y la base `aerolinea` de MongoDB (reservas) |
| Herramientas | `pg_dump -Fc` (formato custom, comprimido) y `mongodump --gzip --archive` |
| Usuarios | `usr_respaldo` en PostgreSQL (rol `pg_read_all_data`, **solo lectura**) y en MongoDB (roles `backup` y `restore`) |
| Consistencia | El volcado del DW usa una instantánea exportada (`pg_export_snapshot`). En esa misma instantánea se calcula la **huella** de cada tabla (cantidad de filas + md5 del contenido), así que el respaldo es coherente aunque el DAG esté cargando |
| Integridad | `SHA256SUMS` de cada archivo y un `manifiesto.json` con fecha, instantánea y hashes |
| Restauración | Verifica `sha256sum -c` y **aborta si algún archivo cambió**. Restaura en bases nuevas (`aerolinea_dw_restaurada`, `aerolinea_restaurada`) sin tocar las productivas y compara la huella de las 10 tablas y la cantidad de documentos |
| Frecuencia recomendada | Diaria (completa) para el DW y MongoDB. El RPO de raw es menor porque NiFi reingesta desde las fuentes |
| Objetivos | **RPO** 24 h; **RTO** menor a 5 min. Medido con el volumen del proyecto: respaldo en 2.6 s y restauración verificada (checksum + huellas) en 3.1 s |
| Ubicación | Volumen local del host, excluido de Git. En producción se copiaría a un segundo sitio (otro bucket con *object lock*) |

Comandos:

```bash
docker compose --profile respaldo run --rm respaldo respaldar
docker compose --profile respaldo run --rm respaldo restaurar          # el más reciente
docker compose --profile respaldo run --rm respaldo restaurar 20261204_040327
docker compose --profile respaldo run --rm respaldo purgar             # aplica solo la retención
```

Los resultados de la prueba están en [`resultados_respaldos.md`](resultados_respaldos.md).

## 3. Supresión a solicitud del titular (Ley 8968, art. 7)

1. Se elimina o anonimiza la reserva en la fuente (MongoDB).
2. La siguiente instantánea de NiFi (cada 30 minutos) ya no la incluye. Como cada instantánea es completa, `calidad.py` reconstruye `curated/reservas` **solo con la última**, así que el seudónimo desaparece de curated en la siguiente ejecución del DAG. La versión anterior del Parquet caduca en 30 días (regla de versiones no vigentes).
3. En el DW, `dw.fact_reservas` no contiene ningún dato personal ni seudónimo (solo canal, fechas, monto y cantidad de pasajeros), así que el hecho se conserva como estadística anónima. El rol del ETL no tiene `DELETE` sobre los hechos, por diseño de mínimo privilegio.
4. Las copias en `raw/` caducan como máximo en 30 días y las de los respaldos en 30 días.
