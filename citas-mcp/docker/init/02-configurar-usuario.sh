#!/usr/bin/env bash
set -euo pipefail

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
