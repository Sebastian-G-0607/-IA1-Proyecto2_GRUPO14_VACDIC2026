# Servidor MCP y Base de Datos de Citas (`citas-mcp`)

Módulo independiente de gestión de citas para el asistente inteligente de farmacia **Robotín**. Incluye:

- **PostgreSQL 16** con esquema aislado (`servicio`, `horario_atencion`, `cita`), exclusión GiST contra traslapes, usuario de aplicación `robotin_citas` y seguridad a nivel de filas (RLS).
- **Servidor MCP en Python** con transporte **Streamable HTTP** en `/mcp` (puerto predeterminado `8005`), autenticación **JWT RS256** (solo clave pública), validación de `Origin`, autorización por rol, integración con **PostgreSQL** (`psycopg`) y **Google Calendar API** (cuenta de servicio).

Todas las operaciones de fechas y horarios utilizan la zona horaria `America/Guatemala`.

## Estructura del módulo

- `citas.sql`: esquema PostgreSQL, extensión `btree_gist`, restricción de exclusión, función controlada `obtener_bloques_ocupados_sucursal`, trigger de integridad y políticas RLS.
- `docker-compose.yml`: servicios `citas-db` (PostgreSQL 16 en puerto `5433`) y `citas-mcp` (servidor MCP en puerto `8005`).
- `Dockerfile`, `requirements.txt`, `pyproject.toml`: empaquetado e instalación de dependencias Python.
- `.env.example`: plantilla de variables de entorno sin secretos.
- `src/citas_mcp/`:
  - `config.py`: carga y validación de configuración.
  - `modelos.py`: modelos de dominio y errores controlados.
  - `autenticacion.py`: validación JWT RS256, contrato de claims, validación de `Origin` y contexto por solicitud.
  - `base_datos.py`: pool `psycopg` conectado exclusivamente como `robotin_citas` con contexto transaccional `SET LOCAL`.
  - `google_calendar.py`: cliente oficial de Google Calendar v3 mediante cuenta de servicio.
  - `servicio_citas.py`: lógica de negocio, disponibilidad combinada, validaciones, consistencia y compensación.
  - `mcp_servidor.py`: registro de herramientas, recursos, plantillas y prompts con control de acceso por rol.
  - `app.py`: aplicación ASGI Streamable HTTP (`/mcp`) con middleware de seguridad.
- `tests/`: pruebas SQL/concurrencia de PostgreSQL y suite `pytest` (unitarias, negocio/RLS, concurrencia e integración con cliente MCP real).

## 1. Configuración de variables de entorno

1. Desde `citas-mcp/`, crea `.env` a partir de la plantilla:

   ```bash
   cp .env.example .env
   ```

   En PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Completa las variables en `.env`:

   | Variable | Descripción | Valor por defecto |
   | --- | --- | --- |
   | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Credenciales administrativas para inicializar PostgreSQL | `robotin_citas_db` / `citas_admin` |
   | `CITAS_APP_USER`, `CITAS_APP_PASSWORD` | Usuario de aplicación utilizado por el servidor MCP | `robotin_citas` |
   | `CITAS_DB_PORT` | Puerto PostgreSQL expuesto en el host | `5433` |
   | `MCP_PORT` | Puerto HTTP del servidor MCP | `8005` |
   | `MCP_JSON_RESPONSE` | Devuelve respuestas `application/json` en Streamable HTTP (`true` para compatibilidad sin SSE) | `true` |
   | `MCP_ALLOWED_ORIGINS` | Lista separada por comas de encabezados `Origin` permitidos | `http://localhost:6274,http://127.0.0.1:6274,http://localhost:8501,http://127.0.0.1:8501` |
   | `JWT_PUBLIC_KEY_PATH` / `JWT_PUBLIC_KEY_PEM` | Clave pública RSA (PEM) para verificar tokens RS256 | `/app/secrets/jwt_public.pem` |
   | `JWT_ISSUER` | Emisor esperado en el claim `iss` (validación obligatoria) | `robotin-mcp-client` |
   | `JWT_AUDIENCE` | Claim `aud` opcional; vacío porque el contrato actual no incluye `aud` | *(vacío)* |
   | `GOOGLE_CALENDAR_CREDENTIALS_PATH` / `GOOGLE_CALENDAR_CREDENTIALS_JSON` | Credenciales JSON de la cuenta de servicio | *(requerido para Google real)* |
   | `GOOGLE_CALENDAR_SUCURSALES_JSON` / `GOOGLE_CALENDAR_SUCURSALES_PATH` | Mapeo JSON `{"1": "cal-id-1", "2": "cal-id-2"}` | *(al menos 2 sucursales)* |
   | `POLITICA_CANCELACION_HORAS_MINIMAS` | Anticipación mínima (horas) exigida para cancelar | `2` |

> Los archivos `.env`, `*.pem`, `*.key`, `secrets/`, `keys/`, `credentials*.json` y `*service*account*.json` están excluidos de Git mediante `.gitignore`. No guardes claves privadas ni credenciales reales en el repositorio.

