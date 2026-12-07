#!/bin/bash
# Carga inicial de la fuente semiestructurada (se ejecuta una vez, con el volumen vacío).
set -euo pipefail
echo ">> Importando reservas en aerolinea.reservas"
mongoimport --quiet --db aerolinea --collection reservas \
  --username "$MONGO_INITDB_ROOT_USERNAME" --password "$MONGO_INITDB_ROOT_PASSWORD" \
  --authenticationDatabase admin --file /proyecto/fuentes/mongodb/reservas.jsonl
mongosh --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" \
  --authenticationDatabase admin aerolinea --eval '
  db.reservas.updateMany({}, [{ $set: {
      fecha_reserva:  { $toDate: "$fecha_reserva" },
      actualizado_en: { $toDate: "$actualizado_en" } } }]);
  db.reservas.createIndex({ id_reserva: 1 });
  db.reservas.createIndex({ id_operacion: 1 });
  db.reservas.createIndex({ actualizado_en: 1 });
  print("reservas cargadas: " + db.reservas.countDocuments());'
