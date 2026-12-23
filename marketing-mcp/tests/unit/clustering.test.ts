import { describe, expect, it } from 'vitest';
import {
  ClusteringService,
  ClusteringValidationError,
  SEEDS,
  SegmentationNotActiveError,
  computeKneedleScores,
  computeSilhouetteScore,
  euclideanDistance,
  renderEvaluateKMarkdown,
} from '../../src/domain/clustering.js';
import {
  buildCampaignProposal,
  inferSegmentNameAndArchetype,
} from '../../src/domain/namingAndCampaigns.js';
import type {
  AssociationRule,
  CustomerDatasetSnapshot,
  CustomerProfile,
  DbFingerprint,
  ProductCatalogItem,
  SegmentProfile,
} from '../../src/domain/types.js';
import {
  extractCustomerVector,
  fitStandardScaler,
  getVariableDefinitions,
  inverseTransformCentroid,
  resolveClusteringVariables,
  slugifyDimensionKey,
  transformVector,
} from '../../src/domain/variables.js';

function makeCustomer(overrides: Partial<CustomerProfile> & { clienteId: number }): CustomerProfile {
  return {
    nombre: `Cliente ${overrides.clienteId}`,
    correoDisponible: true,
    municipio: 'Municipio Central',
    afiliadoLealtad: true,
    fechaRegistro: '2025-01-15',
    tieneCompras: true,
    recenciaDias: 10,
    frecuenciaCompras: 10,
    montoTotal: 500,
    ticketPromedio: 50,
    diasEntreComprasPromedio: 15,
    tendenciaGasto30d: 1.0,
    usoPromocionesPct: 0.1,
    diversidadCategorias: 3,
    concentracionSucursalPct: 0.8,
    antiguedadDias: 300,
    categoriaPreferida: 'Categoria Alfa',
    participacionCategorias: { 'Categoria Alfa': 0.7, 'Categoria Beta': 0.3 },
    sucursalHabitual: 'Sucursal Norte',
    regionHabitual: 'Region Central',
    participacionSucursales: { 'Sucursal Norte': 0.8, 'Sucursal Sur': 0.2 },
    topProductos: [
      {
        productoId: 101,
        nombre: 'Producto Base 1',
        presentacion: 'caja x 10',
        categoria: 'Categoria Alfa',
        unidades: 5,
        gasto: 200,
      },
    ],
    ...overrides,
  };
}

