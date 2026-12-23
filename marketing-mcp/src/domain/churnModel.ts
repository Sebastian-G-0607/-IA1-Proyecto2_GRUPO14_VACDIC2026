import { existsSync } from 'node:fs';
import path from 'node:path';
import * as ort from 'onnxruntime-node';
import { z } from 'zod';
import {
  CHURN_FEATURE_CATALOG,
  type AtRiskCustomerEntry,
  type AtRiskCustomersOutput,
  type ChurnFeatureContribution,
  type ChurnFeatureName,
  type ChurnMetricsMetadata,
  type ChurnPredictionOutput,
  type CustomerDatasetSnapshot,
  type CustomerProfile,
  type SegmentationState,
} from './types.js';
import { ISO_DATE_REGEX, readValidatedJsonFile } from './utils.js';

export type ModelName = 'abandono' | 'reglas';

export class ModelNotLoadedError extends Error {
  readonly modelName: ModelName;

  constructor(modelName: ModelName, message?: string) {
    super(
      message ??
        `El modelo de '${modelName}' no esta cargado. Coloque los artefactos de Fase 2 en MODELS_DIR y reinicie el servidor.`
    );
    this.name = 'ModelNotLoadedError';
    this.modelName = modelName;
  }
}

export class ModelValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ModelValidationError';
  }
}

const churnFeatureNameSchema = z.enum(CHURN_FEATURE_CATALOG);

const churnMetricsSchema = z
  .object({
    version: z.string().trim().min(1),
    fecha_corte: z.string().regex(ISO_DATE_REGEX, 'fecha_corte debe tener formato YYYY-MM-DD'),
    horizonte_dias: z.number().int().positive(),
    umbral: z
      .number()
      .finite()
      .refine((v) => v > 0 && v < 1, { message: 'umbral debe estar estrictamente entre 0 y 1' }),
    clasificador: z.string().trim().min(1),
    feature_names: z.array(churnFeatureNameSchema).min(1),
    feature_means: z.record(z.string(), z.number().finite()),
    metricas: z.object({
      roc_auc: z.number().finite(),
      pr_auc: z.number().finite(),
      f1: z.number().finite(),
      precision: z.number().finite(),
      recall: z.number().finite(),
    }),
    matriz_confusion: z.object({
      tn: z.number().int().nonnegative(),
      fp: z.number().int().nonnegative(),
      fn: z.number().int().nonnegative(),
      tp: z.number().int().nonnegative(),
    }),
  })
  .superRefine((data, ctx) => {
    const seen = new Set<string>();
    for (const feature of data.feature_names) {
      if (seen.has(feature)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `feature_names contiene variable duplicada: ${feature}`,
          path: ['feature_names'],
        });
      }
      seen.add(feature);

      const meanVal = data.feature_means[feature];
      if (meanVal === undefined || !Number.isFinite(meanVal)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `Falta media numerica finita en feature_means para: ${feature}`,
          path: ['feature_means', feature],
        });
      }
    }
  });

export function extractChurnFeatureValue(
  customer: CustomerProfile,
  feature: ChurnFeatureName
): number {
  switch (feature) {
    case 'recencia_dias':
      return customer.recenciaDias;
    case 'frecuencia_compras':
      return customer.frecuenciaCompras;
    case 'monto_total':
      return customer.montoTotal;
    case 'ticket_promedio':
      return customer.ticketPromedio;
    case 'dias_entre_compras_promedio':
      return customer.diasEntreComprasPromedio;
    case 'tendencia_gasto_30d':
      return customer.tendenciaGasto30d;
    case 'uso_promociones_pct':
      return customer.usoPromocionesPct;
    case 'diversidad_categorias':
      return customer.diversidadCategorias;
    case 'antiguedad_dias':
      return customer.antiguedadDias;
    case 'afiliado_lealtad':
      return customer.afiliadoLealtad ? 1 : 0;
    default: {
      const exhaustive: never = feature;
      throw new ModelValidationError(`Variable de abandono no soportada: ${String(exhaustive)}`);
    }
  }
}

export interface AtRiskQueryOptions {
  n?: number;
  segmentoId?: number;
  segmentation?: SegmentationState | null;
}

const NEUTRAL_DELTA_EPSILON = 1e-9;