### Contrato JWT (RS256)

El servidor exige el encabezado `Authorization: Bearer <token>` firmado con **RS256** (cualquier otro algoritmo o `typ` distinto de `JWT` se rechaza con HTTP `401`).

**Encabezado requerido:**

- `alg`: `RS256`
- `typ`: `JWT`

**Claims obligatorios del payload:**

- `sub`: identificador del usuario (cadena no vacía).
- `username`: nombre de usuario (cadena no vacía).
- `role`: `cliente`, `farmaceutico` o `gerente` (se mapea internamente a `app.rol` en PostgreSQL sin alterar las políticas RLS).
- `cliente_id`: entero positivo o `null` (obligatorio y entero positivo cuando `role = "cliente"`).
- `sucursal_id`: entero positivo o `null` (obligatorio y entero positivo cuando `role = "farmaceutico"`).
- `exp`: expiración como timestamp Unix.
- `iat`: fecha de emisión como timestamp Unix.
- `nbf`: inicio de vigencia como timestamp Unix (se rechazan tokens con `nbf` futuro).
- `iss`: emisor exacto configurado en `JWT_ISSUER` (`robotin-mcp-client`).
- `jti`: identificador único del token en formato UUID v4.

El contrato actual no incluye el claim `aud`; por ello `JWT_AUDIENCE` permanece vacío y no se exige audience salvo que se configure explícitamente. Para el rol `gerente`, tanto `cliente_id` como `sucursal_id` pueden ser `null`. Nunca se usan `sub` ni `username` como sustitutos de `cliente_id` o `sucursal_id`.

## 2. Configuración de Google Calendar

Para conectar calendarios reales por sucursal:

1. En Google Cloud Console, crea o selecciona un proyecto y habilita **Google Calendar API**.
2. Crea una **Cuenta de servicio** y descarga su clave en formato JSON (guárdala fuera del control de versiones, por ejemplo en `citas-mcp/secrets/google-service-account.json`).
3. En Google Calendar, crea un calendario independiente por cada sucursal (por ejemplo, Sucursal 1 y Sucursal 2).
4. En **Configuración y uso compartido** de cada calendario:
   - Comparte el calendario con el correo de la cuenta de servicio (`...@...iam.gserviceaccount.com`) con permiso **Hacer cambios en eventos**.
   - Copia el **ID del calendario** (`...@group.calendar.google.com`).
5. Coloca `jwt_public.pem` y `google-service-account.json` dentro de `citas-mcp/secrets/` (carpeta excluida de Git y Docker, montada automáticamente en modo solo lectura en `/app/secrets` por `docker-compose.yml`) y registra los IDs de calendario en `GOOGLE_CALENDAR_SUCURSALES_JSON` dentro de `.env`.

## 3. Levantar los contenedores

Desde `citas-mcp/`:

```bash
docker compose up -d --build
docker compose ps
```

El contenedor `robotin-citas-db` inicializa automáticamente `citas.sql` y la contraseña de `robotin_citas` en el primer arranque sobre un volumen limpio. El contenedor `robotin-citas-mcp` queda escuchando en `http://localhost:8005/mcp`.

Para cargar servicios y horarios ficticios iniciales para las sucursales `1` y `2` sin eliminar datos existentes:

```bash
docker compose exec -T citas-db bash -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /tests/datos_locales_sucursales.sql'
```

Para detener los contenedores conservando los volúmenes y datos de PostgreSQL:

```bash
docker compose stop
```

Para reinicializar PostgreSQL desde cero (borrando datos locales):

```bash
docker compose down -v
docker compose up -d --build
```

## 4. Ejecutar las pruebas

### Pruebas de base de datos (integridad, exclusión GiST, RLS y concurrencia)

Con `citas-db` en ejecución:

```bash
docker compose exec -T citas-db bash /tests/ejecutar_pruebas.sh
```

### Pruebas automatizadas con pytest (PostgreSQL real + calendario simulado + cliente MCP)

No requieren credenciales reales de Google ni claves privadas persistentes (generan un par RSA efímero en memoria):

```bash
docker compose up -d --wait citas-db
docker compose run --rm \
  -e POSTGRES_USER=citas_admin \
  -e POSTGRES_PASSWORD=<POSTGRES_PASSWORD_DE_TU_ENV> \
  citas-mcp pytest -v
```

La suite cubre:

- Validación de JWT (válido, ausente, alterado, otra firma, expirado, algoritmo inválido, claims faltantes) y encabezado `Origin`.
- Descubrimiento y autorización por rol de las 7 herramientas, 2 recursos, 1 plantilla de recurso y 2 prompts sobre **Streamable HTTP** con un cliente MCP real.
- Servicios, disponibilidad combinada (horarios, PostgreSQL sin exponer datos ajenos y `freebusy`), agendamiento, prevención de duplicados y concurrencia real.
- Prevención de suplantación por `cliente_id`, aislamiento por sucursal de `farmaceutico` y solo lectura global de `gerente`.
- Cancelación con política de anticipación, registro de asistencia, reversión y compensación ante fallos de Google Calendar, y aislamiento de contexto RLS entre transacciones en conexiones reutilizadas.