function buildThreeClusterSnapshot(fingerprint?: Partial<DbFingerprint>): CustomerDatasetSnapshot {
  const clientes: CustomerProfile[] = [];

  // Cluster A: High-value frequent buyers (monto ~ 2400)
  for (let i = 1; i <= 10; i++) {
    const jitter = (i - 5.5) * 0.5;
    clientes.push(
      makeCustomer({
        clienteId: i,
        recenciaDias: 3 + (i % 3),
        frecuenciaCompras: 28 + (i % 4),
        montoTotal: 2400 + jitter * 20,
        ticketPromedio: 85 + jitter,
        usoPromocionesPct: 0.08 + (i % 3) * 0.01,
        diversidadCategorias: 6 + (i % 2),
        concentracionSucursalPct: 0.9,
        afiliadoLealtad: true,
        correoDisponible: true,
        categoriaPreferida: 'Cuidado Especial',
        participacionCategorias: { 'Cuidado Especial': 0.75, 'Bienestar Diario': 0.25 },
        sucursalHabitual: 'Sucursal Central',
        participacionSucursales: { 'Sucursal Central': 0.9, 'Sucursal Este': 0.1 },
        topProductos: [
          {
            productoId: 1,
            nombre: 'Articulo Premium A',
            presentacion: 'frasco x 30',
            categoria: 'Cuidado Especial',
            unidades: 10,
            gasto: 1500,
          },
        ],
      }),
    );
  }

  // Cluster B: Promo-sensitive medium buyers (monto ~ 750)
  for (let i = 11; i <= 20; i++) {
    const jitter = (i - 15.5) * 0.5;
    clientes.push(
      makeCustomer({
        clienteId: i,
        recenciaDias: 18 + (i % 4),
        frecuenciaCompras: 12 + (i % 3),
        montoTotal: 750 + jitter * 12,
        ticketPromedio: 60 + jitter,
        usoPromocionesPct: 0.75 + (i % 3) * 0.02,
        diversidadCategorias: 3 + (i % 2),
        concentracionSucursalPct: 0.5,
        afiliadoLealtad: i % 2 === 0,
        correoDisponible: true,
        categoriaPreferida: 'Higiene Personal',
        participacionCategorias: { 'Higiene Personal': 0.8, 'Bienestar Diario': 0.2 },
        sucursalHabitual: 'Sucursal Este',
        participacionSucursales: { 'Sucursal Este': 0.5, 'Sucursal Central': 0.5 },
        topProductos: [
          {
            productoId: 2,
            nombre: 'Articulo Promo B',
            presentacion: 'envase x 200ml',
            categoria: 'Higiene Personal',
            unidades: 8,
            gasto: 400,
          },
        ],
      }),
    );
  }

  // Cluster C: Cooling-off low-spend buyers (monto ~ 120)
  for (let i = 21; i <= 30; i++) {
    const jitter = (i - 25.5) * 0.5;
    clientes.push(
      makeCustomer({
        clienteId: i,
        recenciaDias: 95 + (i % 6),
        frecuenciaCompras: 2 + (i % 2),
        montoTotal: 120 + jitter * 5,
        ticketPromedio: 35 + jitter,
        usoPromocionesPct: 0.05 + (i % 2) * 0.02,
        diversidadCategorias: 1,
        concentracionSucursalPct: 0.95,
        afiliadoLealtad: false,
        correoDisponible: false,
        categoriaPreferida: 'Basicos Generales',
        participacionCategorias: { 'Basicos Generales': 1.0 },
        sucursalHabitual: 'Sucursal Oeste',
        participacionSucursales: { 'Sucursal Oeste': 0.95, 'Sucursal Central': 0.05 },
        topProductos: [
          {
            productoId: 3,
            nombre: 'Articulo Basico C',
            presentacion: 'blister x 12',
            categoria: 'Basicos Generales',
            unidades: 2,
            gasto: 70,
          },
        ],
      }),
    );
  }

  // Inactive customer with zero purchases
  clientes.push(
    makeCustomer({
      clienteId: 99,
      nombre: 'Cliente Sin Compras',
      tieneCompras: false,
      recenciaDias: 0,
      frecuenciaCompras: 0,
      montoTotal: 0,
      ticketPromedio: 0,
      usoPromocionesPct: 0,
      diversidadCategorias: 0,
      concentracionSucursalPct: 0,
      categoriaPreferida: null,
      participacionCategorias: {},
      sucursalHabitual: null,
      regionHabitual: null,
      participacionSucursales: {},
      topProductos: [],
    }),
  );

  return {
    fingerprint: {
      totalVentas: fingerprint?.totalVentas ?? 500,
      maxFechaVenta: fingerprint?.maxFechaVenta ?? '2026-10-31',
      ventasIdentificadas: fingerprint?.ventasIdentificadas ?? 420,
    },
    fechaCorte: '2026-10-31',
    clientes,
  };
}