function extractProbabilityMatrix(
  outputs: ort.InferenceSession.OnnxValueMapType,
  expectedRows: number
): Float32Array {
  const byName = outputs['probabilities'];
  let candidate: ort.Tensor | undefined = byName;

  if (!candidate) {
    for (const tensor of Object.values(outputs)) {
      if (
        tensor.type === 'float32' &&
        tensor.dims.length === 2 &&
        tensor.dims[0] === expectedRows &&
        tensor.dims[1] === 2
      ) {
        candidate = tensor;
        break;
      }
    }
  }

  if (!candidate) {
    throw new ModelValidationError(
      'El modelo ONNX de abandono no devolvio un tensor de probabilidades float32 de dimension [N, 2].'
    );
  }

  if (
    candidate.type !== 'float32' ||
    candidate.dims.length !== 2 ||
    candidate.dims[0] !== expectedRows ||
    candidate.dims[1] !== 2 ||
    !(candidate.data instanceof Float32Array)
  ) {
    throw new ModelValidationError(
      `Dimension o tipo inesperado en tensor de probabilidades ONNX: tipo=${candidate.type}, dims=[${candidate.dims.join(',')}].`
    );
  }

  return candidate.data;
}

export class ChurnModelService {
  private readonly session: ort.InferenceSession | null;
  private readonly metadata: ChurnMetricsMetadata | null;
  private readonly inputName: string | null;

  private constructor(
    session: ort.InferenceSession | null,
    metadata: ChurnMetricsMetadata | null,
    inputName: string | null
  ) {
    this.session = session;
    this.metadata = metadata;
    this.inputName = inputName;
  }

  static async loadFromDir(modelsDir: string): Promise<ChurnModelService> {
    const abandonmentDir = path.join(modelsDir, 'abandono');
    const onnxPath = path.join(abandonmentDir, 'model.onnx');
    const metricsPath = path.join(abandonmentDir, 'metrics.json');

    const hasOnnx = existsSync(onnxPath);
    const hasMetrics = existsSync(metricsPath);

    if (!hasOnnx && !hasMetrics) {
      return new ChurnModelService(null, null, null);
    }

    if (!hasOnnx || !hasMetrics) {
      throw new ModelValidationError(
        `Artefactos incompletos en ${abandonmentDir}: se requieren ambos archivos model.onnx y metrics.json.`
      );
    }

    const metadata = readValidatedJsonFile(
      metricsPath,
      churnMetricsSchema,
      'metrics.json de abandono',
      (message) => new ModelValidationError(message),
    );

    let session: ort.InferenceSession;
    try {
      session = await ort.InferenceSession.create(onnxPath);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      throw new ModelValidationError(`No se pudo cargar el modelo ONNX ${onnxPath}: ${detail}`);
    }

    const inputName = session.inputNames[0];
    if (!inputName) {
      throw new ModelValidationError(
        `El modelo ONNX ${onnxPath} no declara ningun tensor de entrada.`
      );
    }

    return new ChurnModelService(session, metadata, inputName);
  }

  isLoaded(): boolean {
    return this.session !== null && this.metadata !== null && this.inputName !== null;
  }

  getMetadata(): ChurnMetricsMetadata {
    if (!this.metadata || !this.isLoaded()) {
      throw new ModelNotLoadedError('abandono');
    }
    return this.metadata;
  }

  getMetadataOrNull(): ChurnMetricsMetadata | null {
    return this.isLoaded() ? this.metadata : null;
  }

