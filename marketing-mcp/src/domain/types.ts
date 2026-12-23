import type { AuthClaims } from '../auth/types.js';

export const CHURN_FEATURE_CATALOG = [
  'recencia_dias',
  'frecuencia_compras',
  'monto_total',
  'ticket_promedio',
  'dias_entre_compras_promedio',
  'tendencia_gasto_30d',
  'uso_promociones_pct',
  'diversidad_categorias',
  'antiguedad_dias',
  'afiliado_lealtad',
] as const;

export type ChurnFeatureName = (typeof CHURN_FEATURE_CATALOG)[number];

export const DEFAULT_CLUSTERING_VARIABLES = [
  'recencia_dias',
  'frecuencia_compras',
  'monto_total',
  'ticket_promedio',
  'uso_promociones_pct',
  'diversidad_categorias',
  'concentracion_sucursal_pct',
] as const;

export type DefaultClusteringVariable = (typeof DEFAULT_CLUSTERING_VARIABLES)[number];

export interface DbFingerprint {
  totalVentas: number;
  maxFechaVenta: string;
  ventasIdentificadas: number;
}

export interface CustomerTopProduct {
  productoId: number;
  nombre: string;
  presentacion: string;
  categoria: string;
  unidades: number;
  gasto: number;
}

export interface CustomerProfile {
  clienteId: number;
  nombre: string;
  correoDisponible: boolean;
  municipio: string | null;
  afiliadoLealtad: boolean;
  fechaRegistro: string;
  tieneCompras: boolean;
  recenciaDias: number;
  frecuenciaCompras: number;
  montoTotal: number;
  ticketPromedio: number;
  diasEntreComprasPromedio: number;
  tendenciaGasto30d: number;
  usoPromocionesPct: number;
  diversidadCategorias: number;
  concentracionSucursalPct: number;
  antiguedadDias: number;
  categoriaPreferida: string | null;
  participacionCategorias: Record<string, number>;
  sucursalHabitual: string | null;
  regionHabitual: string | null;
  participacionSucursales: Record<string, number>;
  topProductos: CustomerTopProduct[];
}

export interface ProductCatalogItem {
  productoId: number;
  nombre: string;
  presentacion: string;
  categoria: string;
  precioVenta: number;
  costo: number;
  requiereReceta: boolean;
  existenciasAbiertas: number;
  disponible: boolean;
}

export interface CustomerDatasetSnapshot {
  fingerprint: DbFingerprint;
  fechaCorte: string;
  clientes: CustomerProfile[];
}

export interface MarketingRepository {
  getCustomerSnapshot(callerClaims?: AuthClaims): Promise<CustomerDatasetSnapshot>;
  getProductCatalog(callerClaims?: AuthClaims): Promise<ProductCatalogItem[]>;
}

export interface VariableDefinition {
  nombre: string;
  descripcion: string;
  fuenteSql: string;
  formula: string;
  escalado: string;
  porDefecto: boolean;
}

export interface EvaluateKRow {
  k: number;
  inercia: number;
  silueta: number;
  tamanoMinimo: number;
  tamanoMaximo: number;
  scoreCodoNorm: number;
  scoreSiluetaNorm: number;
  scoreCombinado: number;
  degenerado: boolean;
}

export interface EvaluateKResult {
  kMin: number;
  kMaxSolicitado: number;
  kMaxEfectivo: number;
  totalClientesActivos: number;
  fechaCorteDatos: string;
  variables: string[];
  filas: EvaluateKRow[];
  kCodo: number;
  kMaxSilueta: number;
  kSugerido: number;
  justificacion: string;
}

export interface ScalerParams {
  variables: string[];
  means: number[];
  stds: number[];
}

export interface SegmentProfile {
  segmentoId: number;
  nombre: string;
  arquetipo: string;
  tamano: number;
  porcentajeClientes: number;
  centroideOriginal: Record<string, number>;
  centroideZScore: Record<string, number>;
  recenciaPromedio: number;
  frecuenciaPromedio: number;
  montoPromedio: number;
  ticketPromedio: number;
  usoPromocionesPromedio: number;
  diversidadCategoriasPromedio: number;
  concentracionSucursalPromedio: number;
  porcentajeAfiliadosLealtad: number;
  porcentajeCorreoDisponible: number;
  categoriasPrincipales: Array<{ categoria: string; participacion: number }>;
  sucursalesPrincipales: Array<{ sucursal: string; participacion: number }>;
  regionesPrincipales: Array<{ region: string; participacion: number }>;
  topProductos: CustomerTopProduct[];
  distanciaMediaCentroide: number;
}