describe('variables and StandardScaler', () => {
  it('normalizes dimension keys removing accents into snake_case', () => {
    expect(slugifyDimensionKey('Analgésicos & Antiinflamatorios')).toBe(
      'analgesicos_antiinflamatorios',
    );
    expect(slugifyDimensionKey('  Sucursal Zona 10 - Norte  ')).toBe('sucursal_zona_10_norte');
  });

  it('discovers default and dynamic pct_cat_* / pct_suc_* variables and validates requests', () => {
    const customers = [
      makeCustomer({
        clienteId: 1,
        participacionCategorias: { 'Cuidado Dérmico': 0.6, 'Nutrición Básica': 0.4 },
        participacionSucursales: { 'Sucursal Álamos': 1.0 },
      }),
    ];

    const defs = getVariableDefinitions(customers);
    const names = defs.map((d) => d.nombre);
    expect(defs.filter((d) => d.porDefecto)).toHaveLength(7);
    expect(names).toContain('pct_cat_cuidado_dermico');
    expect(names).toContain('pct_cat_nutricion_basica');
    expect(names).toContain('pct_suc_sucursal_alamos');

    const defaults = resolveClusteringVariables(undefined, customers);
    expect(defaults).toHaveLength(7);

    const custom = resolveClusteringVariables(
      ['monto_total', 'pct_cat_cuidado_dermico', 'pct_suc_sucursal_alamos'],
      customers,
    );
    expect(custom).toEqual(['monto_total', 'pct_cat_cuidado_dermico', 'pct_suc_sucursal_alamos']);

    const vector = extractCustomerVector(customers[0]!, custom);
    expect(vector).toEqual([500, 0.6, 1.0]);

    expect(() => resolveClusteringVariables([], customers)).toThrow(ClusteringValidationError);
    expect(() =>
      resolveClusteringVariables(['monto_total', 'monto_total'], customers),
    ).toThrow(ClusteringValidationError);
    expect(() =>
      resolveClusteringVariables(['monto_total', 'variable_inexistente'], customers),
    ).toThrow(ClusteringValidationError);
  });

  it('scales with population std, handles constant columns (std = 0) without NaN, and inverts centroids', () => {
    const variables = ['var_a', 'var_const_int', 'var_const_frac'];
    const matrix = [
      [10, 5, 0.3],
      [20, 5, 0.3],
      [30, 5, 0.3],
    ];

    const { scaledMatrix, scaler } = fitStandardScaler(matrix, variables);
    expect(scaler.means[0]).toBeCloseTo(20, 8);
    expect(scaler.stds[0]).toBeCloseTo(Math.sqrt(200 / 3), 8);
    expect(scaler.stds[1]).toBe(0);
    expect(scaler.stds[2]).toBe(0);

    for (const row of scaledMatrix) {
      expect(row[1]).toBe(0);
      expect(row[2]).toBe(0);
      expect(row.every((v) => Number.isFinite(v))).toBe(true);
    }

    const transformed = transformVector([20, 99, 0.3], scaler);
    expect(transformed[0]).toBeCloseTo(0, 8);
    expect(transformed[1]).toBe(0);
    expect(transformed[2]).toBe(0);

    const inverted = inverseTransformCentroid(scaledMatrix[2]!, scaler);
    expect(inverted['var_a']).toBeCloseTo(30, 8);
    expect(inverted['var_const_int']).toBeCloseTo(5, 8);
    expect(inverted['var_const_frac']).toBeCloseTo(0.3, 8);
  });
});

describe('pure clustering math helpers', () => {
  it('computes Euclidean distance, silhouette score, and Kneedle elbow scores accurately', () => {
    expect(euclideanDistance([0, 0], [3, 4])).toBeCloseTo(5, 8);

    const points = [
      [0, 0],
      [0.1, 0],
      [0, 0.1],
      [10, 10],
      [10.1, 10],
      [10, 10.1],
    ];
    const sil = computeSilhouetteScore(points, [0, 0, 0, 1, 1, 1]);
    expect(sil).toBeGreaterThan(0.95);

    const kneedle = computeKneedleScores([
      { k: 2, inercia: 200 },
      { k: 3, inercia: 25 },
      { k: 4, inercia: 20 },
      { k: 5, inercia: 17 },
      { k: 6, inercia: 15 },
    ]);
    expect(kneedle[1]).toBeCloseTo(1, 6);
    expect(kneedle[0]).toBe(0);
    expect(kneedle[4]).toBe(0);
  });
});

