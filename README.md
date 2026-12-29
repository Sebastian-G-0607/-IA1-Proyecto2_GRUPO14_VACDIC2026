# Robotín — Asistente Farmacéutico Multi-MCP e Inteligencia de Negocios

Sistema de atención y análisis para farmacia compuesto por el orquestador **Robotín**, cinco servidores **MCP** especializados, control de permisos en tres capas y un pipeline de Machine Learning con publicación de artefactos ONNX/JSON.

## Estructura del repositorio

- `robotin/`: Orquestador principal, interfaz web, autenticación y configuración (`roles.yaml`, `servers.yaml`).
- `medicina-mcp/`: Servidor MCP de orientación médica con base de conocimiento en Prolog.
- `soporte-mcp/`: Servidor MCP de soporte y políticas con RAG sobre `pgvector`.
- `marketing-mcp/`: Servidor MCP de segmentación RFM, predicción de abandono (ONNX) y reglas de asociación.
- `base-datos-mcp/`: Servidor MCP de consultas `SELECT` de solo lectura sobre PostgreSQL.
- `citas-mcp/`: Servidor MCP de agendamiento de citas (PostgreSQL + Google Calendar).
- `limpieza-datos/`, `clasificacion-abandono/`, `reglas-asociacion/`, `ml-pipeline/`: Módulos de limpieza, entrenamiento, evaluación y publicación de modelos en `models/`.
- `docs/`: Documentación técnica, manuales y reportes del proyecto.

## Cómo levantar el proyecto

1. **Base de datos y `base-datos-mcp`:**
   ```bash
   cd base-datos-mcp
   cp .env.example .env   # Configurar contraseñas y llaves públicas
   docker compose up -d --build
   ```
2. **Servidores MCP (`medicina`, `soporte`, `marketing`, `citas`):**
   Configurar el `.env` de cada carpeta a partir de su `.env.example` y levantar con Docker o su runtime local (por ejemplo en `marketing-mcp`: `npm install && npm run dev`).
3. **Orquestador (`robotin`):**
   Configurar `roles.yaml`, `servers.yaml` y `.env`, y levantar el servicio web.

## Servidores MCP

| Servidor | Lenguaje | Puerto | Endpoint | Variables de entorno clave | Pruebas |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `medicina-mcp` | Python | `8001` | `/mcp` | `PORT`, `JWT_PUBLIC_KEY*` | `pytest` |
| `soporte-mcp` | Go / Python | `8002` | `/mcp` | `PORT`, `DATABASE_URL`, `JWT_PUBLIC_KEY*` | `pytest` / `go test ./...` |
| `marketing-mcp` | TypeScript | `8003` | `/mcp` | `PORT`, `DB_MCP_URL`, `MODELS_DIR`, `JWT_PUBLIC_KEY*`, `SERVICE_JWT_PRIVATE_KEY*` | `npm test` |
| `base-datos-mcp` | Go | `8004` | `/mcp` | `DB_HOST`, `DB_PORT`, `DB_NAME`, `JWT_ISSUER`, `JWT_PUBLIC_KEY*` | `go test ./...` |
| `citas-mcp` | Python / Go | `8005` | `/mcp` | `PORT`, `DATABASE_URL`, `GOOGLE_CALENDAR_*`, `JWT_PUBLIC_KEY*` | `pytest` / `go test ./...` |

**Probar cualquier servidor con MCP Inspector:**
```bash
npx @modelcontextprotocol/inspector
```
Selecciona transporte `Streamable HTTP`, ingresa `http://localhost:<PUERTO>/mcp` y agrega el header `Authorization: Bearer <JWT>`.

## Documentación y reportes

- **General**
  - [Manual de usuario](docs/general/manual-usuario.md)
  - [Manual técnico](docs/general/manual-tecnico.md)
  - [Despliegue, gestión en GitHub y distribución grupal](docs/general/despliegue-y-github.md)
- **Fase 1**
  - [Configuración de Robotín y permisos en tres capas](docs/fase1/robotin-y-permisos.md)
  - [Catálogo y decisiones de los servidores MCP](docs/fase1/servidores-mcp.md)
  - [Reporte de MCP Inspector](docs/fase1/reporte-mcp-inspector.md)
  - [Reporte de evaluación del agente](docs/fase1/reporte-evaluacion-agente.md)
- **Fase 2**
  - [Limpieza de datos y pipeline parametrizado](docs/fase2/limpieza-y-pipeline.md)
  - [Reporte de BI, modelos de ML y decisiones de negocio](docs/fase2/modelos-bi-y-decisiones.md)
  - [Reporte HTML completo del pipeline](ml-pipeline/reportes/reporte_pipeline_completo.html)
  - [Reporte HTML de reglas de asociación](ml-pipeline/reportes/reporte_reglas.html)
- **Video demostrativo**
  - [Carpeta de Google Drive con el video demostrativo](https://drive.google.com/drive/folders/1TUKCpR3xIuRNXXm6OWE_g7oLuU3IK3WM?usp=sharing)
