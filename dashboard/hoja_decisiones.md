# Hoja de decisiones — Aerolínea Regional

**Fuente de las cifras:** dashboard *"Operaciones y decisiones — Aerolínea Regional"* (Metabase), que lee la capa `bi` del data warehouse.

**Periodo analizado:** 1 de enero al 30 de abril de 2026, filtro *Fecha del vuelo* del dashboard. Es el histórico generado con la semilla del grupo (3205), así que cualquier integrante puede reproducir las cifras exactas aplicando ese filtro. Los vuelos que el simulador agrega en vivo (de mayo en adelante) quedan fuera.

**Resumen del periodo:** 1 614 vuelos programados, 21 cancelados (1.3 %), 50 673 pasajeros, ocupación del **74.2 %**, puntualidad del **55.0 %** (salida con 15 minutos de retraso o menos), retraso promedio de **20.1 min** e ingresos por **USD 4 977 698**.

## Preguntas de decisión del caso

| # | Pregunta | Gráficos del dashboard que la responden |
|---|---|---|
| P1 | ¿Qué rutas y horarios concentran los retrasos? | *Retraso promedio y puntualidad por ruta*; *Retraso promedio según la hora de salida* |
| P2 | ¿Cómo afecta el clima a los retrasos y cancelaciones? | *Efecto del clima en el origen*; *Puntualidad por franja horaria y clima* |
| P3 | ¿Qué rutas aprovechan bien la capacidad y cuáles no? | *Ocupación por ruta*; *Ocupación por día de la semana* |
| P4 | ¿Cómo evolucionan la demanda y los ingresos? | *Evolución semanal: pasajeros e ingresos* |
| P5 | ¿Qué canales y qué anticipación de compra generan más ingreso? | *Ingresos por canal*; *Tarifa según anticipación* |

---

## Hallazgo 1 — Los retrasos se acumulan durante el día (P1)

| Franja | Vuelos operados | Puntualidad | Retraso promedio |
|---|---:|---:|---:|
| Mañana (06:00–11:59) | 890 | **70.2 %** | 16.7 min |
| Tarde (12:00–17:59) | 638 | **38.9 %** | 23.2 min |
| Noche (18:00) | 65 | **4.6 %** | 36.5 min |

- Las salidas de las 06:00 son puntuales en el 76.8 % de los casos (14.3 min de retraso promedio).
- Desde las 14:00 la puntualidad cae en picada: 45.4 % a las 14:00, 24.6 % a las 15:00, **10.3 % a las 16:00** y **17.7 % a las 17:00**. A las 18:00 el retraso promedio llega a 36.5 min.
- La caída es de **31.3 puntos** entre la mañana y la tarde. Es el patrón típico de un retraso que se arrastra de una rotación a la siguiente con la misma aeronave.

**Acción recomendada:** a partir de las 12:00, ampliar en 15 minutos el tiempo en tierra entre rotaciones y dejar una aeronave de reserva en SJO (un ATR 72) para cubrir la primera salida que acumule más de 30 minutos. La meta es llevar la puntualidad de la tarde a 60 % o más y revisarla cada mes con el filtro de fecha del dashboard.

**Limitación:** los datos son sintéticos y el generador modela de forma explícita la acumulación de retrasos por la tarde. Tampoco se registra la causa de cada retraso (tripulación, mantenimiento, rotación), así que antes de cambiar el itinerario conviene validar con datos reales de rotación por aeronave.

## Hallazgo 2 — El clima explica la mayor parte de las cancelaciones, sobre todo en el Caribe (P2)

| Clima en el origen | Vuelos | Retraso promedio | Puntualidad | Cancelación |
|---|---:|---:|---:|---:|
| Soleado | 873 | 13.3 min | 70.5 % | 0.3 % |
| Nublado | 438 | 18.6 min | 51.7 % | 1.1 % |
| Lluvia | 219 | **39.9 min** | 13.6 % | 2.7 % |
| Tormenta | 68 | **60.9 min** | **1.6 %** | **10.3 %** |

- Con tormenta, un vuelo tiene **34 veces más probabilidad** de cancelarse que con sol (10.3 % frente a 0.3 %), y su retraso promedio es 4.6 veces mayor.
- La ruta **LIO → SJO** (salida desde Limón, en el Caribe) es la menos puntual de la red: **35.2 %**, con 27.6 min de retraso promedio y la cancelación más alta (2.7 %).

