# soporte-mcp

Servidor MCP del **Módulo 3 · Tarjeta de Soporte al cliente (RAG)** (Integrante 1). Implementado en **Go 1.25** con el SDK oficial de MCP (`github.com/modelcontextprotocol/go-sdk/mcp`), embeddings locales vía **Ollama** (`nomic-embed-text`) e índice vectorial persistido en archivos (`data/index.json`), sin conexión a base de datos.

## Capacidades MCP
- **Tools (4):** `buscar_producto`, `consultar_precio`, `consultar_politica`, `reindexar_catalogo` (exclusiva para rol `gerente`)
- **Resources (3):** `soporte://indice`, `soporte://documentos`, `soporte://documentos/{id}`
- **Prompts (2):** `atencion_cliente`, `comparar_productos`

## Pruebas y comandos
```powershell
go test -v -race ./...
# Reindexar catálogo manualmente por CLI (calificación en vivo):
go run ./cmd/soporte-mcp reindex --dir ./docs
# Iniciar servidor Streamable HTTP (:8002/mcp):
go run ./cmd/soporte-mcp serve
```
