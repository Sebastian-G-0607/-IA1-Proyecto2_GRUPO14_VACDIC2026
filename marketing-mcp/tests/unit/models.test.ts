import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  AssociationRulesService,
  normalizeSearchText,
} from '../../src/domain/associationRules.js';
import {
  ChurnModelService,
  ModelNotLoadedError,
  ModelValidationError,
  extractChurnFeatureValue,
} from '../../src/domain/churnModel.js';
import type {
  CustomerDatasetSnapshot,
  CustomerProfile,
  ProductCatalogItem,
  SegmentationState,
} from '../../src/domain/types.js';
import {
  DEFAULT_TEST_CHURN_BIAS,
  DEFAULT_TEST_CHURN_WEIGHTS,
  writeTestPhase2Artifacts,
} from '../helpers/makeTestOnnx.js';

function sigmoid(x: number): number {
  return 1 / (1 + Math.exp(-x));
}

function makeCustomer(overrides: Partial<CustomerProfile> & { clienteId: number }): CustomerProfile {
  return {
    clienteId: overrides.clienteId,
    nombre: overrides.nombre ?? `Cliente ${overrides.clienteId}`,
    correoDisponible: overrides.correoDisponible ?? true,
    municipio: overrides.municipio ?? 'Guatemala',
    afiliadoLealtad: overrides.afiliadoLealtad ?? false,
    fechaRegistro: overrides.fechaRegistro ?? '2025-01-15',
    tieneCompras: overrides.tieneCompras ?? true,
    recenciaDias: overrides.recenciaDias ?? 20,
    frecuenciaCompras: overrides.frecuenciaCompras ?? 5,
    montoTotal: overrides.montoTotal ?? 300,
    ticketPromedio: overrides.ticketPromedio ?? 60,
    diasEntreComprasPromedio: overrides.diasEntreComprasPromedio ?? 18,
    tendenciaGasto30d: overrides.tendenciaGasto30d ?? 0.9,
    usoPromocionesPct: overrides.usoPromocionesPct ?? 0.1,
    diversidadCategorias: overrides.diversidadCategorias ?? 3,
    concentracionSucursalPct: overrides.concentracionSucursalPct ?? 0.7,
    antiguedadDias: overrides.antiguedadDias ?? 250,
    categoriaPreferida: overrides.categoriaPreferida ?? 'Respiratorio',
    participacionCategorias: overrides.participacionCategorias ?? { Respiratorio: 1 },
    sucursalHabitual: overrides.sucursalHabitual ?? 'Central',
    regionHabitual: overrides.regionHabitual ?? 'Metropolitana',
    participacionSucursales: overrides.participacionSucursales ?? { Central: 1 },
    topProductos: overrides.topProductos ?? [],
  };
}

function makeSnapshot(clientes: CustomerProfile[]): CustomerDatasetSnapshot {
  return {
    fingerprint: {
      totalVentas: 100,
      maxFechaVenta: '2026-11-30',
      ventasIdentificadas: 90,
    },
    fechaCorte: '2026-11-30',
    clientes,
  };
}