describe('ClusteringService', () => {
  it('starts without active segmentation and throws SegmentationNotActiveError before segmenting', () => {
    const service = new ClusteringService();
    const snapshot = buildThreeClusterSnapshot();

    expect(SEEDS).toEqual([42, 101, 202, 303, 404]);
    expect(service.getCurrentState()).toBeNull();
    expect(() => service.describeSegment(1)).toThrow(SegmentationNotActiveError);
    expect(() => service.getCustomerSegment(snapshot, 1)).toThrow(SegmentationNotActiveError);
  });

  it('reproducibly identifies kSugerido=3 with high silhouette on 3 well-separated clusters', () => {
    const snapshot = buildThreeClusterSnapshot();
    const serviceA = new ClusteringService();
    const serviceB = new ClusteringService();

    const evalA = serviceA.evaluateK(snapshot, 2, 6);
    const evalB = serviceB.evaluateK(snapshot, 2, 6);

    expect(evalA.result.kSugerido).toBe(3);
    expect(evalA.result.kMaxSilueta).toBe(3);
    expect(evalA.result.totalClientesActivos).toBe(30);

    const rowK3 = evalA.result.filas.find((r) => r.k === 3);
    expect(rowK3).toBeDefined();
    expect(rowK3!.silueta).toBeGreaterThan(0.5);
    expect(evalA.result).toEqual(evalB.result);

    expect(evalA.markdown).toContain('| k | Inercia (WCSS) | Silueta |');
    expect(evalA.markdown).toContain('█');
    expect(evalA.markdown).toContain('Grafica de Inercia');
    expect(evalA.markdown).toContain('Grafica de Coeficiente de Silueta');
    expect(renderEvaluateKMarkdown(evalA.result)).toBe(evalA.markdown);
  });

  it('caps kMaxEfectivo when there are few active customers and validates small datasets', () => {
    const service = new ClusteringService();
    const smallSnapshot: CustomerDatasetSnapshot = {
      fingerprint: { totalVentas: 10, maxFechaVenta: '2026-10-31', ventasIdentificadas: 10 },
      fechaCorte: '2026-10-31',
      clientes: [
        makeCustomer({ clienteId: 1, montoTotal: 100, recenciaDias: 5, frecuenciaCompras: 2 }),
        makeCustomer({ clienteId: 2, montoTotal: 200, recenciaDias: 10, frecuenciaCompras: 4 }),
        makeCustomer({ clienteId: 3, montoTotal: 900, recenciaDias: 2, frecuenciaCompras: 15 }),
        makeCustomer({ clienteId: 4, montoTotal: 950, recenciaDias: 3, frecuenciaCompras: 16 }),
        makeCustomer({ clienteId: 5, montoTotal: 50, recenciaDias: 80, frecuenciaCompras: 1 }),
        makeCustomer({ clienteId: 6, tieneCompras: false }),
      ],
    };

    const { result } = service.evaluateK(smallSnapshot, 2, 10);
    expect(result.kMaxSolicitado).toBe(10);
    expect(result.kMaxEfectivo).toBe(4);
    expect(result.filas.map((r) => r.k)).toEqual([2, 3, 4]);

    const tinySnapshot: CustomerDatasetSnapshot = {
      ...smallSnapshot,
      clientes: smallSnapshot.clientes.slice(0, 2),
    };
    expect(() => service.evaluateK(tinySnapshot, 2, 5)).toThrow(ClusteringValidationError);
  });

  it('reindexes segments deterministically 1..k from highest to lowest montoPromedio and resolves customer statuses', () => {
    const snapshot = buildThreeClusterSnapshot();
    const service1 = new ClusteringService();
    const service2 = new ClusteringService();

    const state1 = service1.segmentCustomers(snapshot, 3);
    const state2 = service2.segmentCustomers(snapshot, 3);

    expect(state1.k).toBe(3);
    expect(state1.totalClientesActivos).toBe(30);
    expect(state1.totalClientesSinCompras).toBe(1);
    expect(state1.silueta).toBeGreaterThan(0.5);
    expect(state1.segmentos.map((s) => s.segmentoId)).toEqual([1, 2, 3]);
    expect(state1.segmentos[0]!.montoPromedio).toBeGreaterThan(state1.segmentos[1]!.montoPromedio);
    expect(state1.segmentos[1]!.montoPromedio).toBeGreaterThan(state1.segmentos[2]!.montoPromedio);
    expect(state1.asignacionesPorCliente).toEqual(state2.asignacionesPorCliente);

    // Segment descriptions and bounds validation
    const seg1 = service1.describeSegment(1);
    expect(seg1.segmentoId).toBe(1);
    expect(seg1.nombre).toContain('Cuidado Especial');
    expect(() => service1.describeSegment(0)).toThrow(ClusteringValidationError);
    expect(() => service1.describeSegment(4)).toThrow(ClusteringValidationError);

    // getCustomerSegment: asignado, sin_compras, no_encontrado
    const assigned = service1.getCustomerSegment(snapshot, 1);
    expect(assigned.status).toBe('asignado');
    expect(assigned.segmentoId).toBe(1);
    expect(assigned.distanciaCentroide).not.toBeNull();
    expect(assigned.distanciaMediaCluster).not.toBeNull();

    const noPurchases = service1.getCustomerSegment(snapshot, 99);
    expect(noPurchases.status).toBe('sin_compras');
    expect(noPurchases.segmentoId).toBeNull();
    expect(noPurchases.nombre).toBe('Cliente Sin Compras');

    const notFound = service1.getCustomerSegment(snapshot, 9999);
    expect(notFound.status).toBe('no_encontrado');
    expect(notFound.segmentoId).toBeNull();
    expect(notFound.nombre).toBeNull();
  });

  it('invalidates active segmentation when DbFingerprint changes', () => {
    const snapshot = buildThreeClusterSnapshot();
    const service = new ClusteringService();
    service.segmentCustomers(snapshot, 3);

    expect(service.getCurrentState()).not.toBeNull();
    expect(service.syncWithFingerprint(snapshot.fingerprint)).toBe(false);
    expect(service.getCurrentState()).not.toBeNull();

    const changedFingerprint: DbFingerprint = {
      ...snapshot.fingerprint,
      totalVentas: snapshot.fingerprint.totalVentas + 1,
    };
    expect(service.syncWithFingerprint(changedFingerprint)).toBe(true);
    expect(service.getCurrentState()).toBeNull();
    expect(() => service.describeSegment(1)).toThrow(SegmentationNotActiveError);
  });
});