  async predictCustomerChurn(
    snapshot: CustomerDatasetSnapshot,
    clienteId: number
  ): Promise<ChurnPredictionOutput> {
    if (!this.session || !this.metadata || !this.inputName) {
      throw new ModelNotLoadedError('abandono');
    }

    const metadata = this.metadata;
    const customer = snapshot.clientes.find((c) => c.clienteId === clienteId);

    if (!customer) {
      return {
        status: 'no_encontrado',
        clienteId,
        nombre: null,
        probabilidad: null,
        superaUmbral: null,
        umbral: metadata.umbral,
        horizonteDias: metadata.horizonte_dias,
        topVariables: [],
        modeloVersion: metadata.version,
        fechaCorte: metadata.fecha_corte,
        mensaje: `No se encontro el cliente con id ${clienteId}.`,
      };
    }

    if (!customer.tieneCompras) {
      return {
        status: 'sin_compras',
        clienteId: customer.clienteId,
        nombre: customer.nombre,
        probabilidad: null,
        superaUmbral: null,
        umbral: metadata.umbral,
        horizonteDias: metadata.horizonte_dias,
        topVariables: [],
        modeloVersion: metadata.version,
        fechaCorte: metadata.fecha_corte,
        mensaje: `El cliente ${customer.nombre} (id ${customer.clienteId}) no registra compras; no es elegible para prediccion de abandono.`,
      };
    }

    const features = metadata.feature_names;
    const featureCount = features.length;
    const rowCount = featureCount + 1;
    const batchData = new Float32Array(rowCount * featureCount);

    const baseValues: number[] = [];
    for (let j = 0; j < featureCount; j += 1) {
      const featureName = features[j];
      if (!featureName) {
        continue;
      }
      const value = extractChurnFeatureValue(customer, featureName);
      baseValues.push(value);
      batchData[j] = value;
    }

    for (let j = 0; j < featureCount; j += 1) {
      const rowOffset = (j + 1) * featureCount;
      for (let col = 0; col < featureCount; col += 1) {
        batchData[rowOffset + col] = baseValues[col] ?? 0;
      }
      const featureName = features[j];
      if (!featureName) {
        continue;
      }
      batchData[rowOffset + j] = metadata.feature_means[featureName] ?? 0;
    }

    const inputTensor = new ort.Tensor('float32', batchData, [rowCount, featureCount]);
    const outputs = await this.session.run({ [this.inputName]: inputTensor });
    const probs = extractProbabilityMatrix(outputs, rowCount);

    const pBase = probs[1] ?? 0;
    const contributions: ChurnFeatureContribution[] = [];

    for (let j = 0; j < featureCount; j += 1) {
      const featureName = features[j];
      if (!featureName) {
        continue;
      }
      const pAblated = probs[(j + 1) * 2 + 1] ?? 0;
      const deltaProbabilidad = pBase - pAblated;
      const impactoAbsoluto = Math.abs(deltaProbabilidad);

      let direccion: ChurnFeatureContribution['direccion'] = 'neutro';
      if (impactoAbsoluto >= NEUTRAL_DELTA_EPSILON) {
        direccion = deltaProbabilidad > 0 ? 'aumenta_riesgo' : 'reduce_riesgo';
      }

      contributions.push({
        variable: featureName,
        valorCliente: baseValues[j] ?? 0,
        mediaEntrenamiento: metadata.feature_means[featureName] ?? 0,
        deltaProbabilidad,
        impactoAbsoluto,
        direccion,
      });
    }

    contributions.sort((a, b) => {
      if (b.impactoAbsoluto !== a.impactoAbsoluto) {
        return b.impactoAbsoluto - a.impactoAbsoluto;
      }
      return a.variable.localeCompare(b.variable);
    });

    const superaUmbral = pBase >= metadata.umbral;

    return {
      status: 'ok',
      clienteId: customer.clienteId,
      nombre: customer.nombre,
      probabilidad: pBase,
      superaUmbral,
      umbral: metadata.umbral,
      horizonteDias: metadata.horizonte_dias,
      topVariables: contributions,
      modeloVersion: metadata.version,
      fechaCorte: metadata.fecha_corte,
      mensaje: superaUmbral
        ? `Riesgo alto de abandono (${(pBase * 100).toFixed(1)}% >= umbral ${(metadata.umbral * 100).toFixed(1)}%).`
        : `Riesgo bajo de abandono (${(pBase * 100).toFixed(1)}% < umbral ${(metadata.umbral * 100).toFixed(1)}%).`,
    };
  }

