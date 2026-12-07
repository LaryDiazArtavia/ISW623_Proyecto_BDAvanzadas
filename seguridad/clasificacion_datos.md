# Clasificación de datos y cumplimiento de la Ley 8968

Marco legal: **Ley N.° 8968, Protección de la Persona frente al Tratamiento de sus Datos Personales** (Costa Rica, 2011) y su reglamento (Decreto Ejecutivo N.° 37554-JP). La autoridad de control es la **Agencia de Protección de Datos de los Habitantes (PRODHAB)**.

> Los datos del proyecto son **sintéticos** (generados con la semilla del grupo). Los correos usan el dominio reservado `correo.example` y no corresponden a personas reales. Aun así, la plataforma se diseñó como si los datos fueran reales.

## 1. Niveles de clasificación

| Nivel | Definición | Relación con la Ley 8968 | Controles mínimos |
|---|---|---|---|
| **Público** | Información que la aerolínea publica: aeropuertos, rutas, itinerario, modelos de aeronave | No son datos personales | Integridad (solo el ETL escribe) |
| **Interno** | Datos operativos y de negocio no personales: vuelos, pasajeros por vuelo, eventos, clima, tarifas, ingresos, indicadores del DW | No son datos personales | Acceso por rol; nada público |
| **Confidencial** | Identificadores que permiten **vincular** registros con una persona sin identificarla directamente: seudónimos HMAC, código de tripulante, matrícula + fecha + hora | Dato personal seudonimizado (art. 3): sigue siendo dato personal si existe la clave de reidentificación | Rol con necesidad de uso; la sal HMAC no se guarda en el lago |
| **Restringido** | Datos que **identifican** a una persona: nombre, pasaporte, fecha de nacimiento, correo, teléfono, licencia de piloto | Datos personales de **acceso restringido** (art. 9, inc. 2) | Solo la fuente y la zona raw; enmascarados en las vistas de consulta; nunca llegan a curated, al DW ni a Metabase |

Ningún campo cae en la categoría de **datos sensibles** (art. 9, inc. 1: origen racial o étnico, convicciones religiosas o políticas, salud, vida u orientación sexual, entre otros). La **nacionalidad** no es un dato sensible según la ley. Se trata como dato **Interno**, siempre agregado y desvinculado del nombre.

## 2. Inventario y clasificación por campo

### 2.1 MongoDB `aerolinea.reservas` (fuente semiestructurada)

| Campo | Nivel | Tratamiento en la plataforma |
|---|---|---|
| `id_reserva`, `id_operacion`, `codigo_vuelo`, `canal`, `estado`, `fecha_reserva`, `monto_usd`, `equipaje` | Interno | Pasan a curated y al DW |
| `pasajeros[].nombre` | **Restringido** | Vista protegida: iniciales + `***`. **Se elimina** en curated |
| `pasajeros[].pasaporte` | **Restringido** | Vista protegida: solo los últimos 3 caracteres. En curated se reemplaza por un **seudónimo HMAC-SHA256** (`pasajeros_seudonimo`) |
| `pasajeros[].fecha_nacimiento` | **Restringido** | Vista protegida: solo el año. **Se elimina** en curated |
| `pasajeros[].correo` | **Restringido** | Vista protegida: `***@***`. **Se elimina** en curated |
| `pasajeros[].telefono` | **Restringido** | Vista protegida: solo los últimos 4 dígitos. **Se elimina** en curated |
| `pasajeros[].nacionalidad` | Interno | Se conserva como lista `nacionalidades`, sin vínculo con la identidad |
| `pasajeros[].asiento` | Interno | No se usa en el análisis |

### 2.2 PostgreSQL `aerolinea_oltp.operaciones` (fuente relacional)

| Tabla.campo | Nivel | Tratamiento |
|---|---|---|
| `aeropuertos.*`, `rutas.*`, `aeronaves.*` | Público | Extracción incremental a raw |
| `vuelos.*` (incluye `pasajeros` como conteo) | Interno | Extracción incremental a raw |
| `vuelos.id_piloto`, `vuelos.id_copiloto` | Confidencial | Viajan a raw, pero **no** pasan al DW (no se usan en el análisis) |
| `tripulantes.id_tripulante`, `tripulantes.cargo` | Confidencial | Legibles por `usr_nifi` (permiso **por columna**) |
| `tripulantes.nombre`, `tripulantes.apellidos`, `tripulantes.licencia` | **Restringido** | `usr_nifi` tiene el acceso **denegado** a esas columnas (probado). La vista `v_tripulantes_protegida` muestra iniciales y la licencia enmascarada. No se extraen al lago |

### 2.3 Archivo y streaming

| Fuente | Campos | Nivel |
|---|---|---|
| `meteorologia_*.csv` | fecha, aeropuerto, condición, precipitación, viento, visibilidad | Público |
| Kafka `vuelos.eventos` | id_evento, tipo, timestamp, vuelo, ruta, matrícula, aeropuertos | Interno |

### 2.4 Clasificación por zona de la plataforma

