# Matriz de selección de SGBD

## 1. Enfoque

Cada motor del proyecto cumple una **función** distinta, así que no tiene sentido compararlos entre sí (PostgreSQL contra Kafka). Lo que se hizo fue comparar, **para cada función**, el motor elegido contra una alternativa real. Las pruebas usaron los mismos datos sintéticos (semilla del grupo) y el mismo equipo:

| Función en la arquitectura | Motor elegido | Alternativa evaluada |
|---|---|---|
| Fuente relacional (operaciones) y data warehouse | **PostgreSQL 16** | MongoDB 7 |
| Fuente semiestructurada (reservas con pasajeros) | **MongoDB 7** | PostgreSQL 16 con JSONB |
| Eventos en tiempo real | **Apache Kafka 3.8** | Redis 7 Streams |

Las mediciones son propias y reproducibles:

```bash
docker compose --profile benchmark run --rm benchmark
```

El código está en `seleccion_sgbd/benchmark/ejecutar_benchmark.py`. Los resultados completos quedan en `seleccion_sgbd/benchmark/resultados.json` y `resultados.md`. Cada consulta se ejecuta una vez de calentamiento y luego 7 veces; se reporta la **mediana**.

## 2. Criterios y pesos

| Criterio | Peso | Cómo se califica (escala de 1 a 5) |
|---|---:|---|
| Rendimiento medido | 30 % | **Fórmula** sobre las mediciones propias: el mejor obtiene 5 y el otro `5 × mejor / valor` (o `5 × valor / mejor` cuando más es mejor), con mínimo 1. Se promedian las pruebas de la función. |
| Ajuste del modelo de datos e integridad | 25 % | Evidencia medida: registros inválidos rechazados, operaciones nativas que la función necesita (CUBE/ROLLUP, arreglos anidados, relectura de eventos), durabilidad. |
| Integración con la plataforma | 20 % | Si NiFi 2.0, Airflow y Metabase tienen soporte nativo, verificado en el flujo construido. |
| Seguridad | 15 % | Mecanismos de mínimo privilegio y enmascarado disponibles y **probados** (`seguridad/resultados_pruebas_seguridad.md`). |
| Administración y operación | 10 % | Respaldo y restauración verificables (probados) y complejidad de operación. |

## 3. Mediciones propias

Ejecución del 2026-12-03. Datos: 200 000 hechos de vuelo, 30 000 reservas anidadas y 100 000 eventos.

### 3.1 Fuente relacional y DW: PostgreSQL vs MongoDB

| Prueba | PostgreSQL | MongoDB | Puntaje PG | Puntaje Mongo |
|---|---:|---:|---:|---:|
| Carga masiva de 200 000 hechos (ms) | 1 053.1 | 716.9 | 3.40 | 5.00 |
| Agregación ruta × mes, consulta típica del cubo (ms) | **31.9** | 215.8 | 5.00 | 1.00 |
| Join con dimensión + subtotales: CUBE / `$lookup` (ms) | **39.2** | 4 016.4 | 5.00 | 1.00 |
| Filtro por rango de fechas con índice (ms) | **2.7** | 17.4 | 5.00 | 1.00 |
| Espacio en disco, datos + índices (MB) | 20.5 | **10.6** | 2.59 | 5.00 |
| **Promedio de rendimiento** | | | **4.20** | **2.60** |
| Registros inválidos rechazados (de 4: FK inexistente, negativo, sobre capacidad, nulo) | **4** | 0 | criterio de integridad | |

### 3.2 Reservas semiestructuradas: MongoDB vs PostgreSQL JSONB

| Prueba | MongoDB | PG JSONB | Puntaje Mongo | Puntaje JSONB |
|---|---:|---:|---:|---:|
| Carga de 30 000 reservas anidadas (ms) | **326.9** | 378.3 | 5.00 | 4.32 |
| Buscar una reserva por el pasaporte de un pasajero, con índice (ms) | 0.22 | **0.15** | 3.41 | 5.00 |
| Pasajeros por nacionalidad y canal, desanidando el arreglo (ms) | **33.5** | 81.8 | 5.00 | 2.05 |
| Actualizar el asiento de un pasajero dentro del documento (ms) | **0.33** | 2.17 | 5.00 | 1.00 |
| **Promedio de rendimiento** | | | **4.60** | **3.09** |

### 3.3 Eventos en tiempo real: Kafka vs Redis Streams

| Prueba | Kafka | Redis Streams | Puntaje Kafka | Puntaje Redis |
|---|---:|---:|---:|---:|
| Publicación de 100 000 eventos (eventos/s; Kafka con `acks=all` e idempotencia) | **585 082** | 178 096 | 5.00 | 1.52 |
| Consumo de lectura completa (eventos/s)* | 31 352 | **191 249** | 1.00 | 5.00 |
| **Promedio de rendimiento** | | | **3.00** | **3.26** |
| Relectura completa por un segundo grupo de consumidores | 100 000 | 100 000 | ambos la permiten | |
| Durabilidad por defecto | log en disco, retención de 7 días | en memoria (34.9 MB por 100 000 eventos), `appendonly=no` | criterio de modelo | |

