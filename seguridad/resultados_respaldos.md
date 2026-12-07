# Resultados de la prueba de respaldo y restauración

Fecha: 2026-12-03 (hora de Costa Rica). La plataforma estaba en operación: el simulador insertaba vuelos y reservas, y el DAG de Airflow cargaba el DW cada 15 minutos.

Script: `seguridad/respaldos/respaldo.sh`, ejecutado en el contenedor `respaldo` (imagen `aerolinea-respaldo:1.0`: cliente PostgreSQL 16 con `mongodump`/`mongorestore` de MongoDB 7).

## 1. Respaldo

```text
$ docker compose --profile respaldo run --rm respaldo respaldar
>> Respaldo 20261204_041156
   archivos:
     678K  aerolinea_dw.dump
     41K  aerolinea_oltp.dump
     3338K  mongo_aerolinea.archive.gz
   huellas del DW (tabla|filas|md5):
     dw.dim_fecha|1096|8e3fa5a72e7eccf1925af8259f7c1358
     dw.dim_hora|24|c9080d4062203175eb73ed4ec7951bf3
     dw.dim_ruta|11|ebc4650d58dabe67f4e371c35a872aa2
     dw.dim_aeronave|7|d122fc050c90e4551f7834b2dafc27af
     dw.dim_clima|5|312f33f0b86084d0d5f2ed9a178af267
     dw.dim_canal|5|4740087b6e3675f2b7d9365d1d390e71
     dw.fact_vuelos|1725|780e9b39a9090a8d5eea849eeb349335
     dw.fact_reservas|31096|f4496e5abfa6f9afa40e0bbe68e43fce
     dw.control_cargas|27|7ec3a0103b049a5c74792f6ccc84fcf3
     dw.calidad_resultados|78|9f33b7892261275c16d27a21622ba2cc
   SHA-256:
     d698d0f278cd8e1a1cbd7ecd910b30c4efaeb36a05454fb46b480d415244c61f  aerolinea_dw.dump
     9052ec8e1aa30937b166125e3c9f9a6dc4ce84344aff86c542be4008357855e8  aerolinea_oltp.dump
     70efa4691c7e21f2af3bceec35afe7eb4cbf562c081d07ed8b5bc1efc2fadb81  mongo_aerolinea.archive.gz
     0d974d38bd2c69903dfed962cb8b1c31daaf609f62e2c747271b9cfe54df4b04  huellas_dw.txt
     b3f02b7c350d9c250e908f1c5eacb155d1ec91b0cd960c0dabc0322884ef40b8  mongo_reservas.txt
>> Retención: se eliminan respaldos con más de 30 días
```

Duración: **2.6 s**. Además de los volcados, cada respaldo contiene:

- `SHA256SUMS`
- `manifiesto.json`, con la instantánea `00000015-000002FF-1` y los hashes
- `huellas_dw.txt`: filas y md5 del contenido ordenado de cada tabla, calculados **en la misma instantánea** que usó `pg_dump`
- `mongo_reservas.txt`: 32 585 documentos

## 2. Restauración verificada

```text
$ docker compose --profile respaldo run --rm respaldo restaurar
>> Restauración de 20261204_041156
   1) Verificación de integridad (sha256sum -c)
aerolinea_dw.dump: OK
aerolinea_oltp.dump: OK
mongo_aerolinea.archive.gz: OK
huellas_dw.txt: OK
mongo_reservas.txt: OK
   2) Restauración del DW en aerolinea_dw_restaurada
      tabla|filas|md5 (respaldo)  vs  (restaurada)
      OK  dw.dim_fecha|1096|8e3fa5a72e7eccf1925af8259f7c1358
      OK  dw.dim_hora|24|c9080d4062203175eb73ed4ec7951bf3
      OK  dw.dim_ruta|11|ebc4650d58dabe67f4e371c35a872aa2
      OK  dw.dim_aeronave|7|d122fc050c90e4551f7834b2dafc27af
      OK  dw.dim_clima|5|312f33f0b86084d0d5f2ed9a178af267
      OK  dw.dim_canal|5|4740087b6e3675f2b7d9365d1d390e71
      OK  dw.fact_vuelos|1725|780e9b39a9090a8d5eea849eeb349335
      OK  dw.fact_reservas|31096|f4496e5abfa6f9afa40e0bbe68e43fce
      OK  dw.control_cargas|27|7ec3a0103b049a5c74792f6ccc84fcf3
      OK  dw.calidad_resultados|78|9f33b7892261275c16d27a21622ba2cc
   3) Restauración de MongoDB en aerolinea_restaurada
      OK  reservas: 32585 documentos restaurados = 32585 respaldados
>> Restauración verificada: checksum válido y contenido idéntico al respaldo
```

Duración: **3.1 s** (RTO medido). La restauración se hace en bases **nuevas**, sin tocar las productivas. Las 10 tablas del DW quedaron con la misma cantidad de filas y el mismo md5 de contenido.

## 3. Prueba negativa: respaldo alterado

Se copió un respaldo y se le agregó un byte a `aerolinea_dw.dump`:

```text
$ docker compose --profile respaldo run --rm respaldo restaurar 20990101_000000
>> Restauración de 20990101_000000
   1) Verificación de integridad (sha256sum -c)
aerolinea_dw.dump: FAILED
aerolinea_oltp.dump: OK
mongo_aerolinea.archive.gz: OK
huellas_dw.txt: OK
mongo_reservas.txt: OK
sha256sum: WARNING: 1 computed checksum did NOT match
   CHECKSUM INVÁLIDO: se aborta la restauración
```

El script **no restaura** un archivo cuyo checksum no coincide (sale con código 2).

## 4. Retención

Se simuló un respaldo del 2026-10-01, con más de 30 días de antigüedad:

```text
$ docker compose --profile respaldo run --rm respaldo purgar
>> Retención: se eliminan respaldos con más de 30 días
   eliminado: /respaldos/20261001_020000
```

Los respaldos recientes se conservaron.

## 5. Mínimo privilegio en el respaldo

- El respaldo usa `usr_respaldo`, que tiene `pg_read_all_data` en PostgreSQL (solo lectura) y los roles `backup`/`restore` en MongoDB. No usa al superusuario.
- Solo la **restauración** usa el superusuario de PostgreSQL, porque necesita crear la base `aerolinea_dw_restaurada`.
- Los archivos quedan en `seguridad/respaldos/archivos/`, que está excluido de Git porque contiene datos personales de la fuente.
