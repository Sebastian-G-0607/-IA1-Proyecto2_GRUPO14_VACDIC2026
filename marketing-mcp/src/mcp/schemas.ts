import { z } from 'zod';
import { CHURN_FEATURE_CATALOG } from '../domain/types.js';

export const evaluarKInputSchema = z
  .object({
    k_min: z.number().int().min(2).max(25).default(2),
    k_max: z.number().int().min(2).max(25).default(10),
  })
  .refine((data) => data.k_max >= data.k_min, {
    message: 'k_max debe ser mayor o igual a k_min.',
    path: ['k_max'],
  });

export const evaluarKRowOutputSchema = z.object({
  k: z.number().int(),
  inercia: z.number(),
  silueta: z.number(),
  tamano_minimo: z.number().int(),
  tamano_maximo: z.number().int(),
  score_codo_norm: z.number(),
  score_silueta_norm: z.number(),
  score_combinado: z.number(),
  degenerado: z.boolean(),
});

export const evaluarKOutputSchema = z.object({
  k_min: z.number().int(),
  k_max_solicitado: z.number().int(),
  k_max_efectivo: z.number().int(),
  total_clientes_activos: z.number().int(),
  fecha_corte_datos: z.string(),
  variables: z.array(z.string()),
  filas: z.array(evaluarKRowOutputSchema),
  k_codo: z.number().int(),
  k_max_silueta: z.number().int(),
  k_sugerido: z.number().int(),
  justificacion: z.string(),
});

export const segmentarClientesInputSchema = z.object({
  k: z.number().int().min(2).max(25),
  variables: z.array(z.string().min(1)).min(1).optional(),
});

export const segmentoResumenOutputSchema = z.object({
  segmento_id: z.number().int(),
  nombre: z.string(),
  arquetipo: z.string(),
  tamano: z.number().int(),
  porcentaje_clientes: z.number(),
  centroide_original: z.record(z.string(), z.number()),
  centroide_zscore: z.record(z.string(), z.number()),
  distancia_media_centroide: z.number(),
});

export const segmentarClientesOutputSchema = z.object({
  segmentacion_id: z.string(),
  k: z.number().int(),
  silueta: z.number(),
  inercia: z.number(),
  fecha_ejecucion: z.string(),
  fecha_corte_datos: z.string(),
  variables: z.array(z.string()),
  total_clientes_activos: z.number().int(),
  total_clientes_sin_compras: z.number().int(),
  segmentos: z.array(segmentoResumenOutputSchema),
});

export const describirSegmentoInputSchema = z.object({
  segmento_id: z.number().int().min(1),
});

export const topProductoOutputSchema = z.object({
  producto_id: z.number().int(),
  nombre: z.string(),
  presentacion: z.string(),
  categoria: z.string(),
  unidades: z.number(),
  gasto: z.number(),
});

export const describirSegmentoOutputSchema = z.object({
  segmento_id: z.number().int(),
  nombre: z.string(),
  arquetipo: z.string(),
  tamano: z.number().int(),
  porcentaje_clientes: z.number(),
  recencia_promedio: z.number(),
  frecuencia_promedio: z.number(),
  monto_promedio: z.number(),
  ticket_promedio: z.number(),
  uso_promociones_promedio: z.number(),
  diversidad_categorias_promedio: z.number(),
  concentracion_sucursal_promedio: z.number(),
  porcentaje_afiliados_lealtad: z.number(),
  porcentaje_correo_disponible: z.number(),
  distancia_media_centroide: z.number(),
  centroide_original: z.record(z.string(), z.number()),
  centroide_zscore: z.record(z.string(), z.number()),
  categorias_principales: z.array(
    z.object({
      categoria: z.string(),
      participacion: z.number(),
    }),
  ),
  sucursales_principales: z.array(
    z.object({
      sucursal: z.string(),
      participacion: z.number(),
    }),
  ),
  regiones_principales: z.array(
    z.object({
      region: z.string(),
      participacion: z.number(),
    }),
  ),
  top_productos: z.array(topProductoOutputSchema),
});

export const segmentoDeClienteInputSchema = z.object({
  cliente_id: z.number().int().min(1),
});

export const segmentoDeClienteOutputSchema = z.object({
  status: z.enum(['asignado', 'sin_compras', 'no_encontrado']),
  cliente_id: z.number().int(),
  nombre: z.string().optional(),
  segmentacion_id: z.string(),
  segmento_id: z.number().int().optional(),
  segmento_nombre: z.string().optional(),
  distancia_centroide: z.number().optional(),
  distancia_media_cluster: z.number().optional(),
  mensaje: z.string(),
});