export interface SegmentationState {
  segmentacionId: string;
  k: number;
  silueta: number;
  inercia: number;
  fechaEjecucion: string;
  fechaCorteDatos: string;
  fingerprint: DbFingerprint;
  variables: string[];
  scaler: ScalerParams;
  centroidesScaled: number[][];
  asignacionesPorCliente: Record<number, number>;
  distanciasPorCliente: Record<number, number>;
  segmentos: SegmentProfile[];
  totalClientesActivos: number;
  totalClientesSinCompras: number;
}

export type CustomerSegmentStatus = 'asignado' | 'sin_compras' | 'no_encontrado';

export interface CustomerSegmentResult {
  status: CustomerSegmentStatus;
  clienteId: number;
  nombre: string | null;
  segmentacionId: string;
  segmentoId: number | null;
  segmentoNombre: string | null;
  distanciaCentroide: number | null;
  distanciaMediaCluster: number | null;
  mensaje: string;
}

export interface CampaignProductItem {
  productoId: number;
  nombre: string;
  presentacion: string;
  categoria: string;
  precioVenta: number;
  costo: number;
  margenPct: number;
  requiereReceta: boolean;
  existenciasAbiertas: number;
  descuentoSugeridoPct: number;
  origen: 'segmento' | 'regla_asociacion';
  notaClinica: string | null;
}

export interface CampaignProposal {
  segmentoId: number;
  segmentoNombre: string;
  objetivo: string;
  canal: string;
  justificacionCanal: string;
  descuentoPct: number;
  estrategiaDescuento: string;
  productos: CampaignProductItem[];
  mensaje: string;
  metricaExito: string;
  justificacionPerfil: string;
  soloAdherenciaSinDescuento: boolean;
  modeloReglasVersion: string | null;
  modeloReglasFechaCorte: string | null;
}

export interface ChurnMetricsMetadata {
  version: string;
  fecha_corte: string;
  horizonte_dias: number;
  umbral: number;
  clasificador: string;
  feature_names: ChurnFeatureName[];
  feature_means: Record<string, number>;
  metricas: {
    roc_auc: number;
    pr_auc: number;
    f1: number;
    precision: number;
    recall: number;
  };
  matriz_confusion: {
    tn: number;
    fp: number;
    fn: number;
    tp: number;
  };
}

export interface ChurnFeatureContribution {
  variable: ChurnFeatureName;
  valorCliente: number;
  mediaEntrenamiento: number;
  deltaProbabilidad: number;
  impactoAbsoluto: number;
  direccion: 'aumenta_riesgo' | 'reduce_riesgo' | 'neutro';
}

export type ChurnPredictionStatus = 'ok' | 'sin_compras' | 'no_encontrado';

export interface ChurnPredictionOutput {
  status: ChurnPredictionStatus;
  clienteId: number;
  nombre: string | null;
  probabilidad: number | null;
  superaUmbral: boolean | null;
  umbral: number;
  horizonteDias: number;
  topVariables: ChurnFeatureContribution[];
  modeloVersion: string;
  fechaCorte: string;
  mensaje: string;
}

export interface AtRiskCustomerEntry {
  clienteId: number;
  nombre: string;
  probabilidad: number;
  superaUmbral: boolean;
  segmentoId: number | null;
  segmentoNombre: string;
  recenciaDias: number;
  frecuenciaCompras: number;
  montoTotal: number;
}

export interface AtRiskCustomersOutput {
  totalEvaluados: number;
  totalSobreUmbral: number;
  umbral: number;
  horizonteDias: number;
  segmentoFiltrado: number | null;
  segmentacionActiva: boolean;
  clientes: AtRiskCustomerEntry[];
  modeloVersion: string;
  fechaCorte: string;
}

export interface RuleProductRef {
  producto_id: number;
  nombre: string;
  presentacion: string;
}

export interface AssociationRule {
  antecedents: RuleProductRef[];
  consequents: RuleProductRef[];
  support: number;
  confidence: number;
  lift: number;
}

export interface AssociationRulesMetadata {
  version: string;
  fecha_corte: string;
  algoritmo: string;
  total_transacciones: number;
  total_reglas: number;
  parametros: {
    min_support: number;
    min_confidence: number;
    min_lift: number;
  };
}

export interface AssociationRulesFile {
  version: string;
  fecha_corte: string;
  reglas: AssociationRule[];
}

export interface RelatedProductItem {
  productoId: number;
  nombre: string;
  presentacion: string;
  categoria: string | null;
  precioVenta: number | null;
  support: number;
  confidence: number;
  lift: number;
  nivelRegla: 1 | 2;
  antecedentesRegla: string[];
  requiereReceta: boolean | null;
  existenciasAbiertas: number | null;
  disponible: boolean | null;
}

export interface RelatedProductsOutput {
  productoConsultado: string;
  productoResuelto: RuleProductRef | null;
  rolConsultante: AuthClaims['role'];
  recomendaciones: RelatedProductItem[];
  excluidosPorPoliticaCliente: number;
  modeloVersion: string;
  fechaCorte: string;
  advertencia: string | null;
}
