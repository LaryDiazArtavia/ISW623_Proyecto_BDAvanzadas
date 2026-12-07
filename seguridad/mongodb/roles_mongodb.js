// =============================================================================
// Seguridad de MongoDB: roles con mínimo privilegio y vista con enmascarado.
// Se ejecuta en la inicialización (init/mongo/02_seguridad.sh). Idempotente.
// Las contraseñas se leen de variables de entorno del contenedor.
// =============================================================================
const app = db.getSiblingDB("aerolinea");

// ---- Vista enmascarada: los analistas nunca ven datos personales en claro ----
if (!app.getCollectionInfos({ name: "vista_reservas_protegida" }).length) {
  app.createView("vista_reservas_protegida", "reservas", [
    { $project: {
        _id: 0, id_reserva: 1, id_operacion: 1, codigo_vuelo: 1, canal: 1, estado: 1,
        fecha_reserva: 1, monto_usd: 1, equipaje: 1,
        pasajeros: { $map: { input: "$pasajeros", as: "p", in: {
          // "Sofía Segura Johnson" -> "S*** S*** J***"
          nombre: { $reduce: {
              input: { $split: ["$$p.nombre", " "] }, initialValue: "",
              in: { $concat: ["$$value", { $cond: [{ $eq: ["$$value", ""] }, "", " "] },
                              { $substrCP: ["$$this", 0, 1] }, "***"] } } },
          // solo los últimos 3 caracteres del pasaporte
          pasaporte: { $concat: ["******", { $substrCP: ["$$p.pasaporte",
              { $max: [0, { $subtract: [{ $strLenCP: "$$p.pasaporte" }, 3] }] }, 3] }] },
          nacionalidad: "$$p.nacionalidad",
          // generalización: solo el año de nacimiento
          anio_nacimiento: { $substrCP: ["$$p.fecha_nacimiento", 0, 4] },
          correo: "***@***",
          telefono: { $concat: ["+506 ****-", { $substrCP: ["$$p.telefono", 10, 4] }] },
          asiento: "$$p.asiento" } } } } }
  ]);
}

// ---- Roles personalizados (base aerolinea) ----
function rol(nombre, privilegios) {
  if (app.getRole(nombre)) app.updateRole(nombre, { privileges: privilegios, roles: [] });
  else app.createRole({ role: nombre, privileges: privilegios, roles: [] });
}
// NiFi: solo lectura de la colección fuente (para llevarla a la zona raw restringida)
rol("rol_ingesta_reservas", [
  { resource: { db: "aerolinea", collection: "reservas" }, actions: ["find"] }]);
// Analista: solo puede consultar la vista enmascarada, nunca la colección
rol("rol_consulta_protegida", [
  { resource: { db: "aerolinea", collection: "vista_reservas_protegida" }, actions: ["find"] }]);
// Sistema de reservas (simulador): registra y actualiza reservas, sin borrar
rol("rol_app_reservas", [
  { resource: { db: "aerolinea", collection: "reservas" }, actions: ["find", "insert", "update"] }]);

// ---- Usuarios de servicio ----
function usuario(nombre, clave, roles) {
  if (app.getUser(nombre)) app.updateUser(nombre, { pwd: clave, roles: roles });
  else app.createUser({ user: nombre, pwd: clave, roles: roles });
}
usuario("usr_nifi", process.env.MONGO_PW_NIFI, [{ role: "rol_ingesta_reservas", db: "aerolinea" }]);
usuario("usr_analista", process.env.MONGO_PW_ANALISTA, [{ role: "rol_consulta_protegida", db: "aerolinea" }]);
usuario("usr_simulador", process.env.MONGO_PW_SIMULADOR, [{ role: "rol_app_reservas", db: "aerolinea" }]);
// Respaldo: rol predefinido 'backup' (lectura para mongodump) definido en admin
const admin = db.getSiblingDB("admin");
if (admin.getUser("usr_respaldo")) admin.updateUser("usr_respaldo", { pwd: process.env.MONGO_PW_RESPALDO, roles: [{ role: "backup", db: "admin" }, { role: "restore", db: "admin" }] });
else admin.createUser({ user: "usr_respaldo", pwd: process.env.MONGO_PW_RESPALDO, roles: [{ role: "backup", db: "admin" }, { role: "restore", db: "admin" }] });

print("Seguridad de MongoDB configurada: roles, usuarios y vista_reservas_protegida.");