export const riesgoAbandonoInputSchema = z.object({
  cliente_id: z.number().int().min(1),
});

export const churnContributionOutputSchema = z.object({
  variable: z.enum(CHURN_FEATURE_CATALOG),
  valor_cliente: z.number(),
  media_entrenamiento: z.number(),
  delta_probabilidad: z.number(),
  impacto_absoluto: z.number(),
  direccion: z.enum(['aumenta_riesgo', 'reduce_riesgo', 'neutro']),
});

export const riesgoAbandonoOutputSchema = z.object({
  status: z.enum(['ok', 'sin_compras', 'no_encontrado']),
  cliente_id: z.number().int(),
  nombre: z.string().optional(),
  probabilidad: z.number().optional(),
  supera_umbral: z.boolean().optional(),
  umbral: z.number(),
  horizonte_dias: z.number().int(),
  top_variables: z.array(churnContributionOutputSchema),
  modelo_version: z.string(),
  fecha_corte: z.string(),
  mensaje: z.string(),
});

export const clientesEnRiesgoInputSchema = z.object({
  n: z.number().int().min(1).max(500).default(20),
  segmento_id: z.number().int().min(1).optional(),
});

export const clienteEnRiesgoEntryOutputSchema = z.object({
  cliente_id: z.number().int(),
  nombre: z.string(),
  probabilidad: z.number(),
  supera_umbral: z.boolean(),
  segmento_id: z.number().int().optional(),
  segmento_nombre: z.string(),
  recencia_dias: z.number(),
  frecuencia_compras: z.number().int(),
  monto_total: z.number(),
});

export const clientesEnRiesgoOutputSchema = z.object({
  total_evaluados: z.number().int(),
  total_sobre_umbral: z.number().int(),
  umbral: z.number(),
  horizonte_dias: z.number().int(),
  segmento_filtrado: z.number().int().optional(),
  segmentacion_activa: z.boolean(),
  clientes: z.array(clienteEnRiesgoEntryOutputSchema),
  modelo_version: z.string(),
  fecha_corte: z.string(),
});

export const productosRelacionadosInputSchema = z.object({
  producto: z.string().trim().min(1),
  n: z.number().int().min(1).max(50).default(5),
});

export const productoResueltoOutputSchema = z.object({
  producto_id: z.number().int(),
  nombre: z.string(),
  presentacion: z.string(),
});

export const productoRelacionadoItemOutputSchema = z.object({
  producto_id: z.number().int(),
  nombre: z.string(),
  presentacion: z.string(),
  categoria: z.string().optional(),
  precio_venta: z.number().optional(),
  support: z.number(),
  confidence: z.number(),
  lift: z.number(),
  nivel_regla: z.number().int(),
  antecedentes_regla: z.array(z.string()),
  requiere_receta: z.boolean().optional(),
  existencias_abiertas: z.number().int().optional(),
  disponible: z.boolean().optional(),
});

export const productosRelacionadosOutputSchema = z.object({
  producto_consultado: z.string(),
  producto_resuelto: productoResueltoOutputSchema.optional(),
  rol_consultante: z.enum(['cliente', 'farmaceutico', 'gerente']),
  recomendaciones: z.array(productoRelacionadoItemOutputSchema),
  excluidos_por_politica_cliente: z.number().int(),
  modelo_version: z.string(),
  fecha_corte: z.string(),
  advertencia: z.string().optional(),
});

export const proponerCampanaInputSchema = z.object({
  segmento_id: z.number().int().min(1),
  objetivo: z.string().trim().min(1).optional(),
});

export const campanaProductoOutputSchema = z.object({
  producto_id: z.number().int(),
  nombre: z.string(),
  presentacion: z.string(),
  categoria: z.string(),
  precio_venta: z.number(),
  costo: z.number(),
  margen_pct: z.number(),
  requiere_receta: z.boolean(),
  existencias_abiertas: z.number().int(),
  descuento_sugerido_pct: z.number(),
  origen: z.enum(['segmento', 'regla_asociacion']),
  nota_clinica: z.string().optional(),
});

export const proponerCampanaOutputSchema = z.object({
  segmento_id: z.number().int(),
  segmento_nombre: z.string(),
  objetivo: z.string(),
  canal: z.string(),
  justificacion_canal: z.string(),
  descuento_pct: z.number(),
  estrategia_descuento: z.string(),
  solo_adherencia_sin_descuento: z.boolean(),
  productos: z.array(campanaProductoOutputSchema),
  mensaje: z.string(),
  metrica_exito: z.string(),
  justificacion_perfil: z.string(),
  modelo_reglas_version: z.string().optional(),
  modelo_reglas_fecha_corte: z.string().optional(),
});
