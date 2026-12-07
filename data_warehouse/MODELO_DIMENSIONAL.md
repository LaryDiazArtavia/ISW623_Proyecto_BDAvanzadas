# Modelo dimensional — Data warehouse de la Aerolínea Regional

- **Base de datos:** `aerolinea_dw`
- **Esquema físico:** `dw`
- **Capa semántica para BI:** esquema `bi`
- **DDL:** `data_warehouse/sql/01_esquema_estrella.sql`
- **Cubo:** `02_cubo_olap.sql`
- **Consultas OLAP:** `03_consultas_olap.sql`
- **Carga:** `data_warehouse/carga_dw.py`, ejecutada por el DAG de Airflow

## 1. Proceso de negocio y grano

El modelo es una **constelación** de dos estrellas que comparten dimensiones conformadas.

| Hecho | Proceso | Grano (una fila por…) | Clave natural (dimensión degenerada) |
|---|---|---|---|
| `dw.fact_vuelos` | Operación de vuelos | **operación de vuelo**: un vuelo programado en una fecha | `id_operacion` (`OP-AAAAMMDD-NNN`), más `codigo_vuelo` |
| `dw.fact_reservas` | Venta de reservas | **reserva** | `id_reserva`, más `id_operacion` para enlazar con el vuelo |

## 2. Diagrama

```mermaid
erDiagram
    dim_fecha ||--o{ fact_vuelos : "fecha_key"
    dim_hora ||--o{ fact_vuelos : "hora_key"
    dim_ruta ||--o{ fact_vuelos : "ruta_key"
    dim_aeronave ||--o{ fact_vuelos : "aeronave_key"
    dim_clima ||--o{ fact_vuelos : "clima_origen_key (rol)"
    dim_clima ||--o{ fact_vuelos : "clima_destino_key (rol)"
    dim_fecha ||--o{ fact_reservas : "fecha_vuelo_key (rol)"
    dim_fecha ||--o{ fact_reservas : "fecha_reserva_key (rol)"
    dim_ruta ||--o{ fact_reservas : "ruta_key"
    dim_canal ||--o{ fact_reservas : "canal_key"
    fact_vuelos {
        bigint vuelo_key PK
        varchar id_operacion UK "degenerada"
        int cantidad_vuelos "aditiva"
        int vuelos_operados "aditiva"
        int vuelos_cancelados "aditiva"
        int vuelos_puntuales "aditiva"
        int pasajeros "aditiva"
        int asientos_ofertados "aditiva"
        int retraso_minutos "aditiva"
        numeric ingresos_usd "aditiva"
    }
    fact_reservas {
        bigint reserva_key PK
        varchar id_reserva UK "degenerada"
        int cantidad_reservas "aditiva"
        int pasajeros "aditiva"
        numeric monto_usd "aditiva"
        int dias_anticipacion "aditiva"
    }
```

El informe técnico incluye el diagrama completo con todos los atributos (`informes/img/modelo_dimensional.svg`).

## 3. Matriz de bus (dimensiones conformadas)

| Dimensión | fact_vuelos | fact_reservas | Clave sustituta | Miembro desconocido |
|---|:---:|:---:|---|---|
| `dim_fecha` | ✔ fecha del vuelo | ✔ dos roles: fecha del vuelo y fecha de compra | `fecha_key` AAAAMMDD (clave inteligente, práctica estándar de Kimball para el tiempo) | — (calendario precargado 2025–2027; `poblar_fechas` lo extiende si llega una fecha fuera de rango) |
| `dim_hora` | ✔ hora programada de salida | | `hora_key` 0–23 | — |
| `dim_ruta` | ✔ | ✔ | `ruta_key` IDENTITY | 0 = *Desconocida* |
| `dim_aeronave` | ✔ | | `aeronave_key` IDENTITY | 0 = *Desconocida* |
| `dim_clima` | ✔ dos roles: origen y destino | | `clima_key` IDENTITY | 0 = *Sin dato* (regla V12) |
| `dim_canal` | | ✔ | `canal_key` IDENTITY | 0 = *Desconocido* |

Las claves sustitutas son **independientes** de las claves naturales de la fuente (`codigo_ruta`, `matricula`, `condicion`, `canal`), que se conservan como atributo `UNIQUE` para resolver el *lookup* en la carga. Ninguna clave foránea de los hechos admite nulos: los valores ausentes apuntan al miembro 0.

## 4. Dimensiones y jerarquías

| Dimensión | Atributos principales | Jerarquías para *drill-down* | Tipo de SCD |
|---|---|---|---|
| `dim_fecha` | fecha, día de la semana, fin de semana, feriado (con nombre), Semana Santa, temporada (seca/lluviosa) | año → trimestre → mes → día; año → semana ISO | Estática |
| `dim_hora` | hora, franja (Madrugada, Mañana, Tarde, Noche) | franja → hora | Estática |
| `dim_ruta` | nombre (`SJO → LIR`), origen y destino (IATA, ciudad, región), distancia, tarifa base | región de origen → ruta | **Tipo 1** (sobrescribe) |
| `dim_aeronave` | matrícula, modelo, categoría, capacidad, año de fabricación | categoría → modelo → matrícula | **Tipo 1** |
| `dim_clima` | condición, severidad 0–4, es_adverso | adverso → condición | Estática |
| `dim_canal` | canal, nombre, tipo (Directo/Intermediario) | tipo → canal | Estática |

**SCD tipo 1:** el análisis se hace con los atributos vigentes. Un cambio de tarifa base o de capacidad no debe partir la historia de la ruta o de la aeronave. La capacidad que se usa en las medidas **sí** es la histórica, porque `asientos_ofertados` se guarda en el hecho al momento del vuelo.

## 5. Medidas y aditividad

