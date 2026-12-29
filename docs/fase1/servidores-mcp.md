# Catálogo y decisiones de los servidores MCP (Fase 1)

## 1. Medicina (`medicina-mcp`, puerto `8001`)

- **Base de conocimiento:** reglas lógicas en **Prolog** sobre principios activos, contraindicaciones, interacciones medicamentosas y síntomas.
- **Reglas de seguridad:** valida combinaciones de riesgo y encadena herramientas cuando requiere consultar disponibilidad o detalles del producto.
- **Aviso obligatorio:** toda respuesta médica incluye la advertencia explícita de que la orientación es informativa y **no sustituye a un profesional de la salud**.
- **Tools / Resources / Prompts:** consulta de interacciones, búsqueda por síntoma/principio activo, recurso de advertencias médicas y prompt de triaje seguro.

## 2. Soporte / RAG (`soporte-mcp`, puerto `8002`)

- **Embeddings y fragmentación:** documentos de políticas y catálogo divididos por secciones con solapamiento, vectorizados e indexados en PostgreSQL con **pgvector**.
- **Umbral de similitud y citas:** si la similitud coseno no supera el umbral configurado, el servidor responde que no tiene información suficiente en lugar de inventar; cuando responde, cita la fuente exacta.
- **Preguntas trampa:** preguntas fuera de dominio o que intentan forzar políticas inexistentes son rechazadas por el umbral de similitud.
- **RAG vs. Fine-tuning:** se eligió **RAG** porque permite actualizar precios, políticas y catálogo reindexando sin reentrenar un modelo, reduce alucinaciones y permite auditar la fuente de cada respuesta.

## 3. Marketing Fase 1 (`marketing-mcp`, puerto `8003`)

- **Clustering:** segmentación de clientes con **K-Means** sobre variables RFM (recencia, frecuencia, monto).
- **Elección de `k`:** evaluada mediante método del codo y coeficiente de silueta.
- **Segmentos y campañas:** clientes VIP/frecuentes (programas de lealtad), en crecimiento (cross-selling) y en riesgo/inactivos (campañas de reactivación).
- **Integración Fase 2:** carga atómica de artefactos (`model.onnx` y `rules.json`) desde `models/manifest.json` verificando hashes SHA-256.

## 4. Base de datos (`base-datos-mcp`, puerto `8004`)

- **Restricciones de seguridad:** solo permite sentencias `SELECT`, ejecutadas dentro de transacciones `READ ONLY`, con límite máximo de filas (`DB_MAX_ROWS=500`) y timeout (`5s`).
- **Permisos reales en PostgreSQL:** cada rol del JWT se mapea a su usuario de BD (`robotin_cliente`, `robotin_farmaceutico`, `robotin_gerente`), por lo que PostgreSQL bloquea cualquier acceso no autorizado incluso si fallaran las capas superiores.

## 5. Citas (`citas-mcp`, puerto `8005`)

- **Flujo de agendamiento:** consulta disponibilidad, valida datos y solicita confirmación explícita del usuario antes de insertar la cita (herramienta que modifica datos).
- **Persistencia e identidad:** los datos de la cita viven en PostgreSQL y se sincronizan con **Google Calendar**. La identidad del cliente se toma únicamente del `cliente_id` del JWT.
- **Integridad:** usa políticas **RLS** por filas y restricción `EXCLUDE USING gist` en PostgreSQL para impedir citas traslapadas en el mismo horario y sucursal.
