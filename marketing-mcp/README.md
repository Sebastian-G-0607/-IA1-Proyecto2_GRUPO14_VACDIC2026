# marketing-mcp

Servidor MCP de Marketing de la farmacia (Tarjeta 3 / Modulo 4) implementado en TypeScript sobre Node.js 22 con el SDK oficial `@modelcontextprotocol/sdk` y transporte **Streamable HTTP stateless** en `:8003/mcp`.

## Arquitectura

- **Autenticacion RS256 doble tramo:**
  - Entrante: valida `Origin` (`403`) y JWT RS256 (`401`, `WWW-Authenticate: Bearer`) con `JWT_PUBLIC_KEY` / `JWT_PUBLIC_KEY_PATH` y `JWT_ISSUER`.
  - Saliente: firma JWT de servicio RS256 con `kid: robotin-mcp-marketing` y `role: gerente` para consultar `base-datos-mcp` (`:8004/mcp`) mediante la tool `consultar`.
- **RBAC Capa 2 (descubrimiento y ejecucion):**
  - `cliente` y `farmaceutico`: exclusivamente `productos_relacionados`.
  - `gerente`: 8 tools, 5 resources y 3 prompts.
- **Analitica Fase 1:** K-means multi-start (`ml-kmeans`) sobre variables escaladas Z-score, seleccion de `k` por metodo del codo (Kneedle) y coeficiente de silueta, nombrado dinamico, propuestas de campana protegidas por margen (`0%` descuento en medicamentos con receta) e invalidacion automatica por huella `(COUNT(*), MAX(fecha), COUNT(cliente_id))`.
- **Modelos Fase 2 (sin reentrenamiento en tools):** carga unica al inicio desde `MODELS_DIR`:
  - `models/abandono/model.onnx` + `metrics.json` (`onnxruntime-node`, explicabilidad local por perturbacion).
  - `models/reglas/rules.json` + `metrics.json` (reglas de asociacion con filtrado *fail-closed* para el rol `cliente`).
  - Si `MODELS_DIR` no contiene los artefactos, el servidor arranca en modo degradado Fase 1.

## Capacidades MCP

- **Tools (8):** `evaluar_k`, `segmentar_clientes`, `describir_segmento`, `segmento_de_cliente`, `riesgo_abandono`, `clientes_en_riesgo`, `productos_relacionados`, `proponer_campana`.
- **Resources (5):** `marketing://variables`, `marketing://segmentacion/actual`, `marketing://segmentos/{id}`, `marketing://modelos/abandono`, `marketing://reglas-asociacion`.
- **Prompts (3):** `plan_de_campanas(mes)`, `explicar_segmentacion()`, `plan_de_retencion(segmento_id?)`.

## Variables de entorno

Ver [.env.example](./.env.example) para la lista completa:

| Variable | Por defecto | Descripcion |
| :--- | :--- | :--- |
| `HOST` / `PORT` / `MCP_PATH` | `0.0.0.0` / `8003` / `/mcp` | Endpoint Streamable HTTP (`GET /health` publico). |
| `MCP_JSON_RESPONSE` | `true` | `true` para `application/json`; `false` para SSE. |
| `ALLOWED_ORIGINS` | `http://localhost:*,http://127.0.0.1:*,http://[::1]:*` | Lista CSV con comodin de puerto `:*`. |
| `JWT_PUBLIC_KEY` / `JWT_PUBLIC_KEY_PATH` | *(obligatorio uno)* | Clave publica RS256 para tokens de Robotin. |
| `JWT_ISSUER` / `JWT_LEEWAY_SECONDS` | `robotin-mcp-client` / `30` | Emisores permitidos (CSV) y tolerancia de reloj. |
| `SERVICE_JWT_PRIVATE_KEY` / `SERVICE_JWT_PRIVATE_KEY_PATH` | *(obligatorio uno)* | Clave privada RS256 para firmar llamadas a `base-datos-mcp`. |
| `SERVICE_JWT_KID` / `SERVICE_JWT_ISSUER` | `robotin-mcp-marketing` | Header `kid` y claim `iss` salientes. |
| `SERVICE_JWT_AUDIENCE` / `SERVICE_JWT_TTL_SECONDS` | `""` / `300` | Claim `aud` y vigencia en segundos. |
| `DB_MCP_URL` / `DB_MCP_TIMEOUT_MS` / `DB_PAGE_SIZE` | `http://localhost:8004/mcp` / `10000` / `500` | Conexion y paginacion hacia `base-datos-mcp`. |
| `MODELS_DIR` | `./models` | Directorio raiz con `abandono/` y `reglas/`. |

## Ejecucion local

```bash
cd marketing-mcp
npm ci
npm run build
npm start
```

Desarrollo con recarga:

```bash
npm run dev
```

## Ejecucion con Docker

La imagen usa `node:22-bookworm-slim` (`glibc`, requerido por los binarios nativos de `onnxruntime-node`) y corre como usuario no-root `node`:

```bash
cd marketing-mcp
docker build -t marketing-mcp:latest .
docker run --rm -p 8003:8003 \
  -e JWT_PUBLIC_KEY_PATH=/app/keys/public.pem \
  -e SERVICE_JWT_PRIVATE_KEY_PATH=/app/keys/service-private.pem \
  -e DB_MCP_URL=http://host.docker.internal:8004/mcp \
  -v /ruta/a/llaves:/app/keys:ro \
  -v $(pwd)/models:/app/models:ro \
  marketing-mcp:latest
```

Verificacion de salud:

```bash
curl -s http://localhost:8003/health
```

## Pruebas y cobertura

```bash
cd marketing-mcp
npm run typecheck
npm run build
npm run test:coverage
```

## Prueba con MCP Inspector

1. Inicia `marketing-mcp` en `http://localhost:8003/mcp` y genera un JWT RS256 valido firmado con la clave privada correspondiente a `JWT_PUBLIC_KEY` (`iss: robotin-mcp-client`, `role: gerente`, `exp` vigente).
2. Abre MCP Inspector:

```bash
npx @modelcontextprotocol/inspector
```

3. En la interfaz web de Inspector (`http://localhost:6274`, ya permitido en `ALLOWED_ORIGINS`):
   - **Transport Type:** `Streamable HTTP`
   - **URL:** `http://localhost:8003/mcp`
   - **Authentication / Headers:** `Authorization: Bearer <JWT>`
4. Conecta y verifica:
   - Listado de las 8 tools, 5 resources y 3 prompts (o solo `productos_relacionados` con un JWT de `cliente` / `farmaceutico`).
   - Invocacion valida (p. ej. `evaluar_k` con `k_min: 2, k_max: 6`) e invalida (p. ej. `evaluar_k` con `k_min: 6, k_max: 3`).
   - Lectura de `marketing://variables` o `marketing://segmentacion/actual`.
   - Obtencion del prompt `plan_de_campanas` con `{ "mes": "Enero 2027" }`.
