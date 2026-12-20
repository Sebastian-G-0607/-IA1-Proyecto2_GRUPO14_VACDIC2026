#!/usr/bin/env bash
set -euo pipefail

# Prueba de concurrencia real usando dos sesiones simultáneas con robotin_citas sobre agenda.cita.
export PGPASSWORD="${CITAS_APP_PASSWORD:?Definir CITAS_APP_PASSWORD}"
PGHOST_CONN="${PGHOST_CONN:-127.0.0.1}"
PGPORT_CONN="${PGPORT_CONN:-5432}"
DB_NAME="${POSTGRES_DB:-citas}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# Caso A: dos sesiones concurrentes reservan el mismo horario en la misma sucursal
psql -v ON_ERROR_STOP=1 -h "$PGHOST_CONN" -p "$PGPORT_CONN" -U robotin_citas -d "$DB_NAME" \
  > "$TMP_DIR/s1.out" 2> "$TMP_DIR/s1.err" <<'SQL' &
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '101';
INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
VALUES (101, 1, 'asesoria', '2026-12-22 11:00:00-06', '2026-12-22 11:30:00-06', 'cliente');
SELECT pg_sleep(1.5);
COMMIT;
SQL
PID1=$!

sleep 0.4

psql -v ON_ERROR_STOP=1 -h "$PGHOST_CONN" -p "$PGPORT_CONN" -U robotin_citas -d "$DB_NAME" \
  > "$TMP_DIR/s2.out" 2> "$TMP_DIR/s2.err" <<'SQL' &
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '102';
INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
VALUES (102, 1, 'asesoria', '2026-12-22 11:15:00-06', '2026-12-22 11:45:00-06', 'cliente');
COMMIT;
SQL
PID2=$!

STATUS1=0
wait "$PID1" || STATUS1=$?
STATUS2=0
wait "$PID2" || STATUS2=$?

if [ "$STATUS1" -ne 0 ]; then
  echo "FALLO: la sesión concurrente 1 debía confirmar la reserva" >&2
  cat "$TMP_DIR/s1.err" >&2
  exit 1
fi

if [ "$STATUS2" -eq 0 ]; then
  echo "FALLO: la sesión concurrente 2 debía ser rechazada por traslape" >&2
  exit 1
fi

if ! grep -q "excl_cita_sin_traslape_sucursal" "$TMP_DIR/s2.err"; then
  echo "FALLO: la sesión 2 falló por una razón distinta a excl_cita_sin_traslape_sucursal:" >&2
  cat "$TMP_DIR/s2.err" >&2
  exit 1
fi

CONTEO_MISMA_SUCURSAL="$(
  psql -qtA -v ON_ERROR_STOP=1 -h "$PGHOST_CONN" -p "$PGPORT_CONN" -U robotin_citas -d "$DB_NAME" <<'SQL'
BEGIN;
SET LOCAL app.rol = 'gerente';
SELECT count(*)
FROM agenda.cita
WHERE sucursal_id = 1
  AND inicio >= '2026-12-22 11:00:00-06'
  AND inicio < '2026-12-22 12:00:00-06';
COMMIT;
SQL
)"

if [ "$CONTEO_MISMA_SUCURSAL" != "1" ]; then
  echo "FALLO: se esperaba exactamente 1 cita confirmada en el horario concurrente, encontradas: $CONTEO_MISMA_SUCURSAL" >&2
  exit 1
fi

echo "[OK] Concurrencia en misma sucursal: 1 reserva confirmada y 1 rechazada por excl_cita_sin_traslape_sucursal"

# Caso B: dos sesiones concurrentes en sucursales distintas en el mismo horario deben permitirse
psql -v ON_ERROR_STOP=1 -h "$PGHOST_CONN" -p "$PGPORT_CONN" -U robotin_citas -d "$DB_NAME" \
  > "$TMP_DIR/s3.out" 2> "$TMP_DIR/s3.err" <<'SQL' &
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '101';
INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
VALUES (101, 1, 'asesoria', '2026-12-22 12:00:00-06', '2026-12-22 12:30:00-06', 'cliente');
SELECT pg_sleep(0.8);
COMMIT;
SQL
PID3=$!

sleep 0.2

psql -v ON_ERROR_STOP=1 -h "$PGHOST_CONN" -p "$PGPORT_CONN" -U robotin_citas -d "$DB_NAME" \
  > "$TMP_DIR/s4.out" 2> "$TMP_DIR/s4.err" <<'SQL' &
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '102';
INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
VALUES (102, 2, 'asesoria', '2026-12-22 12:00:00-06', '2026-12-22 12:30:00-06', 'cliente');
COMMIT;
SQL
PID4=$!

wait "$PID3"
wait "$PID4"

echo "[OK] Concurrencia en sucursales distintas: ambas reservas simultáneas confirmadas"
