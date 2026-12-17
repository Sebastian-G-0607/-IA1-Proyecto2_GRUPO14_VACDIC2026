# Base de datos de Citas (`citas-mcp`)

Base de datos PostgreSQL independiente para la gestión de citas del asistente farmacéutico **Robotín**. Almacena los servicios disponibles, los horarios de atención por sucursal y las citas reservadas, manteniendo referencias externas (`cliente_id` y `sucursal_id`) sin llaves foráneas hacia la base de datos principal de la farmacia.

La zona horaria de referencia configurada para la base de datos, el usuario de aplicación y los valores `TIMESTAMPTZ` es `America/Guatemala`.

## Estructura del módulo

- `citas.sql`: esquema principal (`servicio`, `horario_atencion`, `cita`), extensión `btree_gist`, restricción de exclusión, índices, usuario `robotin_citas`, permisos mínimos, funciones de contexto, trigger de transiciones y políticas RLS.
- `docker-compose.yml`: servicio PostgreSQL 16 aislado (contenedor `robotin-citas-db`, puerto `5433` por defecto).
- `.env.example`: plantilla de variables de entorno sin credenciales reales.
- `docker/init/02-configurar-usuario.sh`: asigna la contraseña del usuario `robotin_citas` desde la variable de entorno `CITAS_APP_PASSWORD` durante la inicialización del contenedor.
- `tests/`: datos ficticios separados del esquema principal y suite reproducible de pruebas de integridad, RLS, exclusión y concurrencia.

## 1. Levantar PostgreSQL

1. Desde `citas-mcp/`, crea el archivo `.env` a partir de la plantilla y define contraseñas locales seguras:

   ```bash
   cp .env.example .env
   ```

   En PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Inicia el contenedor de PostgreSQL:

   ```bash
   docker compose up -d
   ```

3. Verifica que el servicio esté saludable:

   ```bash
   docker compose ps
   ```

El servicio expone PostgreSQL en `localhost:${CITAS_DB_PORT}` (`5433` por defecto) para evitar colisiones con una instancia en el puerto `5432`.

## 2. Inicialización de la base de datos

Al iniciar el contenedor con un volumen limpio, PostgreSQL ejecuta automáticamente los archivos montados en `/docker-entrypoint-initdb.d/`:

1. `01-citas.sql` (`./citas.sql`): crea extensión, tablas, índices, funciones, trigger, usuario `robotin_citas`, permisos y políticas RLS.
2. `02-configurar-usuario.sh`: asigna la contraseña de `robotin_citas` a partir de `CITAS_APP_PASSWORD`.

Si necesitas reinicializar desde cero (borrando datos locales):

```bash
docker compose down -v
docker compose up -d
```

Si ejecutas `citas.sql` manualmente contra otra instancia de PostgreSQL (con un usuario administrador), asigna después la contraseña del rol de aplicación desde una variable de entorno:

```bash
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f citas.sql
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v app_password="$CITAS_APP_PASSWORD" \
  -c "SELECT format('ALTER ROLE robotin_citas WITH PASSWORD %L', :'app_password') \gexec"
```

## 3. Ejecutar las pruebas

Con el contenedor en ejecución, ejecuta toda la suite de pruebas con:

```bash
docker compose exec -T citas-db bash /tests/ejecutar_pruebas.sh
```

La suite ejecuta en orden:

1. Carga de datos ficticios (`tests/datos_prueba.sql`).
2. Verificación de tablas, extensión `btree_gist`, zona horaria, atributos de `robotin_citas` y restricciones de integridad (`tests/01_pruebas_estructura_e_integridad.sql`).
3. Pruebas de permisos mínimos, denegación sin contexto, aislamiento por rol (`cliente`, `farmaceutico`, `gerente`), bloqueo de campos no autorizados, rechazo de traslapes y liberación de horarios cancelados, **conectado exclusivamente como `robotin_citas`** (`tests/02_pruebas_rls_y_exclusion.sql`).
4. Pruebas de concurrencia real con dos sesiones simultáneas de `robotin_citas` reservando el mismo horario en la misma sucursal y en sucursales distintas (`tests/03_prueba_concurrencia.sh`).
5. Limpieza automática de los datos ficticios al finalizar.

