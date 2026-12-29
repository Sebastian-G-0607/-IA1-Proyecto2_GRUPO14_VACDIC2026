# Configuración de Robotín y permisos en tres capas

## 1. Configuración de Robotín

- **`robotin/config/roles.yaml`**: define qué tarjetas MCP y qué herramientas específicas puede invocar cada rol (`cliente`, `farmaceutico`, `gerente`).
- **`robotin/config/servers.yaml`**: almacena las direcciones URL (`/mcp`) de los cinco servidores MCP (locales o por IP de Tailscale).
- **Filtro por rol y token firmado:** antes de enviar una petición al modelo o a un servidor MCP, Robotín filtra el catálogo de herramientas según el rol autenticado y firma un **JWT RS256** (`iss: robotin-mcp-client`) con los claims `sub`, `rol`, `cliente_id` y `sucursal_id`.

## 2. Permisos en tres capas

La seguridad no depende de instrucciones en el *prompt*, sino de controles técnicos en tres capas independientes:

1. **Capa 1 — Robotín (Orquestador):** filtra las herramientas disponibles por rol antes de exponerlas al LLM y emite el JWT firmado.
2. **Capa 2 — Servidores MCP:** cada servidor valida la firma RS256 del JWT, verifica `iss` y `exp`, y restringe cada `tool` al rol autorizado. Si un `cliente` intenta invocar una herramienta de `gerente`, el servidor responde con error de autorización.
3. **Capa 3 — PostgreSQL (`roles.sql` y `citas.sql`):**
   - `base-datos-mcp` se conecta usando un rol de PostgreSQL distinto según el rol del JWT (`robotin_cliente`, `robotin_farmaceutico`, `robotin_gerente`).
   - En `base-datos-mcp/roles.sql`, `robotin_cliente` solo tiene `SELECT` sobre `vista_catalogo_publico`, mientras `robotin_gerente` tiene `SELECT` sobre las tablas de negocio (con `REVOKE ALL ON usuario_app`).
   - En `citas-mcp` (`citas.sql`), Row-Level Security (RLS) garantiza que un cliente solo lea o modifique sus propias citas (`cliente_id = current_setting(...)`).

## 3. Matriz de permisos por rol

| Capacidad / Recurso | `cliente` | `farmaceutico` | `gerente` |
| :--- | :---: | :---: | :---: |
| Catálogo público y precios | Sí | Sí | Sí |
| Soporte (RAG políticas/catálogo) | Sí | Sí | Sí |
| Medicina (Prolog interacciones/síntomas) | Sí (con aviso médico) | Sí | Sí |
| Citas propias (ver/agendar/cancelar) | Sí (solo las suyas) | Sí (sucursal) | Sí |
| Inventario y ventas por sucursal | No | Sí (su sucursal) | Sí (todas) |
| Predicción de abandono y reglas de negocio | No (solo recomendaciones) | Limitado | Sí (completo) |
| Consultas SQL directas (`base-datos-mcp`) | Solo `vista_catalogo_publico` | Tablas operativas | Todas (excepto `usuario_app`) |
