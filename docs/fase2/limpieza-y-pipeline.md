# Limpieza de datos y pipeline parametrizado (Fase 2)

## 1. Reporte de limpieza de datos

El módulo reutilizable `limpieza-datos/` procesa las 13 tablas del esquema `farmacia` antes de alimentar el entrenamiento de modelos:

- **Volumen procesado:** `19,940` filas totales en el rango `2025-06-01` a `2026-11-30` (`0` duplicados eliminados en la corrida actual).
- **Reglas aplicadas y justificadas:**
  - Normalización de fechas y zonas horarias para evitar desalineación en ventanas temporales.
  - Estandarización de nombres de productos y categorías (mayúsculas/espacios) para agrupar correctamente las canastas.
  - Tratamiento de valores nulos y atípicos (cantidades o montos negativos/extremos) sin eliminar registros válidos de baja frecuencia.
- **Pruebas unitarias:** cada regla de limpieza cuenta con pruebas en `pytest` dentro de `limpieza-datos/` y `ml-pipeline/tests/`.

## 2. Pipeline parametrizado (`ml-pipeline/`)

El orquestador `ml-pipeline/run_pipeline.py` permite cambiar la fuente de datos, fechas de corte y parámetros de modelos sin modificar el código:

- **Conexión y fecha de corte:** mediante `DATABASE_URL` (o `--sql-path` / `--csv-dir`) y `--fecha-corte`.
- **Parametrización de modelos:** soporta selección de modelo de regresión, clasificador de abandono y umbral de decisión.
- **Ejecución en un solo comando (incluyendo contra la base del tutor):**

```bash
cd ml-pipeline
DATABASE_URL="postgresql://usuario:clave@host:5432/base_tutor" \
  .venv/bin/python run_pipeline.py --fecha-corte 2026-11-30
```
