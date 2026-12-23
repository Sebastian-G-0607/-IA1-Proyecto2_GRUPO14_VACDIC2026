import {
  DEFAULT_CLUSTERING_VARIABLES,
  type CustomerProfile,
  type DefaultClusteringVariable,
  type ScalerParams,
  type VariableDefinition,
} from './types.js';

const Z_SCORE_FORMULA_DESC =
  'Z-score: (x - media) / desviacion_estandar_poblacional (0 si desviacion_estandar = 0)';

const STD_EPSILON = 1e-12;
const CATEGORY_PREFIX = 'pct_cat_';
const BRANCH_PREFIX = 'pct_suc_';

export class ClusteringValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ClusteringValidationError';
  }
}

const DEFAULT_VARIABLE_CATALOG: Readonly<Record<DefaultClusteringVariable, VariableDefinition>> = {
  recencia_dias: {
    nombre: 'recencia_dias',
    descripcion: 'Dias transcurridos entre la fecha de corte y la ultima compra del cliente.',
    fuenteSql: 'farmacia.venta (fecha)',
    formula: 'fecha_corte - MAX(venta.fecha)::date',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
  frecuencia_compras: {
    nombre: 'frecuencia_compras',
    descripcion: 'Numero total de compras distintas realizadas por el cliente.',
    fuenteSql: 'farmacia.venta (venta_id)',
    formula: 'COUNT(DISTINCT venta.venta_id)',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
  monto_total: {
    nombre: 'monto_total',
    descripcion: 'Gasto acumulado del cliente en todas sus compras registradas.',
    fuenteSql: 'farmacia.venta (total)',
    formula: 'SUM(venta.total)',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
  ticket_promedio: {
    nombre: 'ticket_promedio',
    descripcion: 'Monto promedio gastado por el cliente en cada compra.',
    fuenteSql: 'farmacia.venta (total, venta_id)',
    formula: 'SUM(venta.total) / COUNT(DISTINCT venta.venta_id)',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
  uso_promociones_pct: {
    nombre: 'uso_promociones_pct',
    descripcion: 'Proporcion [0..1] de lineas de compra del cliente con descuento o promocion aplicada.',
    fuenteSql: 'farmacia.detalle_venta (descuento)',
    formula: 'COUNT(lineas con descuento > 0) / COUNT(lineas totales)',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
  diversidad_categorias: {
    nombre: 'diversidad_categorias',
    descripcion: 'Cantidad de categorias de producto distintas adquiridas por el cliente.',
    fuenteSql: 'farmacia.detalle_venta JOIN farmacia.producto (categoria)',
    formula: 'COUNT(DISTINCT producto.categoria)',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
  concentracion_sucursal_pct: {
    nombre: 'concentracion_sucursal_pct',
    descripcion: 'Proporcion [0..1] de compras efectuadas en la sucursal mas frecuente del cliente.',
    fuenteSql: 'farmacia.venta (sucursal_id)',
    formula: 'MAX(compras_por_sucursal) / COUNT(DISTINCT venta.venta_id)',
    escalado: Z_SCORE_FORMULA_DESC,
    porDefecto: true,
  },
};

export function slugifyDimensionKey(raw: string): string {
  return raw
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function discoverDynamicDimensions(
  activeCustomers: readonly CustomerProfile[],
  selector: (customer: CustomerProfile) => Readonly<Record<string, number>>,
): Map<string, string> {
  const slugToLabel = new Map<string, string>();
  const rawKeys = new Set<string>();

  for (const customer of activeCustomers) {
    for (const key of Object.keys(selector(customer))) {
      rawKeys.add(key);
    }
  }

  const sortedRawKeys = [...rawKeys].sort((a, b) => a.localeCompare(b));
  for (const rawKey of sortedRawKeys) {
    const slug = slugifyDimensionKey(rawKey);
    if (slug.length > 0 && !slugToLabel.has(slug)) {
      slugToLabel.set(slug, rawKey);
    }
  }

  return slugToLabel;
}

export function getVariableDefinitions(
  activeCustomers?: readonly CustomerProfile[],
): VariableDefinition[] {
  const definitions: VariableDefinition[] = DEFAULT_CLUSTERING_VARIABLES.map(
    (name) => ({ ...DEFAULT_VARIABLE_CATALOG[name] }),
  );

  if (!activeCustomers || activeCustomers.length === 0) {
    return definitions;
  }

  const categoryMap = discoverDynamicDimensions(
    activeCustomers,
    (customer) => customer.participacionCategorias,
  );
  for (const [slug, label] of [...categoryMap.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    definitions.push({
      nombre: `${CATEGORY_PREFIX}${slug}`,
      descripcion: `Participacion [0..1] del gasto del cliente en la categoria "${label}".`,
      fuenteSql: 'farmacia.detalle_venta JOIN farmacia.producto (categoria, subtotal)',
      formula: `gasto_categoria("${label}") / monto_total`,
      escalado: Z_SCORE_FORMULA_DESC,
      porDefecto: false,
    });
  }

  const branchMap = discoverDynamicDimensions(
    activeCustomers,
    (customer) => customer.participacionSucursales,
  );
  for (const [slug, label] of [...branchMap.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    definitions.push({
      nombre: `${BRANCH_PREFIX}${slug}`,
      descripcion: `Participacion [0..1] de compras del cliente en la sucursal "${label}".`,
      fuenteSql: 'farmacia.venta JOIN farmacia.sucursal (nombre)',
      formula: `compras_sucursal("${label}") / frecuencia_compras`,
      escalado: Z_SCORE_FORMULA_DESC,
      porDefecto: false,
    });
  }

  return definitions;
}

export function resolveClusteringVariables(
  requested: readonly string[] | undefined,
  activeCustomers: readonly CustomerProfile[],
): string[] {
  if (requested === undefined) {
    return [...DEFAULT_CLUSTERING_VARIABLES];
  }

  if (requested.length === 0) {
    throw new ClusteringValidationError(
      'La lista de variables de clustering no puede estar vacia. Omita el parametro para usar las 7 variables por defecto.',
    );
  }

  const normalized = requested.map((item) => item.trim());
  const emptyIndex = normalized.findIndex((item) => item.length === 0);
  if (emptyIndex !== -1) {
    throw new ClusteringValidationError(
      `La variable en la posicion ${emptyIndex} esta vacia.`,
    );
  }

  const seen = new Set<string>();
  const duplicates: string[] = [];
  for (const name of normalized) {
    if (seen.has(name)) {
      if (!duplicates.includes(name)) {
        duplicates.push(name);
      }
    } else {
      seen.add(name);
    }
  }
  if (duplicates.length > 0) {
    throw new ClusteringValidationError(
      `Variables de clustering duplicadas: ${duplicates.join(', ')}.`,
    );
  }

  const available = getVariableDefinitions(activeCustomers).map((def) => def.nombre);
  const availableSet = new Set(available);
  const unknown = normalized.filter((name) => !availableSet.has(name));
  if (unknown.length > 0) {
    throw new ClusteringValidationError(
      `Variables de clustering no reconocidas: ${unknown.join(', ')}. Variables disponibles: ${available.join(', ')}.`,
    );
  }

  return normalized;
}

function sumSlugShare(shares: Readonly<Record<string, number>>, targetSlug: string): number {
  let total = 0;
  for (const [rawKey, value] of Object.entries(shares)) {
    if (slugifyDimensionKey(rawKey) === targetSlug && Number.isFinite(value)) {
      total += value;
    }
  }
  return total;
}

function extractSingleVariable(customer: CustomerProfile, variable: string): number {
  switch (variable) {
    case 'recencia_dias':
      return customer.recenciaDias;
    case 'frecuencia_compras':
      return customer.frecuenciaCompras;
    case 'monto_total':
      return customer.montoTotal;
    case 'ticket_promedio':
      return customer.ticketPromedio;
    case 'uso_promociones_pct':
      return customer.usoPromocionesPct;
    case 'diversidad_categorias':
      return customer.diversidadCategorias;
    case 'concentracion_sucursal_pct':
      return customer.concentracionSucursalPct;
    default: {
      if (variable.startsWith(CATEGORY_PREFIX)) {
        const slug = variable.slice(CATEGORY_PREFIX.length);
        return sumSlugShare(customer.participacionCategorias, slug);
      }
      if (variable.startsWith(BRANCH_PREFIX)) {
        const slug = variable.slice(BRANCH_PREFIX.length);
        return sumSlugShare(customer.participacionSucursales, slug);
      }
      throw new ClusteringValidationError(
        `Variable de clustering desconocida al extraer vector: "${variable}".`,
      );
    }
  }
}

export function extractCustomerVector(
  customer: CustomerProfile,
  variables: readonly string[],
): number[] {
  if (variables.length === 0) {
    throw new ClusteringValidationError(
      'No se puede extraer un vector con cero variables.',
    );
  }

  return variables.map((variable) => {
    const rawValue = extractSingleVariable(customer, variable);
    return Number.isFinite(rawValue) ? rawValue : 0;
  });
}

export function fitStandardScaler(
  matrix: readonly (readonly number[])[],
  variables: readonly string[],
): { scaledMatrix: number[][]; scaler: ScalerParams } {
  const rowCount = matrix.length;
  const colCount = variables.length;

  if (rowCount === 0) {
    throw new ClusteringValidationError(
      'No se puede ajustar StandardScaler sobre una matriz vacia.',
    );
  }
  if (colCount === 0) {
    throw new ClusteringValidationError(
      'No se puede ajustar StandardScaler sin variables.',
    );
  }

  for (let i = 0; i < rowCount; i++) {
    const row = matrix[i];
    if (!row || row.length !== colCount) {
      throw new ClusteringValidationError(
        `La fila ${i} tiene longitud ${row?.length ?? 0}, se esperaban ${colCount} variables.`,
      );
    }
  }

  const means = new Array<number>(colCount).fill(0);
  const stds = new Array<number>(colCount).fill(0);

  for (let j = 0; j < colCount; j++) {
    let sum = 0;
    for (let i = 0; i < rowCount; i++) {
      const value = matrix[i]?.[j] ?? 0;
      sum += value;
    }
    const mean = sum / rowCount;
    means[j] = mean;

    let sqDiffSum = 0;
    for (let i = 0; i < rowCount; i++) {
      const diff = (matrix[i]?.[j] ?? 0) - mean;
      sqDiffSum += diff * diff;
    }
    const variance = sqDiffSum / rowCount;
    const rawStd = Math.sqrt(variance);
    stds[j] = !Number.isFinite(rawStd) || rawStd <= STD_EPSILON ? 0 : rawStd;
  }

  const scaler: ScalerParams = {
    variables: [...variables],
    means,
    stds,
  };

  const scaledMatrix = matrix.map((row) => transformVector(row, scaler));
  return { scaledMatrix, scaler };
}

export function transformVector(
  vector: readonly number[],
  scaler: ScalerParams,
): number[] {
  const colCount = scaler.variables.length;
  if (vector.length !== colCount) {
    throw new ClusteringValidationError(
      `Longitud de vector (${vector.length}) incompatible con el escalador (${colCount}).`,
    );
  }

  const scaled = new Array<number>(colCount);
  for (let j = 0; j < colCount; j++) {
    const value = vector[j] ?? 0;
    const mean = scaler.means[j] ?? 0;
    const std = scaler.stds[j] ?? 0;
    scaled[j] = std === 0 ? 0 : (value - mean) / std;
  }
  return scaled;
}

export function inverseTransformCentroid(
  scaledCentroid: readonly number[],
  scaler: ScalerParams,
): Record<string, number> {
  const colCount = scaler.variables.length;
  if (scaledCentroid.length !== colCount) {
    throw new ClusteringValidationError(
      `Longitud de centroide (${scaledCentroid.length}) incompatible con el escalador (${colCount}).`,
    );
  }

  const original: Record<string, number> = {};
  for (let j = 0; j < colCount; j++) {
    const varName = scaler.variables[j];
    if (varName === undefined) {
      continue;
    }
    const mean = scaler.means[j] ?? 0;
    const std = scaler.stds[j] ?? 0;
    const zValue = scaledCentroid[j] ?? 0;
    original[varName] = std === 0 ? mean : mean + zValue * std;
  }
  return original;
}
