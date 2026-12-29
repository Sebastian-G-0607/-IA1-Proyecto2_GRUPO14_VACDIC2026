# Reporte de BI, modelos de ML y decisiones de negocio (Fase 2)

## 1. Reporte de BI y pronóstico

Los resultados completos y gráficos interactivos se encuentran en [ml-pipeline/reportes/reporte_pipeline_completo.html](../../ml-pipeline/reportes/reporte_pipeline_completo.html) y [ml-pipeline/pipeline_ml.ipynb](../../ml-pipeline/pipeline_ml.ipynb).

- **Quiebres detectados:** se identificaron quiebres asociados a temporada de gripe, desabasto, promociones y variación por sucursal mediante joins de ventas, inventario, promociones y eventos.
- **Comparación de modelos de demanda:** el modelo activo `gradient_boosting` superó la línea base obteniendo **MAE: 1.409** y **RMSE: 1.863**.
- **Pronóstico a 4 semanas y compras:** generó `1` orden de compra sugerida con inversión total de `Q30.0` considerando stock de seguridad por sucursal y producto.

## 2. Modelos de ML

### Clasificador de abandono (`clasificacion-abandono/`)
- **Etiqueta y fuga de futuro:** etiqueta binaria de abandono calculada estrictamente sobre ventanas posteriores a la fecha de corte (`2026-11-30`), usando variables históricas previas al corte.
- **Validación temporal y desbalance:** división temporal (sin mezcla aleatoria) y ajuste de umbral por costo.
- **Métricas del modelo activo (`bosque_aleatorio`, umbral `0.45`):**
  - `ROC-AUC`: **0.9731**
  - `PR-AUC`: **0.9666**
  - `F1`: **0.9048** | `Precision`: **0.9048** | `Recall`: **0.9048**
  - **Clientes en riesgo detectados:** `45`

### Reglas de asociación (`reglas-asociacion/`)
- **Algoritmo:** `FP-Growth` sobre `6,100` transacciones (`8` reglas generadas, `4` propuestas comerciales).
- **Evaluación:** evaluado por soporte, confianza y lift contra línea base de productos más vendidos (detalle en [ml-pipeline/reportes/reporte_reglas.html](../../ml-pipeline/reportes/reporte_reglas.html)).

## 3. Artefactos y carga en `marketing-mcp`

Los artefactos publicados se almacenan en `models/` (release `20261228T180810Z-7be18bbf`, corte `2026-11-30`):
- `models/abandono/model.onnx` (`289,025` bytes) + `models/abandono/metrics.json`
- `models/reglas/rules.json` + `models/reglas/metrics.json`
- `models/manifest.json`: registra versiones, fecha de corte y hashes SHA-256. `marketing-mcp` verifica los 4 hashes y recarga atómicamente en cada petición a `/mcp` si `manifest.json` cambia.

## 4. Decisiones de negocio

- **Compras y stock de seguridad:** reposición priorizada en productos con quiebre proyectado a 4 semanas por sucursal.
- **Precio y promociones:** ajustes post-promoción para evitar caída de margen en productos con alta elasticidad.
- **Retención por segmento:** campañas dirigidas a los `45` clientes en riesgo de abandono según su segmento RFM.
- **Combos:** paquetes armados a partir de las reglas con mayor `lift` y margen positivo (ej. vitamina C + productos complementarios).
