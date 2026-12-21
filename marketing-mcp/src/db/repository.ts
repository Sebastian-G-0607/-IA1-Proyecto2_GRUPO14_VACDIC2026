import type { AuthClaims } from '../auth/types.js';
import type {
  CustomerDatasetSnapshot,
  CustomerProfile,
  CustomerTopProduct,
  DbFingerprint,
  MarketingRepository,
  ProductCatalogItem,
} from '../domain/types.js';
import { fingerprintsEqual } from '../domain/utils.js';
import { DatabaseMcpError, type McpDbClient } from './mcpDbClient.js';
import {
  buildCustomerProfilesPageSql,
  buildFingerprintSql,
  buildProductCatalogSql,
} from './queries.js';

export interface DbMarketingRepositoryOptions {
  client: McpDbClient;
  pageSize?: number;
  cacheTtlMs?: number;
}

const DEFAULT_PAGE_SIZE = 500;
const DEFAULT_CACHE_TTL_MS = 15_000;

function toNumber(value: unknown, fallback = 0): number {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      return parsed;
    }
  }
  return fallback;
}

function toStringValue(value: unknown, fallback = ''): string {
  if (typeof value === 'string') {
    return value;
  }
  if (value === null || value === undefined) {
    return fallback;
  }
  return String(value);
}

function toNullableString(value: unknown): string | null {
  if (typeof value !== 'string') {
    return null;
  }
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
}

function toBoolean(value: unknown, fallback = false): boolean {
  if (typeof value === 'boolean') {
    return value;
  }
  if (typeof value === 'number') {
    return value !== 0;
  }
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (normalized === 'true' || normalized === 't' || normalized === '1') {
      return true;
    }
    if (normalized === 'false' || normalized === 'f' || normalized === '0') {
      return false;
    }
  }
  return fallback;
}

function parseShareRecord(value: unknown): Record<string, number> {
  let raw: unknown = value;
  if (typeof value === 'string') {
    if (value.trim() === '') {
      return {};
    }
    try {
      raw = JSON.parse(value);
    } catch {
      return {};
    }
  }

  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return {};
  }

  const out: Record<string, number> = {};
  for (const [key, entry] of Object.entries(raw)) {
    const num = toNumber(entry, Number.NaN);
    if (Number.isFinite(num)) {
      out[key] = num;
    }
  }
  return out;
}

function parseTopProducts(value: unknown): CustomerTopProduct[] {
  let raw: unknown = value;
  if (typeof value === 'string') {
    if (value.trim() === '') {
      return [];
    }
    try {
      raw = JSON.parse(value);
    } catch {
      return [];
    }
  }

  if (!Array.isArray(raw)) {
    return [];
  }

  const out: CustomerTopProduct[] = [];
  for (const item of raw) {
    if (typeof item !== 'object' || item === null || Array.isArray(item)) {
      continue;
    }
    const rec = item as Record<string, unknown>;
    const productoId = toNumber(rec.productoId ?? rec.producto_id, Number.NaN);
    if (!Number.isInteger(productoId)) {
      continue;
    }
    out.push({
      productoId,
      nombre: toStringValue(rec.nombre),
      presentacion: toStringValue(rec.presentacion),
      categoria: toStringValue(rec.categoria),
      unidades: toNumber(rec.unidades, 0),
      gasto: toNumber(rec.gasto, 0),
    });
  }
  return out;
}

function mapCustomerRow(row: Record<string, unknown>): CustomerProfile {
  return {
    clienteId: Math.trunc(toNumber(row.cliente_id, 0)),
    nombre: toStringValue(row.nombre),
    correoDisponible: toBoolean(row.correo_disponible, false),
    municipio: toNullableString(row.municipio),
    afiliadoLealtad: toBoolean(row.afiliado_lealtad, false),
    fechaRegistro: toStringValue(row.fecha_registro),
    tieneCompras: toBoolean(row.tiene_compras, false),
    recenciaDias: toNumber(row.recencia_dias, 0),
    frecuenciaCompras: Math.trunc(toNumber(row.frecuencia_compras, 0)),
    montoTotal: toNumber(row.monto_total, 0),
    ticketPromedio: toNumber(row.ticket_promedio, 0),
    diasEntreComprasPromedio: toNumber(row.dias_entre_compras_promedio, 0),
    tendenciaGasto30d: toNumber(row.tendencia_gasto_30d, 0),
    usoPromocionesPct: toNumber(row.uso_promociones_pct, 0),
    diversidadCategorias: Math.trunc(toNumber(row.diversidad_categorias, 0)),
    concentracionSucursalPct: toNumber(row.concentracion_sucursal_pct, 0),
    antiguedadDias: toNumber(row.antiguedad_dias, 0),
    categoriaPreferida: toNullableString(row.categoria_preferida),
    participacionCategorias: parseShareRecord(row.participacion_categorias_json),
    sucursalHabitual: toNullableString(row.sucursal_habitual),
    regionHabitual: toNullableString(row.region_habitual),
    participacionSucursales: parseShareRecord(row.participacion_sucursales_json),
    topProductos: parseTopProducts(row.top_productos_json),
  };
}

