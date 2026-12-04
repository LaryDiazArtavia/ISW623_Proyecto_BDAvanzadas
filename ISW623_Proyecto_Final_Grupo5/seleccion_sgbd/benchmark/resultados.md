# Resultados del benchmark

Ejecutado: 2026-12-04T04:05:47 — parámetros: 200,000 hechos, 30,000 reservas, 100,000 eventos, mediana de 7 repeticiones.


## Fuente relacional y DW

| Prueba | PostgreSQL | MongoDB | Unidad | Mejor |
|---|---|---|---|---|
| Carga masiva de 200,000 hechos | 1053.1 | 716.9 | ms | menor |
| Agregación ruta x mes (consulta típica del cubo) | 31.9 | 215.78 | ms | menor |
| Join con dimensión + subtotales (CUBE / $lookup) | 39.22 | 4016.44 | ms | menor |
| Filtro por rango de fechas (índice) | 2.68 | 17.39 | ms | menor |
| Registros inválidos rechazados por el motor (de 4) | 4 | 0 | registros | mayor |
| Espacio en disco (datos + índices) | 20.5 | 10.6 | MB | menor |

## Reservas semiestructuradas

| Prueba | MongoDB | PostgreSQL JSONB | Unidad | Mejor |
|---|---|---|---|---|
| Carga de 30,000 reservas anidadas | 326.9 | 378.3 | ms | menor |
| Buscar reserva por pasaporte de un pasajero (arreglo anidado) | 0.22 | 0.15 | ms | menor |
| Pasajeros por nacionalidad y canal (unwind de arreglo) | 33.51 | 81.84 | ms | menor |
| Actualizar el asiento de un pasajero dentro del documento | 0.33 | 2.17 | ms | menor |

## Eventos en tiempo real

| Prueba | Kafka | Redis Streams | Unidad | Mejor |
|---|---|---|---|---|
| Publicación de 100,000 eventos (acks=all / pipeline) | 585082 | 178096 | eventos/s | mayor |
| Consumo (lectura completa) | 31352 | 191249 | eventos/s | mayor |
| Relectura completa por un segundo grupo de consumidores | 100000 | 100000 | eventos | mayor |
| Durabilidad por defecto | log en disco, retención 7 días | en memoria (34.9 MB), appendonly=no | texto | cualitativo |
