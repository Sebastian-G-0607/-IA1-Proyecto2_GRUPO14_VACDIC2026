# medicina-mcp

Servidor MCP del **Módulo 2 · Tarjeta de Medicina** (Integrante 1). Expone el sistema experto farmacéutico en **SWI-Prolog** vía `janus-swi` y consulta existencias por Streamable HTTP hacia `base-datos-mcp`.

## Capacidades MCP
- **Tools (5):** `diagnosticar`, `recomendar_medicamento`, `verificar_interacciones`, `revisar_existencias`, `sugerir_alternativa`
- **Resources (3):** `medicina://enfermedades`, `medicina://medicamentos/{principio_activo}`, `medicina://signos-alarma`
- **Prompts (2):** `consulta_paciente`, `revisar_tratamiento`

## Requisitos y ejecución local
```powershell
pip install -e ".[dev]"
swipl -g "consult('prolog/pruebas.plt'), run_tests" -t halt
pytest -v
python -m medicina_mcp
```

## MCP Inspector
Con el servidor activo en `http://localhost:8001/mcp` y un JWT RS256 con rol `farmaceutico` o `gerente`:
```bash
npx @modelcontextprotocol/inspector
```
Selecciona transporte **Streamable HTTP**, URL `http://localhost:8001/mcp` y agrega el encabezado `Authorization: Bearer <JWT>`.