function mapProductRow(row: Record<string, unknown>): ProductCatalogItem {
  const existenciasAbiertas = Math.trunc(toNumber(row.existencias_abiertas, 0));
  return {
    productoId: Math.trunc(toNumber(row.producto_id, 0)),
    nombre: toStringValue(row.nombre),
    presentacion: toStringValue(row.presentacion),
    categoria: toStringValue(row.categoria),
    precioVenta: toNumber(row.precio_venta, 0),
    costo: toNumber(row.costo, 0),
    requiereReceta: toBoolean(row.requiere_receta, true),
    existenciasAbiertas,
    disponible: existenciasAbiertas > 0,
  };
}

export class DbMarketingRepository implements MarketingRepository {
  private readonly client: McpDbClient;
  private readonly pageSize: number;
  private readonly cacheTtlMs: number;
  private readonly listeners = new Set<(fingerprint: DbFingerprint) => void>();

  private lastFingerprint: DbFingerprint | null = null;
  private lastFingerprintCheckedAt = 0;
  private cachedSnapshot: CustomerDatasetSnapshot | null = null;
  private cachedCatalog: ProductCatalogItem[] | null = null;
  private cachedCatalogFingerprint: DbFingerprint | null = null;

  constructor(options: DbMarketingRepositoryOptions) {
    this.client = options.client;
    this.pageSize = options.pageSize ?? DEFAULT_PAGE_SIZE;
    this.cacheTtlMs = options.cacheTtlMs ?? DEFAULT_CACHE_TTL_MS;
  }

  public onDatabaseChanged(listener: (fingerprint: DbFingerprint) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  public invalidateCache(): void {
    this.cachedSnapshot = null;
    this.cachedCatalog = null;
    this.cachedCatalogFingerprint = null;
    this.lastFingerprintCheckedAt = 0;
  }

  public async getCustomerSnapshot(callerClaims?: AuthClaims): Promise<CustomerDatasetSnapshot> {
    const fingerprint = await this.refreshFingerprintIfNeeded(callerClaims);

    if (
      this.cachedSnapshot !== null &&
      fingerprintsEqual(this.cachedSnapshot.fingerprint, fingerprint)
    ) {
      return this.cachedSnapshot;
    }

    const { rows } = await this.fetchAllPages(
      (limit, offset) => buildCustomerProfilesPageSql(limit, offset),
      callerClaims,
    );

    const clientes = rows.map(mapCustomerRow);
    const firstRow = rows[0];
    const fechaCorte =
      firstRow !== undefined
        ? toStringValue(firstRow.fecha_corte, fingerprint.maxFechaVenta.slice(0, 10))
        : fingerprint.maxFechaVenta.slice(0, 10);

    const snapshot: CustomerDatasetSnapshot = {
      fingerprint,
      fechaCorte,
      clientes,
    };

    this.cachedSnapshot = snapshot;
    return snapshot;
  }

  public async getProductCatalog(callerClaims?: AuthClaims): Promise<ProductCatalogItem[]> {
    const fingerprint = await this.refreshFingerprintIfNeeded(callerClaims);

    if (
      this.cachedCatalog !== null &&
      this.cachedCatalogFingerprint !== null &&
      fingerprintsEqual(this.cachedCatalogFingerprint, fingerprint)
    ) {
      return this.cachedCatalog;
    }

    const { rows } = await this.fetchAllPages(
      (limit, offset) => buildProductCatalogSql(limit, offset),
      callerClaims,
    );

    const catalog = rows.map(mapProductRow);
    this.cachedCatalog = catalog;
    this.cachedCatalogFingerprint = fingerprint;
    return catalog;
  }

  private async refreshFingerprintIfNeeded(callerClaims?: AuthClaims): Promise<DbFingerprint> {
    const now = Date.now();
    if (
      this.lastFingerprint !== null &&
      now - this.lastFingerprintCheckedAt < this.cacheTtlMs
    ) {
      return this.lastFingerprint;
    }

    const result = await this.client.queryObjects(buildFingerprintSql(), 1, callerClaims);
    const row = result.rows[0];
    if (row === undefined) {
      throw new DatabaseMcpError('La consulta de huella de ventas no devolvio resultados.');
    }

    const current: DbFingerprint = {
      totalVentas: Math.trunc(toNumber(row.total_ventas, 0)),
      maxFechaVenta: toStringValue(row.max_fecha_venta, ''),
      ventasIdentificadas: Math.trunc(toNumber(row.ventas_identificadas, 0)),
    };

    const previous = this.lastFingerprint;
    this.lastFingerprint = current;
    this.lastFingerprintCheckedAt = now;

    if (previous !== null && !fingerprintsEqual(previous, current)) {
      this.cachedSnapshot = null;
      this.cachedCatalog = null;
      this.cachedCatalogFingerprint = null;
      for (const listener of this.listeners) {
        listener(current);
      }
    }

    return current;
  }

  private async fetchAllPages(
    buildSql: (limit: number, offset: number) => string,
    callerClaims?: AuthClaims,
  ): Promise<{ rows: Record<string, unknown>[] }> {
    const allRows: Record<string, unknown>[] = [];
    let offset = 0;

    while (true) {
      const sql = buildSql(this.pageSize, offset);
      const page = await this.client.queryObjects(sql, this.pageSize, callerClaims);

      if (page.rows.length === 0) {
        break;
      }

      allRows.push(...page.rows);

      if (!page.truncado && page.rows.length < page.limiteAplicado) {
        break;
      }

      const step = page.rows.length;
      if (step <= 0) {
        break;
      }
      offset += step;
    }

    return { rows: allRows };
  }
}