Todas las medidas almacenadas son **totalmente aditivas** (conteos y sumas). Los indicadores derivados se calculan siempre como **cociente de sumas después de agregar**, nunca como promedio de promedios. Así se obtiene el mismo resultado en cualquier nivel del cubo.

| Medida | Hecho | Definición |
|---|---|---|
| `cantidad_vuelos` | vuelos | 1 por fila |
| `vuelos_operados` / `vuelos_cancelados` | vuelos | 1/0 según el evento de cierre |
| `vuelos_puntuales` / `vuelos_retrasados` | vuelos | Retraso de salida ≤ 15 min / > 15 min (solo operados) |
| `pasajeros`, `asientos_ofertados` | vuelos | Asientos = capacidad de la aeronave; 0 si se canceló |
| `retraso_minutos` | vuelos | Despegue real − salida programada, con mínimo 0 (regla V10) |
| `reservas_confirmadas`, `pasajeros_no_show` | vuelos | Agregados de las reservas del vuelo |
| `ingresos_usd` | vuelos | Suma de montos de reservas no canceladas; 0 si el vuelo se canceló (reembolso) |
| `cantidad_reservas`, `pasajeros`, `monto_usd` | reservas | Por reserva |
| `dias_anticipacion` | reservas | Fecha del vuelo − fecha de compra (sumable; el promedio es `SUM/SUM(cantidad_reservas)`) |

| Indicador (no aditivo) | Fórmula a partir de medidas aditivas |
|---|---|
| Ocupación | `SUM(pasajeros) / SUM(asientos_ofertados)` |
| Puntualidad | `SUM(vuelos_puntuales) / SUM(vuelos_operados)` |
| Retraso promedio | `SUM(retraso_minutos) / SUM(vuelos_operados)` |
| Tasa de cancelación | `SUM(vuelos_cancelados) / SUM(cantidad_vuelos)` |
| Tarifa por pasajero | `SUM(monto_usd) / SUM(pasajeros)` |

**Banderas de calidad** (no son medidas): `retraso_atipico` (V11), `clima_sin_dato` (V12) y `pasaporte_invalido` (R06). Permiten filtrar o explicar sin perder filas.

## 6. Carga idempotente y validada

Las tareas del DAG que cargan el DW son `cargar_dimensiones` → `cargar_hechos` → `validar_cuadre` → `refrescar_cubo`. Funcionan así:

1. **Dimensiones:** `INSERT … ON CONFLICT (clave_natural) DO UPDATE … WHERE (atributos) IS DISTINCT FROM EXCLUDED`. Solo se escribe si algo cambió, así que una recarga sin cambios no modifica ninguna fila.
2. **Hechos:** se leen de curated (Parquet), se resuelven las claves sustitutas en una tabla temporal y se hace un *upsert* por la clave natural (`id_operacion` / `id_reserva`) con la misma condición `IS DISTINCT FROM`. Reejecutar un lote no duplica ni cambia nada.
3. **Integridad referencial:** `fact_reservas` solo carga reservas cuyo vuelo ya está en `fact_vuelos`. Las reservas de vuelos rechazados por calidad no entran.
4. **Cuadre contra curated** (`validar_cuadre`): para cada lote compara 9 indicadores y los guarda en `dw.control_cargas`:
   - filas, pasajeros, minutos de retraso, cancelaciones e ingresos de vuelos;
   - filas y monto de reservas;
   - ingresos de vuelos contra reservas;
   - claves desconocidas.

   Si alguno no cuadra, la tarea **falla** (`retries=0`) y el cubo no se refresca con datos inconsistentes.
5. **Cubo:** `dw.refrescar_cubo()` (`SECURITY DEFINER`) hace `REFRESH MATERIALIZED VIEW CONCURRENTLY` sin bloquear a Metabase.

Último cuadre verificado:

| Indicador | Curated | DW | Cuadra |
|---|---:|---:|:---:|
| Filas de vuelos | 1 725 | 1 725 | ✔ |
| Pasajeros | 53 599 | 53 599 | ✔ |
| Minutos de retraso | 35 076 | 35 076 | ✔ |
| Vuelos cancelados | 24 | 24 | ✔ |
| Ingresos (USD) | 5 145 062.05 | 5 145 062.05 | ✔ |
| Filas de reservas | 31 096 | 31 096 | ✔ |
| Monto de reservas (USD) | 5 147 235.60 | 5 147 235.60 | ✔ |
| Ingresos de vuelos contra reservas | 5 145 062.05 | 5 145 062.05 | ✔ |
| Claves desconocidas | 0 | 0 | ✔ |

## 7. OLAP

| Objeto | Tipo | Contenido |
|---|---|---|
| `dw.mv_cubo_vuelos` | Vista materializada | `GROUP BY CUBE (anio_mes, ruta, clima de origen, franja)`. Las 16 combinaciones de agregación se guardan en una sola vista. `nivel_agregacion = GROUPING(...)` identifica cada subtotal; los niveles agregados se etiquetan `'TOTAL'`. Tiene índice único para el refresco concurrente |
| `dw.mv_resumen_mensual_ruta` | Vista materializada | Resumen mes × ruta para tableros rápidos |
| Q1 (`03_consultas_olap.sql`) | ROLLUP | año → trimestre → mes (*drill-down* temporal) |
| Q2 | ROLLUP | región de origen → ruta |
| Q3 | CUBE | ruta × clima |
| Q4 | CUBE | franja × fin de semana |
| Q5 | GROUPING SETS | ingresos por canal, por ruta y total |
| Q6 | *Slice/dice* sobre el cubo materializado | Filtro de clima = Tormenta |
| Q7 | Verificación de aditividad | El total del cubo es igual a la suma directa del hecho |
