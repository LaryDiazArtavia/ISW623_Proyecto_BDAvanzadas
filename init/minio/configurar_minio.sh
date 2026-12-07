#!/bin/bash
# Configuración del data lake en MinIO (idempotente):
#   * buckets por zona: raw, curated, rejected
#   * versionado en curated (protege contra sobrescrituras accidentales)
#   * reglas de ciclo de vida = política de retención (seguridad/politica_retencion.md)
#   * usuarios de servicio con políticas de mínimo privilegio
set -euo pipefail
until mc alias set lago http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null 2>&1; do sleep 2; done

for b in raw curated rejected; do mc mb --ignore-existing lago/$b; done
mc version enable lago/curated

# Retención: raw 30 días, rejected 60 días, versiones antiguas de curated 30 días,
# reportes de calidad 365 días (los datos curated vigentes se conservan mientras se usen).
aplicar_regla() { mc ilm rule rm --all --force "lago/$1" >/dev/null 2>&1 || true; }
for b in raw curated rejected; do aplicar_regla $b; done
mc ilm rule add --expire-days 30 lago/raw
mc ilm rule add --expire-days 60 lago/rejected
mc ilm rule add --noncurrent-expire-days 30 lago/curated
mc ilm rule add --prefix "reportes/" --expire-days 365 lago/curated

# Políticas de acceso
cat > /tmp/ingesta.json <<'JSON'
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:PutObject","s3:ListBucket","s3:GetBucketLocation","s3:ListBucketMultipartUploads","s3:ListMultipartUploadParts","s3:AbortMultipartUpload"],"Resource":["arn:aws:s3:::raw","arn:aws:s3:::raw/*"]}]}
JSON
cat > /tmp/etl.json <<'JSON'
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetObject","s3:ListBucket","s3:GetBucketLocation"],"Resource":["arn:aws:s3:::raw","arn:aws:s3:::raw/*"]},
 {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:ListBucket","s3:GetBucketLocation"],
  "Resource":["arn:aws:s3:::curated","arn:aws:s3:::curated/*","arn:aws:s3:::rejected","arn:aws:s3:::rejected/*"]}]}
JSON
cat > /tmp/analista.json <<'JSON'
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetObject","s3:ListBucket","s3:GetBucketLocation"],"Resource":["arn:aws:s3:::curated","arn:aws:s3:::curated/*"]}]}
JSON
mc admin policy create lago politica-ingesta-raw /tmp/ingesta.json
mc admin policy create lago politica-etl /tmp/etl.json
mc admin policy create lago politica-lectura-curated /tmp/analista.json

mc admin user add lago nifi-ingesta "$MINIO_CLAVE_NIFI"
mc admin user add lago etl-airflow "$MINIO_CLAVE_ETL"
mc admin user add lago analista-lago "$MINIO_CLAVE_ANALISTA"
mc admin policy attach lago politica-ingesta-raw --user nifi-ingesta 2>/dev/null || true
mc admin policy attach lago politica-etl --user etl-airflow 2>/dev/null || true
mc admin policy attach lago politica-lectura-curated --user analista-lago 2>/dev/null || true

mc ilm rule ls lago/raw
echo ">> MinIO configurado: zonas raw/curated/rejected, retención y usuarios de servicio"
