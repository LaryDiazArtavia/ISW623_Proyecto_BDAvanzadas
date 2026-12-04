# Herramientas de respaldo: cliente PostgreSQL 16 + mongodump/mongorestore de MongoDB 7
FROM postgres:16
COPY --from=mongo:7 /usr/bin/mongodump /usr/bin/mongorestore /usr/bin/
