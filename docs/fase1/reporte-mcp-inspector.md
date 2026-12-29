# Reporte de MCP Inspector

Este documento reúne la configuración para abrir cada uno de los cinco servidores MCP en **MCP Inspector** y el registro de sus `tools`, `resources` y `prompts`.

## Comando general para abrir MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

En la interfaz web del inspector:
1. Selecciona **Transport Type**: `Streamable HTTP`.
2. Ingresa la URL del servidor (`/mcp`).
3. En **Authentication / Headers**, agrega `Authorization: Bearer <JWT_VALIDO>`.

## Servidores

| Servidor | URL en Inspector | Qué verificar en la captura |
| :--- | :--- | :--- |
| `medicina-mcp` | `http://localhost:8001/mcp` | Tools de interacciones/síntomas, resources y prompt médico. |
| `soporte-mcp` | `http://localhost:8002/mcp` | Tool de búsqueda RAG y resources de políticas/catálogo. |
| `marketing-mcp` | `http://localhost:8003/mcp` | Tools de clustering, abandono (ONNX) y recomendaciones (FP-Growth). |
| `base-datos-mcp` | `http://localhost:8004/mcp` | Tool `ejecutar_sql` (solo `SELECT`) y resource de esquema. |
| `citas-mcp` | `http://localhost:8005/mcp` | Tools de disponibilidad, agendar, listar y cancelar citas. |

![](/img/mpcInsp.png)
