#!/bin/bash
# =============================================================================
# Respaldo y restauración verificados con checksum (SHA-256).
#
#   docker compose --profile respaldo run --rm respaldo respaldar
#   docker compose --profile respaldo run --rm respaldo restaurar [AAAAMMDD_HHMMSS|ultimo]
#   docker compose --profile respaldo run --rm respaldo purgar
#
# respaldar : pg_dump (formato custom) de aerolinea_dw y aerolinea_oltp + mongodump de
#             aerolinea, tomados con usuarios de solo lectura. El volcado del DW usa una
#             instantánea exportada (pg_export_snapshot) y en ESA MISMA instantánea se
#             calcula la huella (filas + md5 del contenido) de cada tabla, de modo que la
#             restauración puede compararse fila por fila aunque el ETL siga corriendo.
#             Genera SHA256SUMS y manifiesto.json y aplica la retención.
# restaurar : verifica SHA256SUMS (aborta si algún archivo cambió), restaura en bases
#             nuevas (aerolinea_dw_restaurada / aerolinea_restaurada) y compara huellas.
# =============================================================================
set -euo pipefail
DESTINO=/respaldos
RETENCION_DIAS=${RETENCION_DIAS:-30}
export PGHOST=${PGHOST:-postgres}
MONGO_URI="mongodb://usr_respaldo:${MONGO_PW_RESPALDO}@mongo:27017/?authSource=admin"
TABLAS="dw.dim_fecha dw.dim_hora dw.dim_ruta dw.dim_aeronave dw.dim_clima dw.dim_canal dw.fact_vuelos dw.fact_reservas dw.control_cargas dw.calidad_resultados"

consulta_huellas() {
  for t in $TABLAS; do
    echo "SELECT '$t' || '|' || COUNT(*) || '|' || COALESCE(md5(string_agg(x::text, '#' ORDER BY x::text)), '-') FROM $t x;"
  done
}

respaldar() {
  local ts dir
  ts=$(date +%Y%m%d_%H%M%S); dir="$DESTINO/$ts"; mkdir -p "$dir"
  echo ">> Respaldo $ts"
  export PGUSER=usr_respaldo PGPASSWORD="$PG_PW_RESPALDO"

  # Instantánea consistente compartida entre pg_dump y el cálculo de huellas
  coproc SESION { psql -d aerolinea_dw -At -q 2>&1; }
  echo "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SELECT pg_export_snapshot();" >&"${SESION[1]}"
  read -r -u "${SESION[0]}" instantanea
  pg_dump -d aerolinea_dw --snapshot="$instantanea" -Fc -Z 6 -f "$dir/aerolinea_dw.dump"
  consulta_huellas >&"${SESION[1]}"
  : > "$dir/huellas_dw.txt"
  for _ in $TABLAS; do read -r -u "${SESION[0]}" linea; echo "$linea" >> "$dir/huellas_dw.txt"; done
  local fd_entrada=${SESION[1]} pid=$SESION_PID
  echo "COMMIT;" >&"$fd_entrada"
  eval "exec ${fd_entrada}>&-"
  wait "$pid" || true

  pg_dump -d aerolinea_oltp -Fc -Z 6 -f "$dir/aerolinea_oltp.dump"
  mongodump --uri="$MONGO_URI" --db=aerolinea --gzip --archive="$dir/mongo_aerolinea.archive.gz" 2> "$dir/mongodump.log"
  grep -o "done dumping .aerolinea.reservas. ([0-9]* documents)" "$dir/mongodump.log" | grep -o "([0-9]*" | tr -d "(" > "$dir/mongo_reservas.txt"

  (cd "$dir" && sha256sum aerolinea_dw.dump aerolinea_oltp.dump mongo_aerolinea.archive.gz huellas_dw.txt mongo_reservas.txt > SHA256SUMS)
  cat > "$dir/manifiesto.json" <<JSON
{"respaldo": "$ts", "instantanea_pg": "$instantanea", "retencion_dias": $RETENCION_DIAS,
 "archivos": $(cd "$dir" && awk '{printf "%s{\"archivo\":\"%s\",\"sha256\":\"%s\"}", (NR>1?",":"["), $2, $1} END {print "]"}' SHA256SUMS),
 "reservas_mongo": $(cat "$dir/mongo_reservas.txt")}
JSON
  echo "   archivos:"; (cd "$dir" && ls -l --block-size=K *.dump *.gz | awk '{print "     " $5 "  " $9}')
  echo "   huellas del DW (tabla|filas|md5):"; sed 's/^/     /' "$dir/huellas_dw.txt"
  echo "   SHA-256:"; sed 's/^/     /' "$dir/SHA256SUMS"
  purgar
}