describe('namingAndCampaigns', () => {
  it('infers dynamic segment archetypes without hardcoded product names', () => {
    expect(
      inferSegmentNameAndArchetype(
        { recencia_dias: 1.4, frecuencia_compras: -0.9, monto_total: -0.6 },
        'Categoria X',
      ),
    ).toEqual({ arquetipo: 'En enfriamiento', nombre: 'En enfriamiento · Categoria X' });

    expect(
      inferSegmentNameAndArchetype(
        { recencia_dias: -0.9, frecuencia_compras: 1.5, monto_total: 0.2 },
        null,
      ),
    ).toEqual({ arquetipo: 'Fieles recurrentes', nombre: 'Fieles recurrentes' });

    expect(
      inferSegmentNameAndArchetype({ uso_promociones_pct: 1.3 }, 'Categoria Promo'),
    ).toEqual({
      arquetipo: 'Sensibles a promociones',
      nombre: 'Sensibles a promociones · Categoria Promo',
    });
  });

  function makeSegment(overrides?: Partial<SegmentProfile>): SegmentProfile {
    return {
      segmentoId: 1,
      nombre: 'Alto valor · Cuidado Clinico',
      arquetipo: 'Alto valor',
      tamano: 25,
      porcentajeClientes: 33.33,
      centroideOriginal: { monto_total: 1500 },
      centroideZScore: { monto_total: 1.2, recencia_dias: -0.6 },
      recenciaPromedio: 8,
      frecuenciaPromedio: 15,
      montoPromedio: 1500,
      ticketPromedio: 100,
      usoPromocionesPromedio: 0.15,
      diversidadCategoriasPromedio: 4,
      concentracionSucursalPromedio: 0.85,
      porcentajeAfiliadosLealtad: 80,
      porcentajeCorreoDisponible: 75,
      categoriasPrincipales: [{ categoria: 'Cuidado Clinico', participacion: 0.7 }],
      sucursalesPrincipales: [{ sucursal: 'Sucursal Central', participacion: 0.85 }],
      regionesPrincipales: [{ region: 'Metropolitana', participacion: 1 }],
      topProductos: [
        {
          productoId: 10,
          nombre: 'Tratamiento Rx 1',
          presentacion: 'caja x 30',
          categoria: 'Cuidado Clinico',
          unidades: 40,
          gasto: 4000,
        },
        {
          productoId: 20,
          nombre: 'Producto OTC 1',
          presentacion: 'frasco x 120ml',
          categoria: 'Bienestar',
          unidades: 25,
          gasto: 1500,
        },
      ],
      distanciaMediaCentroide: 0.85,
      ...overrides,
    };
  }

  it('enforces 0% discount on prescription items and margin-safe discount on OTC items including rule consequents', () => {
    const catalog: ProductCatalogItem[] = [
      {
        productoId: 10,
        nombre: 'Tratamiento Rx 1',
        presentacion: 'caja x 30',
        categoria: 'Cuidado Clinico',
        precioVenta: 120,
        costo: 60,
        requiereReceta: true,
        existenciasAbiertas: 50,
        disponible: true,
      },
      {
        productoId: 20,
        nombre: 'Producto OTC 1',
        presentacion: 'frasco x 120ml',
        categoria: 'Bienestar',
        precioVenta: 100,
        costo: 60,
        requiereReceta: false,
        existenciasAbiertas: 30,
        disponible: true,
      },
      {
        productoId: 30,
        nombre: 'Complemento OTC Regla',
        presentacion: 'paquete x 20',
        categoria: 'Bienestar',
        precioVenta: 80,
        costo: 56, // 30% margin -> minOtcMargenPct = 30 -> 0.35 * 30 = 10.5 -> 11%
        requiereReceta: false,
        existenciasAbiertas: 18,
        disponible: true,
      },
      {
        productoId: 40,
        nombre: 'Sin Stock OTC',
        presentacion: 'unidad',
        categoria: 'Bienestar',
        precioVenta: 50,
        costo: 20,
        requiereReceta: false,
        existenciasAbiertas: 0,
        disponible: false,
      },
    ];

    const rules: AssociationRule[] = [
      {
        antecedents: [{ producto_id: 10, nombre: 'Tratamiento Rx 1', presentacion: 'caja x 30' }],
        consequents: [
          { producto_id: 30, nombre: 'Complemento OTC Regla', presentacion: 'paquete x 20' },
          { producto_id: 40, nombre: 'Sin Stock OTC', presentacion: 'unidad' },
        ],
        support: 0.08,
        confidence: 0.6,
        lift: 2.9,
      },
    ];

    const proposal = buildCampaignProposal({
      segment: makeSegment(),
      catalog,
      associationRules: rules,
      rulesMetadata: { version: '1.0.0', fechaCorte: '2026-10-31' },
    });

    expect(proposal.soloAdherenciaSinDescuento).toBe(false);
    expect(proposal.descuentoPct).toBe(11);
    expect(proposal.modeloReglasVersion).toBe('1.0.0');
    expect(proposal.productos.some((p) => p.productoId === 40)).toBe(false);

    const rxItem = proposal.productos.find((p) => p.productoId === 10);
    expect(rxItem).toBeDefined();
    expect(rxItem!.requiereReceta).toBe(true);
    expect(rxItem!.descuentoSugeridoPct).toBe(0);
    expect(rxItem!.notaClinica).toBe(
      'Medicamento sujeto a prescripcion: excluido de descuento promocional',
    );

    const otcItems = proposal.productos.filter((p) => !p.requiereReceta);
    expect(otcItems.length).toBe(2);
    expect(otcItems.some((p) => p.productoId === 30 && p.origen === 'regla_asociacion')).toBe(true);
    for (const item of otcItems) {
      expect(item.descuentoSugeridoPct).toBe(11);
      expect(item.descuentoSugeridoPct).toBeLessThan(item.margenPct);
      expect(item.precioVenta * (1 - item.descuentoSugeridoPct / 100)).toBeGreaterThan(item.costo);
    }
  });

  it('activates adherence-only mode with 0% discount when all selected products require prescription', () => {
    const catalog: ProductCatalogItem[] = [
      {
        productoId: 10,
        nombre: 'Tratamiento Rx 1',
        presentacion: 'caja x 30',
        categoria: 'Cuidado Clinico',
        precioVenta: 120,
        costo: 50,
        requiereReceta: true,
        existenciasAbiertas: 40,
        disponible: true,
      },
    ];

    const segment = makeSegment({
      topProductos: [
        {
          productoId: 10,
          nombre: 'Tratamiento Rx 1',
          presentacion: 'caja x 30',
          categoria: 'Cuidado Clinico',
          unidades: 40,
          gasto: 4000,
        },
      ],
      porcentajeCorreoDisponible: 20,
      porcentajeAfiliadosLealtad: 30,
    });

    const proposal = buildCampaignProposal({
      segment,
      catalog,
      objetivo: 'Seguimiento terapeutico',
    });

    expect(proposal.objetivo).toBe('Seguimiento terapeutico');
    expect(proposal.soloAdherenciaSinDescuento).toBe(true);
    expect(proposal.descuentoPct).toBe(0);
    expect(proposal.productos).toHaveLength(1);
    expect(proposal.productos[0]!.descuentoSugeridoPct).toBe(0);
    expect(proposal.mensaje.toLowerCase()).toContain('adherencia');
    expect(proposal.canal).toContain('Sucursal Central');
  });

  it('strictly keeps discounted OTC price above cost even on ultra-thin or zero margins', () => {
    const thinMarginCatalog: ProductCatalogItem[] = [
      {
        productoId: 20,
        nombre: 'Producto Margen Minimo',
        presentacion: 'unidad',
        categoria: 'Bienestar',
        precioVenta: 100,
        costo: 97, // 3% margin -> 5% floor must be capped down to 2%
        requiereReceta: false,
        existenciasAbiertas: 10,
        disponible: true,
      },
    ];

    const segment = makeSegment({
      topProductos: [
        {
          productoId: 20,
          nombre: 'Producto Margen Minimo',
          presentacion: 'unidad',
          categoria: 'Bienestar',
          unidades: 10,
          gasto: 1000,
        },
      ],
    });

    const thinProposal = buildCampaignProposal({ segment, catalog: thinMarginCatalog });
    expect(thinProposal.descuentoPct).toBe(2);
    expect(100 * (1 - thinProposal.descuentoPct / 100)).toBeGreaterThan(97);

    const zeroMarginCatalog: ProductCatalogItem[] = [
      {
        productoId: 20,
        nombre: 'Producto Sin Margen',
        presentacion: 'unidad',
        categoria: 'Bienestar',
        precioVenta: 50,
        costo: 55,
        requiereReceta: false,
        existenciasAbiertas: 10,
        disponible: true,
      },
    ];

    const zeroProposal = buildCampaignProposal({ segment, catalog: zeroMarginCatalog });
    expect(zeroProposal.descuentoPct).toBe(0);
    expect(zeroProposal.productos[0]!.descuentoSugeridoPct).toBe(0);
  });
});
