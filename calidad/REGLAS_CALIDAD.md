# Reglas de calidad: zona raw → curated / rejected

Implementación: `calidad/calidad.py` (diccionario `REGLAS`). Lo ejecuta la tarea `procesar_calidad` del DAG `aerolinea_pipeline` cada 15 minutos.

## 1. Flujo

```
raw/ (MinIO, tal como llega de NiFi)
   │  procesar(lote)
   ├─► curated/<entidad>/anio=AAAA/mes=MM/<entidad>.parquet   (Parquet + snappy, particionado Hive)
   ├─► curated/catalogos/<entidad>/<entidad>.parquet          (aeropuertos, rutas, aeronaves)
   ├─► rejected/<entidad>/rechazados.jsonl                    (registro + reglas + motivos)
   └─► curated/reportes/calidad_<lote>.json y calidad_ultimo.json
                    │
                    └─► dw.calidad_resultados (tarea registrar_calidad) → tabla de calidad del dashboard
```

Hay tres **acciones** posibles:

- **Corregir:** el registro se arregla y pasa a curated.
- **Rechazar:** el registro va a `rejected/` con sus motivos y no llega al DW.
- **Marcar:** el registro pasa a curated con una bandera que el DW conserva (`retraso_atipico`, `clima_sin_dato`, `pasaporte_invalido`).

## 2. Catálogo de reglas (26)

Columnas de la tabla:

- **Inyectadas:** anomalías que el generador sembró a propósito en el histórico (enero–abril 2026), según `fuentes/generador/resumen_generacion.json`.
- **Detectadas:** resultado de la ejecución `airflow_20261204T041120`, que también incluye los datos en vivo del simulador (mayo de 2026 en adelante).

| Regla | Fuente | Acción | Descripción | Inyectadas | Detectadas |
|---|---|---|---|---:|---:|
| V01 | vuelos (PostgreSQL) | corregir | Versiones repetidas de un vuelo por la extracción incremental: se conserva la más reciente por `actualizado_en` | — (propio del CDC) | 30 |
| V02 | vuelos | corregir | `codigo_vuelo` con espacios o minúsculas: TRIM + MAYÚSCULAS | 27 | 27 |
| V03 | vuelos | corregir | `estado` con formato inconsistente: se normaliza a OPERADO / CANCELADO / PROGRAMADO | 25 | 25 |
| V04 | vuelos | **rechazar** | Campo obligatorio nulo (fecha, hora, ruta, aeronave o pasajeros) | 5 | 5 |
| V05 | vuelos | **rechazar** | Pasajeros negativos | 7 | 7 |
| V06 | vuelos | **rechazar** | Pasajeros superan la capacidad de la aeronave asignada | 10 | 10 |
| V07 | vuelos | **rechazar** | Ruta o aeronave inexistente en los catálogos | 0 | 0 |
| V08 | vuelos | **rechazar** (pendiente) | Vuelo sin evento de cierre (despegue o cancelación). Se reevalúa en cada ejecución | 8 | 10 ¹ |
| V09 | vuelos | corregir | Estado de la fuente desactualizado frente a los eventos en tiempo real: se toma el del evento de cierre | 0 | 0 |
| V10 | vuelos | corregir | Retraso negativo (salida adelantada): se registra como 0 min | — (natural) | 122 |
| V11 | vuelos | marcar | Retraso atípico (más de 120 min): `retraso_atipico = true` | — (natural) | 28 |
| V12 | vuelos | marcar | Sin reporte meteorológico del origen ese día: clima *Sin dato* y `clima_sin_dato = true` | 3 días faltantes | 16 ² |
| E01 | eventos (Kafka) | corregir | Evento duplicado (mismo `id_evento`, entrega al-menos-una-vez): se deduplica | 232 | 247 ³ |
| E02 | eventos | corregir | `ts_evento` en formato alterno (`dd/mm/aaaa` o con espacio): se normaliza a ISO-8601 | 46 | 46 |
| E03 | eventos | **rechazar** | `ts_evento` ilegible o campo obligatorio faltante | 0 | 0 |
| E04 | eventos | **rechazar** | Evento de un vuelo inexistente en la fuente relacional | 30 | 30 |
| R01 | reservas (MongoDB) | corregir | Reserva duplicada (mismo `id_reserva`): se conserva la más reciente | 40 | 40 |
| R02 | reservas | corregir | `canal` con formato inconsistente: minúsculas y sin espacios | 121 | 121 |
| R03 | reservas | **rechazar** | Monto negativo | 121 | 122 ⁴ |
| R04 | reservas | **rechazar** | Reserva de un vuelo inexistente (huérfana) | 25 | 25 |
| R05 | reservas | **rechazar** | Estado fuera de dominio o sin pasajeros | 0 | 0 |
| R06 | reservas | marcar | Pasaporte con formato inválido: `pasaporte_invalido = true` | 176 | 176 |
| M01 | meteorología (CSV) | corregir | `condicion` con mayúsculas o espacios inconsistentes: se normaliza | 40 | 41 ⁵ |
| M02 | meteorología | corregir | Fila duplicada (misma fecha y aeropuerto): se deduplica | 8 | 8 |
| M03 | meteorología | **rechazar** | Precipitación negativa | 6 | 6 |
| M04 | meteorología | **rechazar** | Condición fuera de dominio, fecha inválida o aeropuerto inexistente | 0 | 0 |