restaurar() {
  local ts=${1:-ultimo} dir
  [ "$ts" = "ultimo" ] && ts=$(ls -1 "$DESTINO" | grep -E '^[0-9]{8}_[0-9]{6}$' | sort | tail -1)
  dir="$DESTINO/$ts"; [ -d "$dir" ] || { echo "No existe el respaldo $ts"; exit 1; }
  echo ">> Restauración de $ts"
  echo "   1) Verificación de integridad (sha256sum -c)"
  (cd "$dir" && sha256sum -c SHA256SUMS) || { echo "   CHECKSUM INVÁLIDO: se aborta la restauración"; exit 2; }

  echo "   2) Restauración del DW en aerolinea_dw_restaurada"
  export PGUSER="$PG_SUPERUSUARIO" PGPASSWORD="$PG_SUPERCLAVE"
  dropdb --if-exists aerolinea_dw_restaurada
  createdb aerolinea_dw_restaurada
  pg_restore -d aerolinea_dw_restaurada --no-owner --no-privileges --exit-on-error "$dir/aerolinea_dw.dump"
  consulta_huellas | psql -d aerolinea_dw_restaurada -At -q > "$dir/huellas_restaurada.txt"
  echo "      tabla|filas|md5 (respaldo)  vs  (restaurada)"
  if diff <(sort "$dir/huellas_dw.txt") <(sort "$dir/huellas_restaurada.txt") >/dev/null; then
    sed 's/^/      OK  /' "$dir/huellas_restaurada.txt"
  else
    diff <(sort "$dir/huellas_dw.txt") <(sort "$dir/huellas_restaurada.txt") || true
    echo "   LAS HUELLAS NO COINCIDEN"; exit 3
  fi

  echo "   3) Restauración de MongoDB en aerolinea_restaurada"
  mongorestore --uri="$MONGO_URI" --gzip --archive="$dir/mongo_aerolinea.archive.gz" \
    --nsFrom='aerolinea.*' --nsTo='aerolinea_restaurada.*' --drop 2> "$dir/mongorestore.log"
  restaurados=$(grep -o "[0-9]* document(s) restored successfully" "$dir/mongorestore.log" | grep -o "^[0-9]*")
  esperados=$(cat "$dir/mongo_reservas.txt")
  if [ "$restaurados" = "$esperados" ]; then
    echo "      OK  reservas: $restaurados documentos restaurados = $esperados respaldados"
  else
    echo "      ERROR reservas: restaurados=$restaurados respaldados=$esperados"; exit 4
  fi
  echo ">> Restauración verificada: checksum válido y contenido idéntico al respaldo"
}

purgar() {
  echo ">> Retención: se eliminan respaldos con más de $RETENCION_DIAS días"
  find "$DESTINO" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENCION_DIAS" -print -exec rm -rf {} + | sed 's/^/   eliminado: /'
}

case "${1:-respaldar}" in
  respaldar) respaldar ;;
  restaurar) restaurar "${2:-ultimo}" ;;
  purgar) purgar ;;
  *) echo "uso: respaldo.sh respaldar | restaurar [AAAAMMDD_HHMMSS|ultimo] | purgar"; exit 1 ;;
esac
