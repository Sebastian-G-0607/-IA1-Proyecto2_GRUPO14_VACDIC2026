#!/usr/bin/env bash
set -euo pipefail

# Configura la contraseña de robotin_citas y sincroniza los calendarios de Google Calendar
# desde GOOGLE_CALENDAR_SUCURSALES_JSON (o primer argumento opcional) hacia
# agenda.horario_atencion. Es seguro e idempotente para ejecutarse tanto durante la
# inicialización de Docker como sobre una base PostgreSQL ya inicializada.

if [ -z "${CITAS_APP_PASSWORD:-}" ]; then
  echo "Error: la variable de entorno CITAS_APP_PASSWORD es obligatoria." >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set="app_password=$CITAS_APP_PASSWORD" <<'SQL'
SELECT format('ALTER ROLE robotin_citas WITH PASSWORD %L', :'app_password') \gexec
SQL

CALENDARIOS_JSON="${1:-${GOOGLE_CALENDAR_SUCURSALES_JSON:-}}"

if [ -n "$CALENDARIOS_JSON" ]; then
  psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    --set="calendarios_json=$CALENDARIOS_JSON" <<'SQL'
WITH mapa AS (
  SELECT (key)::INT AS sucursal_id, btrim(value) AS calendario_google
  FROM jsonb_each_text((:'calendarios_json')::jsonb)
  WHERE key ~ '^[1-9][0-9]*$'
    AND length(btrim(value)) > 0
    AND btrim(value) NOT LIKE 'REEMPLAZAR_%'
    AND lower(btrim(value)) <> 'primary'
    AND position('@' in btrim(value)) > 1
)
UPDATE agenda.horario_atencion h
SET calendario_google = m.calendario_google
FROM mapa m
WHERE h.sucursal_id = m.sucursal_id
  AND h.calendario_google IS DISTINCT FROM m.calendario_google;

SELECT sucursal_id,
       sucursal_nombre,
       count(*) AS horarios,
       bool_and(calendario_google NOT LIKE 'REEMPLAZAR_%') AS calendario_configurado
FROM agenda.horario_atencion
GROUP BY sucursal_id, sucursal_nombre
ORDER BY sucursal_id;
SQL
fi