## 5. Conexión mediante MCP Inspector

1. Asegúrate de que el origen de MCP Inspector (`http://localhost:6274`) esté incluido en `MCP_ALLOWED_ORIGINS`.
2. Inicia MCP Inspector:

   ```bash
   npx @modelcontextprotocol/inspector
   ```

3. Configura la conexión en la interfaz web:
   - **Transport Type**: `Streamable HTTP`
   - **URL**: `http://localhost:8005/mcp`
   - **Custom Headers**: `Authorization: Bearer <TOKEN_JWT_RS256_VALIDO>`
4. Haz clic en **Connect** y verifica cada sección según el rol del token:
   - **Tools**: consulta y ejecuta las herramientas visibles (`listar_servicios`, `consultar_disponibilidad`, `agendar_cita`, `mis_citas`, `cancelar_cita`, `agenda_sucursal`, `registrar_asistencia`). Si intentas ejecutar directamente una herramienta fuera de tu rol, el servidor devolverá error de autorización.
   - **Resources / Resource Templates**: lee `citas://servicios`, `citas://politica-cancelacion` y (para farmacéutico/gerente) `citas://agenda/{sucursal}/{fecha}`.
   - **Prompts**: prueba `agendar_guiado` (cliente/farmacéutico) y `resumen_agenda` (farmacéutico/gerente).

## 6. Capacidades MCP e integración con Robotín

### Matriz de permisos por rol

| Capacidad | Tipo | Cliente | Farmacéutico | Gerente | Modifica datos |
| --- | --- | :---: | :---: | :---: | :---: |
| `listar_servicios` | Herramienta | Sí | Sí | Sí | No |
| `consultar_disponibilidad` | Herramienta | Sí | Sí | Sí | No |
| `agendar_cita` | Herramienta | Sí (propio) | Sí (su sucursal) | No | **Sí** |
| `mis_citas` | Herramienta | Sí | No | No | No |
| `cancelar_cita` | Herramienta | Sí (propia) | Sí (su sucursal) | No | **Sí** |
| `agenda_sucursal` | Herramienta | No | Sí (su sucursal) | Sí (todas) | No |
| `registrar_asistencia` | Herramienta | No | Sí (su sucursal) | No | **Sí** |
| `citas://servicios` | Recurso | Sí | Sí | Sí | No |
| `citas://politica-cancelacion` | Recurso | Sí | Sí | Sí | No |
| `citas://agenda/{sucursal}/{fecha}` | Plantilla | No | Sí (su sucursal) | Sí (todas) | No |
| `agendar_guiado(servicio)` | Prompt | Sí | Sí | No | No |
| `resumen_agenda(sucursal, fecha)` | Prompt | No | Sí (su sucursal) | Sí (todas) | No |

### Pautas de integración con el cliente Robotín

1. **Autenticación**: Robotín firma el JWT con su clave privada RSA (`RS256`) y envía `Authorization: Bearer <jwt>` en cada solicitud a `http://<host>:8005/mcp`. Este servidor solo conoce la clave pública correspondiente.
2. **Confirmación de escritura**: las herramientas mutadoras (`agendar_cita`, `cancelar_cita`, `registrar_asistencia`) declaran `ToolAnnotations(readOnlyHint=False)` (y `destructiveHint=True` en `cancelar_cita`), permitiendo que Robotín solicite confirmación explícita al usuario antes de ejecutarlas.
3. **Política de cancelación**: valor predeterminado de `2` horas antes del inicio, configurable mediante `POLITICA_CANCELACION_HORAS_MINIMAS` y consultable en tiempo de ejecución desde `citas://politica-cancelacion`.
4. **Seguridad en PostgreSQL**: cada transacción establece `SET LOCAL app.rol`, `app.cliente_id` y `app.sucursal_id` con valores derivados únicamente del JWT validado. La disponibilidad consulta únicamente intervalos ocupados mediante `obtener_bloques_ocupados_sucursal` sin exponer datos personales de terceros.

## 7. Configuración local de credenciales (fuera del repositorio)

Para ejecutar el entorno completo con integración real, cada entorno local debe aportar fuera de Git:

- `citas-mcp/.env` a partir de `.env.example` con contraseñas locales y el mapeo `GOOGLE_CALENDAR_SUCURSALES_JSON`.
- `citas-mcp/secrets/jwt_public.pem` con la clave pública RSA del cliente Robotín.
- `citas-mcp/secrets/google-service-account.json` con las credenciales de la cuenta de servicio de Google Cloud y los calendarios compartidos por sucursal.
- El catálogo definitivo de `servicio` y `horario_atencion` en PostgreSQL.
