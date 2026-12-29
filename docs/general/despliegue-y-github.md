# Despliegue, gestión en GitHub y distribución grupal

## 1. Archivos de despliegue

Cada componente cuenta con su propio `Dockerfile` y archivo `.env.example` (sin credenciales reales) para aislar dependencias:

- `base-datos-mcp/Dockerfile` y `base-datos-mcp/docker-compose.yml`: levanta `farmacia-db` (PostgreSQL + `roles.sql` + datos de ejemplo) y `base-datos-mcp` en el puerto `8004`.
- `marketing-mcp/Dockerfile`: imagen Node 22+ con `onnxruntime-node` y carpeta `models/` en el puerto `8003`.
- `medicina-mcp/`, `soporte-mcp/`, `citas-mcp/` y `robotin/`: cada uno incluye su `Dockerfile` y `.env.example`.

**Red del grupo (Tailscale):**
1. Instalar Tailscale en cada computadora del equipo e iniciar sesión en la misma tailnet.
2. Obtener la IP asignada con `tailscale ip -4`.
3. Registrar las IPs de los compañeros en `ALLOWED_ORIGINS` de cada `.env` y apuntar `robotin/config/servers.yaml` a las IPs correspondientes.

**CI/CD (GitHub Actions):**
El flujo en `.github/workflows/` ejecuta pruebas unitarias, verificación de tipos y build en cada Push y Pull Request hacia `main`, manteniendo la rama principal protegida.

## 2. Evidencia de gestión en GitHub

El proyecto se gestionó mediante **GitHub Projects** (tablero Kanban con columnas *Backlog*, *Todo*, *In Progress*, *Review* y *Done*), *Milestones* por fase, *Issues* con criterios de aceptación y *Pull Requests* enlazados.
- Primera toma del tablero
![](/img/EP1.png)
- Segunda toma del tablero
![](/img/EP2.png)
- Tercera toma del tablero
![](/img/EP3.png)
- Cuarta toma del tablero
![](/img/EP4.png)
- Toma final del tablero
![](/img/EP5.png)

## 3. Distribución del trabajo grupal

Porcentaje de participación calculado a partir del historial de commits en el repositorio (`git shortlog -sn --all`, 98 commits totales), respaldado por los issues, pull requests y revisiones en GitHub:

| Integrante | Carné | Rol / Componentes asignados | Participación |
| :--- | :--- | :--- | :---: |
| **Carlos Eduardo Lau López** | 202202812 | **Integrante 1**: Servidor 1 · Medicina (`medicina-mcp`, Python + SWI-Prolog, `janus`), Servidor 2 · Soporte al cliente (`soporte-mcp`, Go, Ollama, índice vectorial) y Fase 2 (equipo). | **25%** |
| **Sebastían Antonio Romero Tzitzmit** | 202201690 | **Integrante 2**: Servidor 3 · Marketing (`marketing-mcp`, TypeScript, `ml-kmeans`, `onnxruntime-node`), Servidor 4 · Base de datos (`base-datos-mcp`, Go, `pgx`), Base de la farmacia (`roles.sql`) y Fase 2 (equipo). | **25%** |
| **Christian David Chinchilla Santos** | 202308227 | **Integrante 3**: Servidor 5 · Citas (`citas-mcp`, Python, Google Calendar, `psycopg`), Base de Citas (`citas.sql` con RLS) y Fase 2 (equipo). | **25%** |
| **Eduardo Sebastian Gutierrez Felipe** | 202300694 | **Integrante 4**: Robotín (cliente MCP, Python, LangChain/LangGraph, UI) y Fase 2 (equipo). | **25%** |
| **Total** | | | **100%** |