function makeSegmentation(assignments: Record<number, number>): SegmentationState {
  return {
    segmentacionId: 'seg-test-1',
    k: 2,
    silueta: 0.62,
    inercia: 12.5,
    fechaEjecucion: '2026-12-01T00:00:00.000Z',
    fechaCorteDatos: '2026-11-30',
    fingerprint: {
      totalVentas: 100,
      maxFechaVenta: '2026-11-30',
      ventasIdentificadas: 90,
    },
    variables: ['recencia_dias', 'frecuencia_compras', 'monto_total'],
    scaler: {
      variables: ['recencia_dias', 'frecuencia_compras', 'monto_total'],
      means: [25, 6, 400],
      stds: [15, 3, 200],
    },
    centroidesScaled: [
      [-0.5, 0.8, 0.9],
      [0.8, -0.7, -0.6],
    ],
    asignacionesPorCliente: assignments,
    distanciasPorCliente: {},
    segmentos: [
      {
        segmentoId: 1,
        nombre: 'Alto valor - Respiratorio',
        arquetipo: 'Alto valor',
        tamano: 2,
        porcentajeClientes: 50,
        centroideOriginal: {},
        centroideZScore: {},
        recenciaPromedio: 10,
        frecuenciaPromedio: 10,
        montoPromedio: 800,
        ticketPromedio: 80,
        usoPromocionesPromedio: 0.1,
        diversidadCategoriasPromedio: 4,
        concentracionSucursalPromedio: 0.7,
        porcentajeAfiliadosLealtad: 80,
        porcentajeCorreoDisponible: 90,
        categoriasPrincipales: [],
        sucursalesPrincipales: [],
        regionesPrincipales: [],
        topProductos: [],
        distanciaMediaCentroide: 0.5,
      },
      {
        segmentoId: 2,
        nombre: 'En enfriamiento - Analgesicos',
        arquetipo: 'En enfriamiento',
        tamano: 2,
        porcentajeClientes: 50,
        centroideOriginal: {},
        centroideZScore: {},
        recenciaPromedio: 65,
        frecuenciaPromedio: 2,
        montoPromedio: 150,
        ticketPromedio: 75,
        usoPromocionesPromedio: 0.2,
        diversidadCategoriasPromedio: 2,
        concentracionSucursalPromedio: 0.8,
        porcentajeAfiliadosLealtad: 20,
        porcentajeCorreoDisponible: 60,
        categoriasPrincipales: [],
        sucursalesPrincipales: [],
        regionesPrincipales: [],
        topProductos: [],
        distanciaMediaCentroide: 0.6,
      },
    ],
    totalClientesActivos: Object.keys(assignments).length,
    totalClientesSinCompras: 1,
  };
}

const tempDirs: string[] = [];

