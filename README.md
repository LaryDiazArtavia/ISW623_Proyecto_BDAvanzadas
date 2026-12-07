# Plataforma de datos — Aerolínea Regional (ISW-623, Grupo 5)

Proyecto final del curso **ISW-623 Bases de Datos Avanzadas**, Universidad Técnica Nacional, Sede San Carlos.

**Integrantes:** Byron Josué Bolaños Zamora · Kristel Yuridia Bravo Rivera · Lary Fabiana Díaz Artavia · Marypaz López Sánchez

La plataforma es completa, reproducible con un solo comando y ayuda a una aerolínea regional costarricense a decidir sobre retrasos, clima, capacidad y canales de venta:

- integra **cuatro fuentes** (PostgreSQL, MongoDB, un archivo CSV y streaming en Kafka);
- las ingiere con **NiFi** a un lago de datos en **MinIO** (raw → curated / rejected);
- aplica **26 reglas de calidad**;
- carga un **data warehouse en estrella** con **Airflow**;
- expone un **cubo OLAP** y un **dashboard en Metabase**.

---

## 1. Arquitectura

![Arquitectura de la plataforma](informes/img/arquitectura.svg)

El modelo dimensional está en [`informes/img/modelo_dimensional.svg`](informes/img/modelo_dimensional.svg) y se describe en [`data_warehouse/MODELO_DIMENSIONAL.md`](data_warehouse/MODELO_DIMENSIONAL.md).

| Capa | Tecnología | Versión |
|---|---|---|
| Fuente relacional y DW | PostgreSQL | 16 |
| Fuente semiestructurada | MongoDB | 7 |
| Streaming | Apache Kafka (KRaft, sin ZooKeeper) | 3.8 |
| Ingesta | Apache NiFi | 2.0.0 |
| Lago de datos | MinIO (S3) | — |
| Orquestación | Apache Airflow (LocalExecutor) | 2.10.2 |
| BI | Metabase | 0.50.26 |
| Procesamiento | Python 3.11 (pyarrow, boto3, psycopg) | — |

## 2. Requisitos

- Docker Engine 24 o superior con Docker Compose v2.
- **8 GB de RAM libres** como mínimo (NiFi, Airflow y Metabase son los más pesados) y unos 6 GB de disco para las imágenes.
- Puertos libres: 3000, 5433, 8088, 8443, 9000, 9001, 9092 y 27018.

## 3. Puesta en marcha desde cero

```bash
git clone <repositorio> && cd ISW623_Proyecto_Final_Grupo5
cp .env.example .env          # opcional: sin .env se usan los mismos valores por defecto
docker compose up -d --build
```

No hay ningún paso manual. Los contenedores `minio-init`, `nifi-init` y `metabase-init` configuran todo de forma automática:

- buckets, políticas y usuarios de MinIO;
- importación del flujo de NiFi y arranque de sus 20 procesadores;
- dashboard de Metabase.

La base de datos y MongoDB se inicializan con sus scripts de `init/`.

### Tiempos medidos (arranque desde cero)

Medición real del 2026-12-03: `docker compose down -v` y luego `docker compose up -d --build`, con volúmenes nuevos. Equipo: Linux, Docker 29.7, imágenes ya descargadas.

| Hito | Tiempo desde el `up` |
|---|---:|
| `up -d --build` devuelve el control; PostgreSQL, MongoDB, Kafka, MinIO, NiFi, Airflow y Metabase en estado *healthy*; `minio-init` y `nifi-init` terminados (exit 0) | **51 s** |
| `metabase-init` terminado: dashboard con 15 tarjetas y 3 filtros creado y verificado | **59 s** |
| Primera ejecución completa del DAG (`success`): raw → curated → DW → cubo, con el cuadre validado | **118 s** |

**Primera vez en un equipo nuevo:** hay que sumar la descarga de las imágenes, unos 2.8 GB (NiFi pesa 1.1 GB). Con 100 Mbps son unos 4 minutos adicionales.