## 4. Prevención de reservas duplicadas (exclusión GiST)

La tabla `cita` utiliza la extensión `btree_gist` y la restricción `excl_cita_sin_traslape_sucursal`:

```sql
EXCLUDE USING gist (
  sucursal_id WITH =,
  tstzrange(fecha_inicio, fecha_fin, '[)') WITH &&
) WHERE (estado <> 'cancelada')
```

- **Misma sucursal y horario traslapado**: se rechaza con `SQLSTATE 23P01` (`exclusion_violation`), incluso bajo transacciones concurrentes.
- **Sucursales distintas**: `sucursal_id WITH =` no coincide, por lo que dos citas simultáneas en sucursales diferentes se permiten.
- **Citas consecutivas**: el rango semiabierto `[)` excluye el extremo superior (`fecha_fin`), por lo que `[09:00, 09:30)` y `[09:30, 10:00)` no se traslapan.
- **Citas canceladas**: la cláusula parcial `WHERE (estado <> 'cancelada')` excluye del índice las citas canceladas y libera inmediatamente el horario para nuevas reservas.

## 5. Seguridad a nivel de filas (RLS) y control de cambios

- El usuario `robotin_citas` no es superusuario, no posee `BYPASSRLS` y no es propietario de ninguna tabla.
- Tiene permiso `SELECT` en `servicio` y `horario_atencion`, y `SELECT, INSERT, UPDATE` en `cita`. No tiene permiso `DELETE` (se prohíben eliminaciones físicas).
- La tabla `cita` tiene `ENABLE ROW LEVEL SECURITY` y `FORCE ROW LEVEL SECURITY`.
- Cuando las variables de sesión no están definidas o contienen valores inválidos, las funciones auxiliares (`app_rol_actual`, `app_cliente_id_actual`, `app_sucursal_id_actual`) devuelven `NULL` y todas las políticas deniegan el acceso sin provocar errores de conversión de tipo.
- Un trigger `BEFORE UPDATE` (`validar_actualizacion_cita`) complementa las políticas RLS para impedir cambios de campos no autorizados y transiciones inválidas de estado:
  - **`cliente`**: consulta únicamente sus citas, inserta citas a su nombre en estado `programada` y solo puede cancelar (`programada` -> `cancelada`) sus propias citas sin alterar horario, identidad, servicio, sucursal, asistencia ni el evento de Google Calendar.
  - **`farmaceutico`**: consulta, registra, cancela y marca asistencia (`completada` con `asistencia = true`, `no_asistio` con `asistencia = false`) únicamente sobre citas de su sucursal, sin poder reasignar `cliente_id` ni `sucursal_id` ni modificar citas finalizadas o canceladas.
  - **`gerente`**: consulta citas de todas las sucursales en modo de solo lectura.

## 6. Variables de sesión para el futuro servidor MCP

El servidor MCP deberá conectarse con el usuario `robotin_citas` y establecer estas variables locales dentro de cada transacción a partir de los claims del JWT validado (nunca desde argumentos enviados por el modelo de lenguaje):

| Variable | Valores válidos | Uso por rol |
| --- | --- | --- |
| `app.rol` | `cliente`, `farmaceutico`, `gerente` | Obligatoria en toda transacción |
| `app.cliente_id` | Entero positivo (`BIGINT`) | Obligatoria cuando `app.rol = 'cliente'` |
| `app.sucursal_id` | Entero positivo (`BIGINT`) | Obligatoria cuando `app.rol = 'farmaceutico'` |

Ejemplo de patrón transaccional esperado:

```sql
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '101';
SELECT id, servicio_id, sucursal_id, fecha_inicio, fecha_fin, estado, asistencia
FROM public.cita
ORDER BY fecha_inicio;
COMMIT;
```

El uso de `SET LOCAL` garantiza que el contexto expire automáticamente al concluir la transacción y evita fugas entre solicitudes en pools de conexiones.
