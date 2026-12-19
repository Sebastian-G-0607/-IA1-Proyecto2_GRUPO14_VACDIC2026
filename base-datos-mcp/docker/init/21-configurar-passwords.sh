#!/usr/bin/env bash
set -euo pipefail

for variable in DB_PASSWORD_AUTH DB_PASSWORD_CLIENTE DB_PASSWORD_FARMACEUTICO DB_PASSWORD_GERENTE; do
  if [ -z "${!variable:-}" ]; then
    echo "Error: la variable de entorno ${variable} es obligatoria." >&2
    exit 1
  fi
done

psql -v ON_ERROR_STOP=1 \
  --username "${POSTGRES_USER:?POSTGRES_USER no definido}" \
  --dbname "${POSTGRES_DB:?POSTGRES_DB no definido}" <<'SQL'
\getenv auth_pw DB_PASSWORD_AUTH
\getenv cliente_pw DB_PASSWORD_CLIENTE
\getenv farmaceutico_pw DB_PASSWORD_FARMACEUTICO
\getenv gerente_pw DB_PASSWORD_GERENTE

ALTER ROLE robotin_auth WITH PASSWORD :'auth_pw';
ALTER ROLE robotin_cliente WITH PASSWORD :'cliente_pw';
ALTER ROLE robotin_farmaceutico WITH PASSWORD :'farmaceutico_pw';
ALTER ROLE robotin_gerente WITH PASSWORD :'gerente_pw';
SQL