Desde ese momento el simulador agrega un vuelo cada 20 segundos, NiFi lo ingiere de forma incremental y el DAG lo carga cada 15 minutos.

### Verificar que todo funciona

```bash
docker compose ps                                                   # todos "healthy"; los *-init en "exited (0)"
docker compose exec airflow airflow dags list-runs -d aerolinea_pipeline   # ejecuciones en "success"
docker compose --profile pruebas run --rm pruebas-seguridad         # 30/30 pruebas de seguridad
```

### Detener y limpiar

```bash
docker compose down        # conserva los datos (volúmenes)
docker compose down -v     # borra todo para volver a empezar desde cero
```

## 4. Accesos

| Servicio | URL | Usuario | Clave |
|---|---|---|---|
| Metabase (dashboard) | http://localhost:3000 | `admin@aerolinea.local` | `Metabase2026!` |
| Airflow | http://localhost:8088 | `admin` | `admin123` |
| NiFi | https://localhost:8443/nifi (certificado autofirmado) | `admin` | `Admin123456789` |
| Consola de MinIO | http://localhost:9001 | `minioadmin` | `minio123456` |
| PostgreSQL | `localhost:5433` (bases `aerolinea_oltp`, `aerolinea_dw`) | `aerolinea` | `aerolinea123` |
| MongoDB | `localhost:27018` | `admin` | `MongoAdmin2026` |
| Kafka | `localhost:9092` (tópico `vuelos.eventos`) | — | — |

Las claves se pueden cambiar en `.env`. Los **usuarios de servicio** con mínimo privilegio (`usr_nifi`, `usr_airflow`, `usr_metabase`, `usr_analista`, `usr_respaldo`, `nifi-ingesta`, `etl-airflow`, `analista-lago`…) están descritos en `.env.example` y en `seguridad/clasificacion_datos.md`.

En Metabase, el dashboard está en **Colección "Aerolínea Regional" → "Operaciones y decisiones — Aerolínea Regional"**.

## 5. Semilla del grupo y datos

Los datos son **sintéticos y deterministas**. El histórico va del 1 de enero al 30 de abril de 2026:

- 1 644 vuelos;
- 30 782 reservas;
- 725 reportes meteorológicos;
- 7 510 eventos.

Se generan con la semilla del grupo:

```
semilla = (suma de los carnés de los integrantes, como enteros) mod 10 000
```

Semilla actual: **3205** (`SEMILLA_BASE` en `fuentes/generador/modelo.py`). Para recalcularla con los carnés y regenerar el histórico:

```bash
export CARNES_GRUPO="carné1,carné2,carné3,carné4"
docker run --rm -v "$PWD":/p -w /p -e CARNES_GRUPO python:3.11-slim python fuentes/generador/generar_datos.py
docker compose down -v && docker compose up -d --build
```

El generador también **inyecta anomalías con conteos conocidos** (`fuentes/generador/resumen_generacion.json`) para verificar que las reglas de calidad detectan exactamente lo que se sembró.

Después del histórico, el contenedor `productor` **simula la operación en vivo** desde el 1 de mayo de 2026. Cada 20 segundos:

1. publica el clima del día (CSV);
2. programa un vuelo en PostgreSQL;
3. crea sus reservas en MongoDB;
4. emite sus eventos a Kafka (con un 3 % de duplicados);
5. cierra el vuelo.

Gracias a esto, la ingesta incremental y los micro-lotes se pueden ver funcionando durante la demostración.

## 6. Estructura del repositorio y correspondencia con el enunciado