\* La medición de Kafka incluye la incorporación del consumidor al grupo y la asignación de particiones, que toman algunos segundos. Redis lee directamente sin grupo.

## 4. Matriz ponderada

### 4.1 Fuente relacional y data warehouse

| Criterio | Peso | PostgreSQL | MongoDB | Evidencia |
|---|---:|---:|---:|---|
| Rendimiento medido | 30 % | 4.20 | 2.60 | Sección 3.1 (fórmula) |
| Modelo e integridad | 25 % | 5 | 2 | PG rechazó 4 de 4 registros inválidos y tiene ROLLUP/CUBE/GROUPING SETS y vistas materializadas nativas; Mongo aceptó los 4 y no tiene CUBE |
| Integración | 20 % | 5 | 4 | Extracción **incremental** nativa en NiFi (`QueryDatabaseTableRecord` con estado); Metabase con filtros de campo sobre SQL. `GetMongo` no guarda estado incremental |
| Seguridad | 15 % | 5 | 4 | Privilegios por columna (tripulantes), funciones `SECURITY DEFINER`, vistas; 16 pruebas aprobadas |
| Administración | 10 % | 4 | 4 | `pg_dump` con instantánea exportada y restauración verificada por huella |
| **Total ponderado** | **100 %** | **4.66** | **3.08** | |

### 4.2 Reservas semiestructuradas

| Criterio | Peso | MongoDB | PG JSONB | Evidencia |
|---|---:|---:|---:|---|
| Rendimiento medido | 30 % | 4.60 | 3.09 | Sección 3.2 (fórmula) |
| Modelo e integridad | 25 % | 5 | 4 | Documento nativo con arreglos anidados, `$unwind` y actualización posicional (6.6 veces más rápida). Con JSONB se reescribe el documento completo |
| Integración | 20 % | 4 | 5 | NiFi `GetMongo` y `mongoimport` funcionan. JSONB reutilizaría el mismo motor del DW |
| Seguridad | 15 % | 4 | 4 | Mongo: vista enmascarada y un rol sin acceso a la colección (probado). PG: vistas, pero los privilegios por columna no alcanzan el interior del JSON |
| Administración | 10 % | 4 | 5 | `mongodump`/`mongorestore` verificados. JSONB implica un motor menos que operar |
| **Total ponderado** | **100 %** | **4.43** | **4.03** | |

### 4.3 Eventos en tiempo real

| Criterio | Peso | Kafka | Redis Streams | Evidencia |
|---|---:|---:|---:|---|
| Rendimiento medido | 30 % | 3.00 | 3.26 | Sección 3.3 (fórmula) |
| Modelo, durabilidad y relectura | 25 % | 5 | 2 | Log persistente con retención de 7 días, particiones y offsets por grupo. Redis guarda en RAM y sin AOF por defecto |
| Integración | 20 % | 5 | 2 | NiFi 2.0 trae `ConsumeKafka` (es el que usa el flujo, en micro-lotes). No trae un procesador para consumir Redis Streams |
| Seguridad | 15 % | 4 | 3 | Kafka admite SASL/SCRAM, ACL por tópico y TLS. Redis admite ACL y TLS |
| Administración | 10 % | 3 | 5 | Kafka en modo KRaft (sin ZooKeeper) es más pesado de operar. Redis es más simple |
| **Total ponderado** | **100 %** | **4.05** | **2.83** | |

## 5. Conclusión

| Función | Elegido | Puntaje | Alternativa | Puntaje | Decisión |
|---|---|---:|---|---:|---|
| Fuente relacional y DW | PostgreSQL | **4.66** | MongoDB | 3.08 | Se confirma PostgreSQL |
| Reservas semiestructuradas | MongoDB | **4.43** | PG JSONB | 4.03 | Se confirma MongoDB |
| Eventos en tiempo real | Kafka | **4.05** | Redis Streams | 2.83 | Se confirma Kafka |

- **PostgreSQL** domina las consultas analíticas del DW: es 6.8 veces más rápido en la agregación del cubo y unas 100 veces más rápido en el join con subtotales. Además impone la integridad que exige un modelo dimensional. MongoDB solo gana en velocidad de carga y en espacio.
- **MongoDB** es mejor para documentos con arreglos de pasajeros: desanidar y actualizar dentro del documento es mucho más rápido. La diferencia con JSONB es moderada (0.40 puntos). Si se quisiera reducir el número de motores, JSONB sería una alternativa viable con un costo medible en esas operaciones.
- **Kafka** no gana en rendimiento bruto de consumo, pero sí en lo que esta función necesita: durabilidad en disco, relectura por varios consumidores, particiones e integración nativa con NiFi. Redis Streams sería adecuado como caché o cola efímera, no como registro de eventos del lago.

## 6. Limitaciones

- Las mediciones se hicieron en un solo equipo con contenedores Docker y un único nodo por motor. No se midió escalabilidad horizontal (réplicas, *sharding*, varios *brokers*).
- Los valores absolutos dependen del hardware. La comparación es válida porque ambos motores de cada función corrieron en el mismo equipo y con los mismos datos.
- Los criterios de integración, seguridad y administración se califican con evidencia verificable del proyecto, pero no son una medición continua como el rendimiento.
