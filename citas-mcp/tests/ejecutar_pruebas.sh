#!/usr/bin/env bash
set -euo pipefail

DB_NAME="${POSTGRES_DB:-robotin_citas_db}"
ADMIN_USER="${POSTGRES_USER:-citas_admin}"
ADMIN_PASS="${POSTGRES_PASSWORD:?Definir POSTGRES_PASSWORD}"
APP_PASS="${CITAS_APP_PASSWORD:?Definir CITAS_APP_PASSWORD}"
TEST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== 1/4 Cargando datos ficticios iniciales ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f "$TEST_DIR/datos_prueba.sql" > /dev/null

echo "=== 2/4 Ejecutando pruebas de estructura, usuario e integridad (como $ADMIN_USER) ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f "$TEST_DIR/01_pruebas_estructura_e_integridad.sql"

echo "=== 3/4 Recargando datos ficticios y ejecutando pruebas de RLS y exclusión (como robotin_citas) ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f "$TEST_DIR/datos_prueba.sql" > /dev/null
PGPASSWORD="$APP_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U robotin_citas -d "$DB_NAME" \
  -f "$TEST_DIR/02_pruebas_rls_y_exclusion.sql"

echo "=== 4/4 Ejecutando pruebas de concurrencia (como robotin_citas) ==="
bash "$TEST_DIR/03_prueba_concurrencia.sh"

echo "=== Limpiando datos ficticios de prueba ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" -c \
  "TRUNCATE TABLE public.cita, public.horario_atencion, public.servicio RESTART IDENTITY CASCADE;" > /dev/null

echo "=== TODAS LAS PRUEBAS PASARON EXITOSAMENTE ==="