**Acción recomendada:**
1. Usar el pronóstico de Limón en la planificación del día anterior. Cuando se pronostique lluvia o tormenta, adelantar la salida RA204 de la tarde a la ventana de la mañana, que es la más puntual.
2. Avisar automáticamente a los pasajeros cuando el pronóstico sea de tormenta, para reducir la atención en el mostrador y los reembolsos.

**Limitación:** el reporte meteorológico es diario por aeropuerto y no por hora, por lo que no capta tormentas puntuales de la tarde. Además, 16 vuelos quedaron con clima *Sin dato* (regla V12), porque faltó el reporte de ese día o fue rechazado por calidad (regla M03).

## Hallazgo 3 — La capacidad está mal distribuida entre rutas y días (P3)

| Ruta | Ocupación | Asientos vacíos en el periodo |
|---|---:|---:|
| SJO → LIR | **84.1 %** | 2 712 |
| LIR → SJO | 81.4 % | 3 197 |
| SJO → LIO | 64.9 % | 3 793 |
| LIO → SJO | **60.6 %** | **4 538** |
| TMU → SJO | 57.7 % | 532 |

- Las dos rutas de Limón suman **8 331 asientos vacíos**, la mayor pérdida de capacidad de la red. Mientras tanto, SJO ↔ LIR opera por encima del 81 %, el nivel en que empiezan a perderse ventas por falta de cupo.
- Por día de la semana, la ocupación va de **64.8 % los miércoles** a **82.9 % los viernes** y 82.2 % los domingos. En Semana Santa sube a **89.7 %**, frente al 73.1 % del resto del periodo.

**Acción recomendada:**
1. Reasignar flota: hoy Limón alterna el ATR 42-600 (48 asientos) y el Dash 8-Q400 (78 asientos), y en ambos casos ronda el 60–65 % de ocupación. Dedicar el Q400 solo a SJO ↔ LIR y dejar Limón exclusivamente con el ATR 42-600.
2. Suprimir la frecuencia de los miércoles de la tarde a Limón (RA203 15:45 / RA204 17:30, que hoy opera lunes, miércoles, viernes y domingo). El miércoles es el día de menor ocupación de la red.
3. Abrir frecuencias adicionales SJO ↔ LIR los viernes, los domingos y durante Semana Santa.

La meta es ocupación de 70 % o más en Limón sin bajar de 80 % en Liberia.

**Limitación:** la ocupación no considera la demanda que no se atendió (pasajeros rechazados por falta de cupo) ni los costos por asiento de cada aeronave. Antes de cambiar la flota habría que validar la rentabilidad con datos de costos que este proyecto no incluye.

## Hallazgo 4 — Comprar tarde cuesta 48 % más y la web domina los ingresos (P5)

| Anticipación de compra | Reservas | Tarifa por pasajero |
|---|---:|---:|
| Menos de 3 días | 8.4 % | **USD 122.31** |
| 3 a 9 días | 21.4 % | USD 106.68 |
| 10 a 29 días | 42.8 % | USD 94.13 |
| 30 días o más | 27.4 % | **USD 82.77** |

- El sitio web genera el **48.3 %** de los ingresos (USD 2 389 985), seguido de la app con 24.8 %. Las agencias venden con un ingreso por pasajero mayor (USD 98.13 frente a USD 96.55 de la web), pero cobran comisión.

**Acción recomendada:** abrir en la web y la app una tarifa de anticipación (30 días o más) solo para miércoles y martes, los días de menor ocupación, para llenar asientos vacíos sin tocar la tarifa de última hora, que es la que más rinde.

**Limitación:** no se modelan la comisión de las agencias ni la elasticidad del precio, así que el efecto de la promoción debe medirse con una prueba controlada (A/B) antes de generalizarla.

---

## Limitaciones generales del análisis

- **Datos sintéticos.** El generador sigue reglas de negocio plausibles (estacionalidad, clima por región, acumulación de retrasos, tarifas dinámicas), pero las relaciones son las que se programaron y no prueban causalidad real.
- **Calidad.** Las cifras excluyen los registros rechazados por calidad (por ejemplo, 22 vuelos con pasajeros inválidos o nulos y 8 sin evento de cierre). El detalle está en la tabla de calidad del dashboard y en `rejected/` de MinIO.
- **Ingresos.** Corresponden al monto de las reservas de vuelos operados. Los vuelos cancelados se consideran reembolsados.
- **Puntualidad.** Se mide en la salida (despegue), según los eventos en tiempo real. No incluye la llegada.
