#!/usr/bin/env bash
set -euo pipefail

DB_NAME="${POSTGRES_DB:-citas}"
ADMIN_USER="${POSTGRES_USER:-postgres}"
ADMIN_PASS="${POSTGRES_PASSWORD:?Definir POSTGRES_PASSWORD}"
APP_PASS="${CITAS_APP_PASSWORD:?Definir CITAS_APP_PASSWORD}"
TEST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== 0/5 Ejecutando verificación oficial 03_verificar.sql (sobre agenda vacía de citas) ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -c "TRUNCATE TABLE agenda.cita RESTART IDENTITY;" > /dev/null
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f /docker-entrypoint-initdb.d/03_verificar.sql

echo "=== 1/5 Cargando citas ficticias iniciales ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f "$TEST_DIR/datos_prueba.sql" > /dev/null

echo "=== 2/5 Ejecutando pruebas de estructura, usuario e integridad (como $ADMIN_USER) ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f "$TEST_DIR/01_pruebas_estructura_e_integridad.sql"

echo "=== 3/5 Recargando citas ficticias y ejecutando pruebas de RLS y exclusión (como robotin_citas) ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -f "$TEST_DIR/datos_prueba.sql" > /dev/null
PGPASSWORD="$APP_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U robotin_citas -d "$DB_NAME" \
  -f "$TEST_DIR/02_pruebas_rls_y_exclusion.sql"

echo "=== 4/5 Ejecutando pruebas de concurrencia (como robotin_citas) ==="
bash "$TEST_DIR/03_prueba_concurrencia.sh"

echo "=== 5/5 Limpiando citas de prueba (conservando catálogo oficial de servicios y horarios) ==="
PGPASSWORD="$ADMIN_PASS" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$ADMIN_USER" -d "$DB_NAME" \
  -c "TRUNCATE TABLE agenda.cita RESTART IDENTITY;" > /dev/null

echo "=== TODAS LAS PRUEBAS DE BASE DE DATOS PASARON EXITOSAMENTE ==="
