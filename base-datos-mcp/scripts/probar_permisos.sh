#!/usr/bin/env bash
# Prueba permisos conectándose como cada usuario de Robotín.
# Uso: DB_HOST=localhost DB_PORT=5433 DB_NAME=robotin_farmacia bash scripts/probar_permisos.sh
set -uo pipefail
_H=${DB_HOST:-}; _P=${DB_PORT:-}; _D=${DB_NAME:-}; _S=${DB_SCHEMA:-}
set -a; [ -f .env ] && . ./.env; set +a
H=${_H:-${DB_HOST:-localhost}}; P=${_P:-${DB_PORT:-5433}}; D=${_D:-${DB_NAME:-robotin_farmacia}}; S=${_S:-${DB_SCHEMA:-farmacia}}
fallos=0
ejecutar() { PGPASSWORD="$2" psql -h "$H" -p "$P" -U "$1" -d "$D" -At -c "$3" 2>&1; }
debe_pasar() {
  if salida=$(ejecutar "$1" "$2" "$3"); then echo "OK    $1: $3"
  else echo "FALLA $1 debía poder: $3  -> ${salida%%$'\n'*}"; fallos=1; fi
}
debe_fallar() {
  if salida=$(ejecutar "$1" "$2" "$3"); then echo "FALLA $1 NO debía poder: $3"; fallos=1
  elif echo "$salida" | grep -qiE "permission denied|read-only"; then echo "OK    $1 bloqueado: $3"
  else echo "FALLA $1 falló por otra razón (no permisos): $3  -> ${salida%%$'\n'*}"; fallos=1; fi
}
C=robotin_cliente; F=robotin_farmaceutico; G=robotin_gerente; A=robotin_auth
debe_pasar $C "$DB_PASSWORD_CLIENTE" "SELECT 1 FROM $S.vista_catalogo_publico LIMIT 1"
for t in venta cliente producto usuario_app vista_catalogo_farmaceutico vista_inventario_actual; do
  debe_fallar $C "$DB_PASSWORD_CLIENTE" "SELECT 1 FROM $S.$t LIMIT 1"; done
debe_fallar $C "$DB_PASSWORD_CLIENTE" "DELETE FROM $S.venta"
debe_pasar $F "$DB_PASSWORD_FARMACEUTICO" "SELECT 1 FROM $S.vista_inventario_sucursal LIMIT 1"
debe_pasar $F "$DB_PASSWORD_FARMACEUTICO" "SELECT 1 FROM $S.vista_catalogo_farmaceutico LIMIT 1"
for t in venta cliente producto usuario_app; do
  debe_fallar $F "$DB_PASSWORD_FARMACEUTICO" "SELECT 1 FROM $S.$t LIMIT 1"; done
debe_pasar $G "$DB_PASSWORD_GERENTE" "SELECT 1 FROM $S.venta LIMIT 1"
debe_pasar $G "$DB_PASSWORD_GERENTE" "SELECT 1 FROM $S.cliente LIMIT 1"
debe_fallar $G "$DB_PASSWORD_GERENTE" "SELECT hash_contrasena FROM $S.usuario_app"
debe_fallar $G "$DB_PASSWORD_GERENTE" "DELETE FROM $S.venta"
debe_fallar $G "$DB_PASSWORD_GERENTE" "CREATE TABLE $S.x(i int)"
debe_pasar $A "$DB_PASSWORD_AUTH" "SELECT 1 FROM $S.usuario_app LIMIT 1"
debe_fallar $A "$DB_PASSWORD_AUTH" "SELECT 1 FROM $S.venta LIMIT 1"
[ $fallos -eq 0 ] && echo "== Todos los permisos son correctos" || { echo "== HAY FALLOS"; exit 1; }