| Zona | Nivel máximo que contiene | Quién accede (mínimo privilegio, probado en `resultados_pruebas_seguridad.md`) |
|---|---|---|
| Fuentes (PostgreSQL OLTP, MongoDB) | Restringido | Aplicación (`usr_simulador`), ingesta de solo lectura (`usr_nifi`), analista **solo** por la vista enmascarada |
| MinIO `raw` | Restringido (copia fiel de la fuente) | `nifi-ingesta` solo escribe; `etl-airflow` solo lee; `analista-lago` **denegado** |
| MinIO `curated` | Confidencial (seudónimos) | `etl-airflow` escribe; `analista-lago` lee |
| MinIO `rejected` | Interno (los registros de reservas rechazados se guardan **sin** el arreglo de pasajeros) | `etl-airflow` |
| DW `dw` | Interno | `usr_airflow` carga (sin DELETE ni DDL); `usr_analista` solo lectura |
| DW `bi` → Metabase | Interno | `usr_metabase` solo el esquema `bi`; se verificó que ninguna columna es personal |
| Respaldos | Restringido (incluyen la fuente) | Volumen local del host, fuera del repositorio (`.gitignore`) |

## 3. Cumplimiento de la Ley 8968

| Artículo | Principio u obligación | Cómo lo cumple el proyecto |
|---|---|---|
| **Art. 4** — Autodeterminación informativa | La persona controla el flujo de sus datos | Los datos personales quedan en la fuente. El lago analítico solo recibe seudónimos y agregados, así que una solicitud de supresión se atiende en la fuente y raw caduca en 30 días |
| **Art. 5** — Consentimiento informado | Informar finalidad, destinatarios y derechos al recoger datos | Fuera del alcance técnico. Se documenta como requisito del formulario de reserva (sitio web, app, agencias y centro de llamadas): finalidad operativa y analítica agregada |
| **Art. 6** — Calidad de la información | Datos actuales, veraces, exactos y adecuados al fin; no conservarlos más de lo necesario | 26 reglas de calidad (`calidad/REGLAS_CALIDAD.md`); minimización en curated; política de retención con borrado automático (`politica_retencion.md`) |
| **Art. 7** — Derechos de acceso, rectificación y supresión | La persona puede consultar, corregir o eliminar sus datos | La fuente es el único lugar con datos identificables. Una rectificación se propaga por la extracción incremental (`actualizado_en`) y el ETL idempotente reemplaza la versión anterior |
| **Art. 9** — Categorías de datos | Los datos de acceso restringido solo se tratan para fines legítimos | Clasificación de la sección 1. Los campos restringidos se enmascaran o eliminan antes de cualquier uso analítico |
| **Art. 10** — Seguridad de los datos | Medidas técnicas y organizativas contra pérdida, acceso o tratamiento no autorizado | Roles de mínimo privilegio en PostgreSQL, MongoDB y MinIO (30/30 pruebas); NiFi solo por HTTPS; secretos fuera del flujo exportado (contexto de parámetros sensible); respaldos con SHA-256 y restauración verificada |
| **Art. 11** — Deber de confidencialidad | Quien trata datos guarda secreto | Ningún usuario analítico ve datos identificables; Metabase solo lee el esquema `bi`; la sal de seudonimización es una variable de entorno (`SAL_SEUDONIMIZACION`), no se guarda en el lago |
| **Art. 14** — Transferencia de datos | Solo con consentimiento del titular | No hay transferencia a terceros: todos los componentes corren en infraestructura propia (Docker local), sin servicios externos. Los tableros no exponen datos personales |
| **Art. 21** — Inscripción ante PRODHAB | Las bases de datos con fines de distribución, difusión o comercialización se inscriben | La base de reservas en producción debería evaluarse para inscripción. El DW analítico no contiene datos personales identificables |

## 4. Técnicas de protección aplicadas

| Técnica | Dónde | Evidencia |
|---|---|---|
| Enmascaramiento dinámico (vista) | MongoDB `vista_reservas_protegida`, PostgreSQL `operaciones.v_tripulantes_protegida` | `seguridad/mongodb/roles_mongodb.js`, `seguridad/postgresql/02_permisos_oltp.sql` |
| Privilegios por columna | `tripulantes`: `usr_nifi` no puede leer nombre, apellidos ni licencia | Prueba "usr_nifi lee nombres de tripulantes → DENEGADO" |
| Seudonimización (HMAC-SHA256 con sal secreta) | Pasaporte → `pasajeros_seudonimo` en curated | `calidad/calidad.py`, función `seudonimo` |
| Minimización | Nombre, correo, teléfono y fecha de nacimiento no salen de raw | Prueba "curated/reservas no contiene datos personales" |
| Segregación por zonas y mínimo privilegio | MinIO con políticas por usuario y bucket | `init/minio/configurar_minio.sh` |
| Cifrado en tránsito | NiFi solo HTTPS (8443) | `docker-compose.yml` |

**Pendiente para producción (fuera del alcance académico):** TLS en PostgreSQL, MongoDB, Kafka y MinIO; cifrado en reposo (SSE-KMS en MinIO); gestión de secretos con un vault en lugar de variables de entorno; y auditoría centralizada de accesos.