| Requisito | Dónde está | Evidencia o documento |
|---|---|---|
| Fuentes: PostgreSQL (5 tablas relacionadas), MongoDB, archivo, Kafka | `fuentes/`, `streaming/productor.py` | `fuentes/generador/resumen_generacion.json` |
| Ingesta NiFi a raw (rutas por fuente y fecha, incremental, micro-lotes) | `nifi/flujo_aerolinea.json`, `nifi/construir_flujo.py`, `init/nifi/` | `evidencias/` |
| Calidad: 26 reglas; curated en Parquet particionado; rejected con motivos; reporte; idempotente | `calidad/calidad.py` | [`calidad/REGLAS_CALIDAD.md`](calidad/REGLAS_CALIDAD.md) |
| Modelo estrella, claves sustitutas, grano, carga idempotente validada | `data_warehouse/` | [`data_warehouse/MODELO_DIMENSIONAL.md`](data_warehouse/MODELO_DIMENSIONAL.md) |
| DAG de Airflow (7 tareas: dimensiones, hechos, validación, cubo…) | `airflow/dags/aerolinea_dag.py` | `evidencias/` |
| OLAP: ROLLUP, CUBE, GROUPING SETS, vista materializada | `data_warehouse/sql/02_cubo_olap.sql`, `03_consultas_olap.sql` | Sección 7 de este README |
| Metabase: 15 tarjetas (8 gráficos, 2 tablas y 5 indicadores) y 3 filtros | `dashboard/configurar_metabase.py`, `dashboard/exportacion/` | [`dashboard/hoja_decisiones.md`](dashboard/hoja_decisiones.md) |
| Matriz de selección de SGBD con mediciones propias | `seleccion_sgbd/benchmark/` | [`seleccion_sgbd/matriz_seleccion.md`](seleccion_sgbd/matriz_seleccion.md) |
| Seguridad: roles, enmascarado, clasificación, Ley 8968 | `seguridad/postgresql/`, `seguridad/mongodb/`, `init/minio/` | [`clasificacion_datos.md`](seguridad/clasificacion_datos.md), [`resultados_pruebas_seguridad.md`](seguridad/resultados_pruebas_seguridad.md) |
| Respaldo y restauración con checksum; retención | `seguridad/respaldos/` | [`politica_retencion.md`](seguridad/politica_retencion.md), [`resultados_respaldos.md`](seguridad/resultados_respaldos.md) |
| Informe técnico (PDF) | `informes/Informe_Tecnico_Grupo5.pdf` | Fuente HTML en `informes/fuente/`; diagramas en `informes/img/` |

## 7. Comandos de demostración

```bash
# Ingesta incremental: aparecen archivos nuevos en raw cada 30 s
docker compose exec minio sh -c 'mc alias set l http://localhost:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null; mc ls -r l/raw/postgresql/vuelos/ | tail'

# Lanzar el pipeline a mano y ver el cuadre curated vs DW
docker compose exec airflow airflow dags trigger aerolinea_pipeline
docker compose exec postgres psql -U aerolinea -d aerolinea_dw -c \
  "SELECT indicador, valor_curated, valor_dw, cuadra FROM dw.control_cargas ORDER BY id DESC LIMIT 9"

# Consultas OLAP (ROLLUP, CUBE, GROUPING SETS, slice del cubo, aditividad)
docker compose exec postgres psql -U aerolinea -d aerolinea_dw -f /proyecto/data_warehouse/sql/03_consultas_olap.sql

# Mínimo privilegio y enmascarado (30 pruebas permitido/denegado)
docker compose --profile pruebas run --rm pruebas-seguridad

# Respaldo y restauración verificada con SHA-256
docker compose --profile respaldo run --rm respaldo respaldar
docker compose --profile respaldo run --rm respaldo restaurar

# Mediciones propias para la matriz de SGBD (≈ 1 min)
docker compose --profile benchmark run --rm benchmark
```

## 8. Solución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| `nifi` tarda en quedar `healthy` | NiFi 2 necesita de 1 a 2 minutos para arrancar | Esperar; `docker compose logs -f nifi-init` muestra el avance |
| Error de puerto en uso | Otro servicio local en 5433, 3000… | Liberar el puerto o cambiar el mapeo en `docker-compose.yml` |
| NiFi responde "Invalid SNI" | Un certificado viejo en el volumen `nifi_conf` de una instalación anterior | `docker compose down -v` y volver a levantar |
| El dashboard aparece vacío | El DAG todavía no ha corrido | Esperar la primera ejecución (unos 2 minutos) o lanzarla a mano (sección 7) |