function createTempDir(): string {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'marketing-mcp-models-'));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir) {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe('Modo degradado Fase 1 (directorio de modelos vacio)', () => {
  it('permite iniciar sin artefactos y lanza ModelNotLoadedError al invocar prediccion o reglas', async () => {
    const emptyDir = createTempDir();

    const churnService = await ChurnModelService.loadFromDir(emptyDir);
    const rulesService = AssociationRulesService.loadFromDir(emptyDir);

    expect(churnService.isLoaded()).toBe(false);
    expect(churnService.getMetadataOrNull()).toBeNull();
    expect(() => churnService.getMetadata()).toThrow(ModelNotLoadedError);

    expect(rulesService.isLoaded()).toBe(false);
    expect(rulesService.getMetadataOrNull()).toBeNull();
    expect(() => rulesService.getMetadata()).toThrow(ModelNotLoadedError);

    const snapshot = makeSnapshot([makeCustomer({ clienteId: 1 })]);
    await expect(churnService.predictCustomerChurn(snapshot, 1)).rejects.toThrow(
      ModelNotLoadedError
    );
    await expect(churnService.getCustomersAtRisk(snapshot)).rejects.toThrow(ModelNotLoadedError);

    expect(() => rulesService.getTopRules(5)).toThrow(ModelNotLoadedError);
    expect(() =>
      rulesService.getRelatedProducts({
        producto: 'Antigripal',
        role: 'gerente',
        catalog: [],
      })
    ).toThrow(ModelNotLoadedError);
  });

  it('lanza ModelValidationError si faltan artefactos pareados o el JSON es invalido', async () => {
    const partialDir = createTempDir();
    mkdirSync(path.join(partialDir, 'abandono'), { recursive: true });
    writeFileSync(path.join(partialDir, 'abandono', 'metrics.json'), '{}');

    await expect(ChurnModelService.loadFromDir(partialDir)).rejects.toThrow(ModelValidationError);

    const badRulesDir = createTempDir();
    mkdirSync(path.join(badRulesDir, 'reglas'), { recursive: true });
    writeFileSync(path.join(badRulesDir, 'reglas', 'rules.json'), '{}');

    expect(() => AssociationRulesService.loadFromDir(badRulesDir)).toThrow(ModelValidationError);
  });
});

describe('ChurnModelService con onnxruntime-node real', () => {
  it('extrae correctamente todas las 10 features del catalogo', () => {
    const customer = makeCustomer({
      clienteId: 10,
      recenciaDias: 12,
      frecuenciaCompras: 9,
      montoTotal: 540,
      ticketPromedio: 60,
      diasEntreComprasPromedio: 14,
      tendenciaGasto30d: 1.25,
      usoPromocionesPct: 0.3,
      diversidadCategorias: 4,
      antiguedadDias: 210,
      afiliadoLealtad: true,
    });

    expect(extractChurnFeatureValue(customer, 'recencia_dias')).toBe(12);
    expect(extractChurnFeatureValue(customer, 'frecuencia_compras')).toBe(9);
    expect(extractChurnFeatureValue(customer, 'monto_total')).toBe(540);
    expect(extractChurnFeatureValue(customer, 'ticket_promedio')).toBe(60);
    expect(extractChurnFeatureValue(customer, 'dias_entre_compras_promedio')).toBe(14);
    expect(extractChurnFeatureValue(customer, 'tendencia_gasto_30d')).toBe(1.25);
    expect(extractChurnFeatureValue(customer, 'uso_promociones_pct')).toBe(0.3);
    expect(extractChurnFeatureValue(customer, 'diversidad_categorias')).toBe(4);
    expect(extractChurnFeatureValue(customer, 'antiguedad_dias')).toBe(210);
    expect(extractChurnFeatureValue(customer, 'afiliado_lealtad')).toBe(1);
  });

  it('ejecuta inferencia ONNX exacta Sigmoid(w·x + b) y ordena topVariables por impacto real de ablacion', async () => {
    const modelsDir = createTempDir();
    const { churnMetrics } = writeTestPhase2Artifacts(modelsDir);

    const service = await ChurnModelService.loadFromDir(modelsDir);
    expect(service.isLoaded()).toBe(true);
    expect(service.getMetadata().version).toBe(churnMetrics.version);

    const highRiskCustomer = makeCustomer({
      clienteId: 101,
      nombre: 'Ana Perez',
      recenciaDias: 80,
      frecuenciaCompras: 5,
      montoTotal: 380,
      afiliadoLealtad: false,
    });

    const snapshot = makeSnapshot([
      highRiskCustomer,
      makeCustomer({ clienteId: 102, nombre: 'Sin Compras', tieneCompras: false }),
    ]);

    const prediction = await service.predictCustomerChurn(snapshot, 101);
    const [w0, w1, w2, w3] = DEFAULT_TEST_CHURN_WEIGHTS;
    const expectedLogit =
      w0! * 80 + w1! * 5 + w2! * 380 + w3! * 0 + DEFAULT_TEST_CHURN_BIAS;
    const expectedProb = sigmoid(expectedLogit);

    expect(prediction.status).toBe('ok');
    expect(prediction.probabilidad).not.toBeNull();
    expect(prediction.probabilidad!).toBeCloseTo(expectedProb, 5);
    expect(prediction.superaUmbral).toBe(true);
    expect(prediction.modeloVersion).toBe(churnMetrics.version);
    expect(prediction.fechaCorte).toBe(churnMetrics.fecha_corte);
    expect(prediction.topVariables).toHaveLength(4);

    // recencia_dias tiene el mayor desplazamiento w_0 * (80 - 25) = +4.4
    expect(prediction.topVariables[0]?.variable).toBe('recencia_dias');
    expect(prediction.topVariables[0]?.direccion).toBe('aumenta_riesgo');
    expect(prediction.topVariables[0]?.deltaProbabilidad).toBeGreaterThan(0);

    // Verifica estados sin_compras y no_encontrado
    const noPurchases = await service.predictCustomerChurn(snapshot, 102);
    expect(noPurchases.status).toBe('sin_compras');
    expect(noPurchases.probabilidad).toBeNull();
    expect(noPurchases.superaUmbral).toBeNull();
    expect(noPurchases.topVariables).toEqual([]);
    expect(noPurchases.modeloVersion).toBe(churnMetrics.version);
    expect(noPurchases.fechaCorte).toBe(churnMetrics.fecha_corte);

    const notFound = await service.predictCustomerChurn(snapshot, 999);
    expect(notFound.status).toBe('no_encontrado');
    expect(notFound.probabilidad).toBeNull();
    expect(notFound.superaUmbral).toBeNull();
    expect(notFound.topVariables).toEqual([]);
    expect(notFound.modeloVersion).toBe(churnMetrics.version);
  });

  it('evalua getCustomersAtRisk en batch con y sin segmentacion activa', async () => {
    const modelsDir = createTempDir();
    writeTestPhase2Artifacts(modelsDir);
    const service = await ChurnModelService.loadFromDir(modelsDir);

    const snapshot = makeSnapshot([
      makeCustomer({
        clienteId: 1,
        nombre: 'Muy Riesgoso',
        recenciaDias: 95,
        frecuenciaCompras: 1,
        montoTotal: 120,
        afiliadoLealtad: false,
      }),
      makeCustomer({
        clienteId: 2,
        nombre: 'Riesgo Moderado Alto',
        recenciaDias: 70,
        frecuenciaCompras: 2,
        montoTotal: 220,
        afiliadoLealtad: false,
      }),
      makeCustomer({
        clienteId: 3,
        nombre: 'Fiel Bajo Riesgo',
        recenciaDias: 5,
        frecuenciaCompras: 15,
        montoTotal: 1200,
        afiliadoLealtad: true,
      }),
      makeCustomer({
        clienteId: 4,
        nombre: 'Cliente Nuevo Sin Compras',
        tieneCompras: false,
      }),
    ]);

    const withoutSeg = await service.getCustomersAtRisk(snapshot, { n: 10 });
    expect(withoutSeg.totalEvaluados).toBe(3);
    expect(withoutSeg.totalSobreUmbral).toBe(2);
    expect(withoutSeg.segmentacionActiva).toBe(false);
    expect(withoutSeg.clientes.map((c) => c.clienteId)).toEqual([1, 2]);
    expect(withoutSeg.clientes[0]?.segmentoId).toBeNull();
    expect(withoutSeg.clientes[0]?.segmentoNombre).toBe('Sin segmentacion activa');

    await expect(
      service.getCustomersAtRisk(snapshot, { segmentoId: 1, segmentation: null })
    ).rejects.toThrow(ModelValidationError);

    const segmentation = makeSegmentation({ 1: 2, 2: 1, 3: 1 });
    const filteredSeg2 = await service.getCustomersAtRisk(snapshot, {
      n: 10,
      segmentoId: 2,
      segmentation,
    });
    expect(filteredSeg2.totalEvaluados).toBe(1);
    expect(filteredSeg2.totalSobreUmbral).toBe(1);
    expect(filteredSeg2.segmentoFiltrado).toBe(2);
    expect(filteredSeg2.segmentacionActiva).toBe(true);
    expect(filteredSeg2.clientes[0]?.clienteId).toBe(1);
    expect(filteredSeg2.clientes[0]?.segmentoId).toBe(2);
    expect(filteredSeg2.clientes[0]?.segmentoNombre).toBe('En enfriamiento - Analgesicos');

    await expect(
      service.getCustomersAtRisk(snapshot, { segmentoId: 5, segmentation })
    ).rejects.toThrow(ModelValidationError);
  });
});

describe('AssociationRulesService y blindaje fail-closed', () => {
  const liveCatalog: ProductCatalogItem[] = [
    {
      productoId: 1,
      nombre: 'Antigripal',
      presentacion: 'sobres x 10',
      categoria: 'Respiratorio',
      precioVenta: 45,
      costo: 20,
      requiereReceta: false,
      existenciasAbiertas: 50,
      disponible: true,
    },
    {
      productoId: 2,
      nombre: 'Panuelos desechables',
      presentacion: 'caja x 100',
      categoria: 'Higiene',
      precioVenta: 18,
      costo: 8,
      requiereReceta: false,
      existenciasAbiertas: 30,
      disponible: true,
    },
    {
      productoId: 3,
      nombre: 'Antibiotico Amoxicilina',
      presentacion: 'capsulas x 12',
      categoria: 'Antibioticos',
      precioVenta: 95,
      costo: 40,
      requiereReceta: true,
      existenciasAbiertas: 25,
      disponible: true,
    },
    {
      productoId: 4,
      nombre: 'Termometro digital',
      presentacion: 'unidad',
      categoria: 'Equipos',
      precioVenta: 85,
      costo: 45,
      requiereReceta: false,
      existenciasAbiertas: 0,
      disponible: false,
    },
    {
      productoId: 5,
      nombre: 'Vitamina C',
      presentacion: 'tabletas x 30',
      categoria: 'Vitaminas',
      precioVenta: 60,
      costo: 25,
      requiereReceta: false,
      existenciasAbiertas: 40,
      disponible: true,
    },
  ];

  it('normaliza texto eliminando tildes, mayusculas y espacios redundantes', () => {
    expect(normalizeSearchText('  Pañuelos   Desechables  ')).toBe('panuelos desechables');
    expect(normalizeSearchText('ANTIGRÍPAL')).toBe('antigripal');
  });

  it('prioriza nivel 1 sobre nivel 2, deduplica por lift y aplica fail-closed estricto a cliente', () => {
    const modelsDir = createTempDir();
    writeTestPhase2Artifacts(modelsDir);
    const service = AssociationRulesService.loadFromDir(modelsDir);

    // Fail-closed: si catalog es null para cliente, debe lanzar error
    expect(() =>
      service.getRelatedProducts({
        producto: 'Antigripal',
        role: 'cliente',
        catalog: null,
      })
    ).toThrow();

    // Consulta con tildes/mayusculas como cliente
    const clientRes = service.getRelatedProducts({
      producto: '  ANTIGRÍPAL  ',
      n: 5,
      role: 'cliente',
      catalog: liveCatalog,
    });

    expect(clientRes.productoResuelto?.producto_id).toBe(1);
    expect(clientRes.advertencia).toContain('no sustituye la evaluacion clinica');
    expect(clientRes.modeloVersion).toBe('1.0.0-test');
    expect(clientRes.fechaCorte).toBe('2026-11-30');

    // Excluye: producto 3 (requiereReceta=true), producto 4 (existenciasAbiertas=0), producto 99 (ausente en catalogo)
    expect(clientRes.excluidosPorPoliticaCliente).toBe(3);
    const clientIds = clientRes.recomendaciones.map((r) => r.productoId);
    expect(clientIds).toEqual([2, 5]);
    expect(clientIds).not.toContain(3);
    expect(clientIds).not.toContain(4);
    expect(clientIds).not.toContain(99);

    // Producto 2 aparece en nivel 1 (lift 3.2) y nivel 2 (lift 6.0): debe conservar nivel 1 primero
    expect(clientRes.recomendaciones[0]?.productoId).toBe(2);
    expect(clientRes.recomendaciones[0]?.nivelRegla).toBe(1);
    expect(clientRes.recomendaciones[0]?.lift).toBe(3.2);
    // Producto 5 viene de nivel 2
    expect(clientRes.recomendaciones[1]?.productoId).toBe(5);
    expect(clientRes.recomendaciones[1]?.nivelRegla).toBe(2);

    // Para farmaceutico y gerente si aparecen receta, sin stock y ausentes con sus flags
    for (const role of ['farmaceutico', 'gerente'] as const) {
      const staffRes = service.getRelatedProducts({
        producto: 'antigripal',
        n: 10,
        role,
        catalog: liveCatalog,
      });

      expect(staffRes.advertencia).toBeNull();
      expect(staffRes.excluidosPorPoliticaCliente).toBe(0);
      expect(staffRes.recomendaciones.map((r) => r.productoId)).toEqual([3, 99, 2, 4, 5]);

      const rxItem = staffRes.recomendaciones.find((r) => r.productoId === 3);
      expect(rxItem?.requiereReceta).toBe(true);
      expect(rxItem?.disponible).toBe(true);

      const outOfStockItem = staffRes.recomendaciones.find((r) => r.productoId === 4);
      expect(outOfStockItem?.existenciasAbiertas).toBe(0);
      expect(outOfStockItem?.disponible).toBe(false);

      const missingItem = staffRes.recomendaciones.find((r) => r.productoId === 99);
      expect(missingItem?.requiereReceta).toBeNull();
      expect(missingItem?.existenciasAbiertas).toBeNull();
    }
  });

  it('valida reglas invalidas con interseccion entre antecedents y consequents', () => {
    const modelsDir = createTempDir();
    writeTestPhase2Artifacts(modelsDir, {
      rulesFile: {
        version: '1.0.0',
        fecha_corte: '2026-11-30',
        reglas: [
          {
            antecedents: [{ producto_id: 1, nombre: 'A', presentacion: 'x' }],
            consequents: [{ producto_id: 1, nombre: 'A', presentacion: 'x' }],
            support: 0.1,
            confidence: 0.5,
            lift: 2.0,
          },
        ],
      },
    });

    expect(() => AssociationRulesService.loadFromDir(modelsDir)).toThrow(ModelValidationError);
  });
});