  async getCustomersAtRisk(
    snapshot: CustomerDatasetSnapshot,
    options?: AtRiskQueryOptions
  ): Promise<AtRiskCustomersOutput> {
    if (!this.session || !this.metadata || !this.inputName) {
      throw new ModelNotLoadedError('abandono');
    }

    const metadata = this.metadata;
    const limit = options?.n ?? 20;
    if (!Number.isInteger(limit) || limit < 1) {
      throw new ModelValidationError('El parametro n debe ser un entero mayor o igual a 1.');
    }

    const segmentation = options?.segmentation ?? null;
    const segmentoId = options?.segmentoId;

    if (segmentoId !== undefined) {
      if (segmentation === null) {
        throw new ModelValidationError(
          'No existe una segmentacion activa; ejecute segmentar_clientes antes de filtrar por segmento_id.'
        );
      }
      if (!Number.isInteger(segmentoId) || segmentoId < 1 || segmentoId > segmentation.k) {
        throw new ModelValidationError(
          `segmento_id=${segmentoId} fuera de rango; debe estar entre 1 y ${segmentation.k}.`
        );
      }
    }

    const candidates = snapshot.clientes.filter((customer) => {
      if (!customer.tieneCompras) {
        return false;
      }
      if (segmentoId !== undefined && segmentation !== null) {
        return segmentation.asignacionesPorCliente[customer.clienteId] === segmentoId;
      }
      return true;
    });

    if (candidates.length === 0) {
      return {
        totalEvaluados: 0,
        totalSobreUmbral: 0,
        umbral: metadata.umbral,
        horizonteDias: metadata.horizonte_dias,
        segmentoFiltrado: segmentoId ?? null,
        segmentacionActiva: segmentation !== null,
        clientes: [],
        modeloVersion: metadata.version,
        fechaCorte: metadata.fecha_corte,
      };
    }

    const features = metadata.feature_names;
    const featureCount = features.length;
    const batchData = new Float32Array(candidates.length * featureCount);

    for (let i = 0; i < candidates.length; i += 1) {
      const customer = candidates[i];
      if (!customer) {
        continue;
      }
      const rowOffset = i * featureCount;
      for (let j = 0; j < featureCount; j += 1) {
        const featureName = features[j];
        if (!featureName) {
          continue;
        }
        batchData[rowOffset + j] = extractChurnFeatureValue(customer, featureName);
      }
    }

    const inputTensor = new ort.Tensor('float32', batchData, [candidates.length, featureCount]);
    const outputs = await this.session.run({ [this.inputName]: inputTensor });
    const probs = extractProbabilityMatrix(outputs, candidates.length);

    const segmentNames = new Map<number, string>();
    if (segmentation !== null) {
      for (const seg of segmentation.segmentos) {
        segmentNames.set(seg.segmentoId, seg.nombre);
      }
    }

    const atRisk: AtRiskCustomerEntry[] = [];
    for (let i = 0; i < candidates.length; i += 1) {
      const prob = probs[i * 2 + 1] ?? 0;
      if (prob < metadata.umbral) {
        continue;
      }

      const customer = candidates[i];
      if (!customer) {
        continue;
      }
      let assignedSegId: number | null = null;
      let assignedSegName = 'Sin segmentacion activa';

      if (segmentation !== null) {
        const segId = segmentation.asignacionesPorCliente[customer.clienteId];
        if (segId !== undefined) {
          assignedSegId = segId;
          assignedSegName = segmentNames.get(segId) ?? `Segmento ${segId}`;
        } else {
          assignedSegName = 'Sin segmento asignado';
        }
      }

      atRisk.push({
        clienteId: customer.clienteId,
        nombre: customer.nombre,
        probabilidad: prob,
        superaUmbral: true,
        segmentoId: assignedSegId,
        segmentoNombre: assignedSegName,
        recenciaDias: customer.recenciaDias,
        frecuenciaCompras: customer.frecuenciaCompras,
        montoTotal: customer.montoTotal,
      });
    }

    atRisk.sort((a, b) => {
      if (b.probabilidad !== a.probabilidad) {
        return b.probabilidad - a.probabilidad;
      }
      if (b.montoTotal !== a.montoTotal) {
        return b.montoTotal - a.montoTotal;
      }
      return a.clienteId - b.clienteId;
    });

    return {
      totalEvaluados: candidates.length,
      totalSobreUmbral: atRisk.length,
      umbral: metadata.umbral,
      horizonteDias: metadata.horizonte_dias,
      segmentoFiltrado: segmentoId ?? null,
      segmentacionActiva: segmentation !== null,
      clientes: atRisk.slice(0, limit),
      modeloVersion: metadata.version,
      fechaCorte: metadata.fecha_corte,
    };
  }
}