Las reglas con 0 detecciones (V07, V09, E03, R05, M04) son **defensivas**: protegen el DW de errores que estos datos no contienen pero que una fuente real sí podría traer.

**Notas sobre las diferencias:**

1. **V08:** los 8 vuelos históricos sin cierre más 2 vuelos del simulador que estaban en curso al ejecutar. Cuando llegue su evento de cierre, la siguiente ejecución los aprobará.
2. **V12:** los 3 días sin reporte afectan a todos los vuelos que salen de ese aeropuerto ese día. Además se suman los días cuyo reporte fue rechazado por M03.
3. **E01:** los 232 duplicados del histórico más el 3 % de duplicados que el simulador publica en vivo.
4. **R03:** una de las 25 reservas huérfanas se copió de una reserva con monto negativo, así que viola R03 y R04 a la vez. Hay 122 montos negativos en el archivo fuente.
5. **M01:** una de las 8 filas duplicadas (M02) copió una fila con la condición mal escrita.

## 3. Propiedades del proceso

| Propiedad | Cómo se garantiza | Evidencia |
|---|---|---|
| **Idempotencia** | Curated es una fusión **determinista por clave** de lo que ya estaba en curated con lo que hay en raw (gana la versión más reciente por `actualizado_en`). Las filas se ordenan antes de escribir y cada partición se **reescribe completa**; las particiones obsoletas se borran. Las reservas se reconstruyen con la última instantánea completa de MongoDB | Dos ejecuciones seguidas con la misma entrada produjeron el mismo md5 de los ETag de todos los objetos de curated y rejected |
| **Historia** | Como la fusión parte de curated, los vuelos, eventos y clima se conservan aunque raw caduque a los 30 días | Política de retención |
| **Trazabilidad** | Cada rechazo guarda `reglas`, `motivos` y el registro original (las reservas sin el arreglo de pasajeros) | `rejected/<entidad>/rechazados.jsonl` |
| **Reporte** | JSON por lote: archivos y registros leídos por fuente, registros en curated, rechazados y conteo por regla | `curated/reportes/`; también `dw.calidad_resultados` y la vista `bi.calidad_ultima_ejecucion` |
| **Cuadre con el DW** | La tarea `validar_cuadre` compara 9 indicadores de curated contra el DW (filas, pasajeros, retraso, cancelados, ingresos, reservas, montos, ingresos contra reservas y claves desconocidas). Si alguno no cuadra, la tarea **falla** y el cubo no se refresca | `dw.control_cargas` |
| **Protección de datos** | Las reservas se seudonimizan: el pasaporte pasa por HMAC-SHA256 con una sal secreta, y se eliminan nombre, correo, teléfono y fecha de nacimiento | `seguridad/clasificacion_datos.md` |

## 4. Ejecutar a mano

```bash
docker compose exec airflow python -m calidad.calidad          # procesa raw → curated/rejected
docker compose exec airflow airflow dags trigger aerolinea_pipeline
```
