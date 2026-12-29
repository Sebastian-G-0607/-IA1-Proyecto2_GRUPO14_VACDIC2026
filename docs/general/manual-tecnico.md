# Manual técnico

## 1. Arquitectura y despliegue

El sistema se compone de un agente orquestador (**Robotín**) conectado por HTTP/JSON-RPC (`/mcp`) a cinco servidores MCP especializados, respaldados por PostgreSQL y modelos locales.

| Componente | Lenguaje / Runtime | Puerto | Endpoint | Función principal |
| :--- | :--- | :--- | :--- | :--- |
| `robotin` | Python | 8000 / Web | N/A | Orquestador, UI, autenticación y filtrado de tools por rol. |
| `medicina-mcp` | Python | 8001 | `/mcp` | Base de conocimiento Prolog e interacciones medicamentosas. |
| `soporte-mcp` | Go / Python | 8002 | `/mcp` | RAG sobre políticas y catálogo usando `pgvector`. |
| `marketing-mcp` | TypeScript (Node 22+) | 8003 | `/mcp` | Clustering, predicción de abandono (ONNX) y reglas de asociación. |
| `base-datos-mcp` | Go | 8004 | `/mcp` | Consultas `SELECT` de solo lectura sobre PostgreSQL (`farmacia`). |
| `citas-mcp` | Python / Go | 8005 | `/mcp` | Gestión de citas en PostgreSQL y Google Calendar. |
| `farmacia-db` | PostgreSQL 16 + pgvector | 5432 | TCP | Base de datos transaccional, usuarios, citas y vectores. |

La comunicación entre máquinas del grupo se realiza mediante la red privada **Tailscale** (`100.x.x.x`).

## 2. Diagrama de secuencia (encadenamiento de herramientas)

Ejemplo: Un cliente pregunta *"¿Qué otros productos suele comprar la gente junto con vitamina C?"*.

```mermaid
sequenceDiagram
    participant U as Usuario (cliente15)
    participant R as Robotín
    participant M as marketing-mcp (8003)
    participant D as base-datos-mcp (8004)
    participant DB as PostgreSQL (5432)

    U->>R: Pregunta por productos relacionados a vitamina C
    R->>R: Valida rol (cliente) y firma JWT (iss=robotin-mcp-client)
    R->>M: POST /mcp (tool: recomendar_productos) + JWT
    M->>M: Verifica manifest.json y reglas FP-Growth cargadas
    M->>M: Firma JWT de servicio (iss=robotin-mcp-marketing)
    M->>D: POST /mcp (tool: ejecutar_sql) + JWT servicio
    D->>D: Valida que sea SELECT y usa rol robotin_cliente
    D->>DB: SELECT stock/disponibilidad en farmacia
    DB-->>D: Filas disponibles
    D-->>M: Inventario actualizado
    M-->>R: Recomendaciones filtradas por stock
    R-->>U: Respuesta final en lenguaje natural
```

## 3. Catálogo resumido, SQL y permisos

El detalle completo de `tools`, `resources`, `prompts` y sus esquemas JSON se encuentra en [docs/fase1/servidores-mcp.md](../fase1/servidores-mcp.md).

- **Lenguaje SQL por servidor:**
  - `base-datos-mcp`: ejecuta únicamente sentencias `SELECT` dentro de transacciones `READ ONLY` (`SET TRANSACTION READ ONLY`), con límite de filas (`DB_MAX_ROWS=500`) y timeout (`5s`).
  - `citas-mcp`: ejecuta consultas y escrituras parametrizadas sobre el esquema de citas con Row-Level Security (RLS) y restricción `EXCLUDE USING gist` para evitar traslapes de horario.
  - `soporte-mcp`: consultas de similitud coseno (`<=>`) sobre `pgvector`.
- **Archivo de roles y matriz de permisos:** definidos en `base-datos-mcp/roles.sql` (`robotin_auth`, `robotin_cliente`, `robotin_farmaceutico`, `robotin_gerente`) y `robotin/config/roles.yaml`. La matriz completa está en [docs/fase1/robotin-y-permisos.md](../fase1/robotin-y-permisos.md).

## 4. Decisiones técnicas por módulo

- **Soporte (RAG):** Embeddings densos almacenados en `pgvector`, fragmentación por secciones/párrafos con solapamiento, umbral de similitud mínimo para evitar alucinaciones y citación obligatoria de la fuente.
- **Marketing Fase 1 (Clustering):** Variables RFM (recencia, frecuencia, monto), selección de `k` mediante método del codo y coeficiente de silueta.
- **Modelos de ML (Fase 2):** Entrenamiento temporal sin fuga de futuro (`ml-pipeline`), versionado inmutable por `release_id` en `models/releases/` con validación SHA-256 en `models/manifest.json`, y recarga atómica en `marketing-mcp` usando `onnxruntime-node`.
- **Citas:** Acceso a Google Calendar mediante cuenta de servicio / OAuth configurado por entorno, validación de identidad mediante el `sub` / `cliente_id` del JWT (nunca confiado desde el prompt) y políticas RLS en PostgreSQL.
