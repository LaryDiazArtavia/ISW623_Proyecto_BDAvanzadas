#!/bin/bash
set -euo pipefail
mongosh --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" \
  --authenticationDatabase admin admin /proyecto/seguridad/mongodb/roles_mongodb.js
