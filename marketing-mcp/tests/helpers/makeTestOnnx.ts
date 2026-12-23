import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import type {
  AssociationRulesFile,
  AssociationRulesMetadata,
  ChurnFeatureName,
  ChurnMetricsMetadata,
} from '../../src/domain/types.js';

const WIRE_VARINT = 0;
const WIRE_LENGTH_DELIMITED = 2;

const ONNX_DATA_TYPE_FLOAT = 1;
const ONNX_DATA_TYPE_INT64 = 7;
const ONNX_ATTR_TYPE_INT = 2;

function concatBytes(parts: readonly Uint8Array[]): Uint8Array {
  let total = 0;
  for (const part of parts) {
    total += part.length;
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

function encodeVarint(value: number): Uint8Array {
  if (!Number.isInteger(value) || value < 0) {
    throw new Error(`encodeVarint solo soporta enteros no negativos; recibido: ${value}`);
  }
  const bytes: number[] = [];
  let v = BigInt(value);
  while (v >= 0x80n) {
    bytes.push(Number((v & 0x7fn) | 0x80n));
    v >>= 7n;
  }
  bytes.push(Number(v));
  return Uint8Array.from(bytes);
}

function encodeTag(fieldNumber: number, wireType: number): Uint8Array {
  return encodeVarint((fieldNumber << 3) | wireType);
}

function encodeInt64Field(fieldNumber: number, value: number): Uint8Array {
  return concatBytes([encodeTag(fieldNumber, WIRE_VARINT), encodeVarint(value)]);
}

function encodeBytesField(fieldNumber: number, payload: Uint8Array): Uint8Array {
  return concatBytes([
    encodeTag(fieldNumber, WIRE_LENGTH_DELIMITED),
    encodeVarint(payload.length),
    payload,
  ]);
}

function encodeStringField(fieldNumber: number, value: string): Uint8Array {
  return encodeBytesField(fieldNumber, Buffer.from(value, 'utf-8'));
}

function encodeFloat32Bytes(values: readonly number[]): Uint8Array {
  const arr = Float32Array.from(values);
  return new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength);
}

function encodeDimension(dim: number | string): Uint8Array {
  if (typeof dim === 'number') {
    return encodeInt64Field(1, dim);
  }
  return encodeStringField(2, dim);
}

function encodeValueInfo(
  name: string,
  elemType: number,
  dims: readonly (number | string)[]
): Uint8Array {
  const shapeParts = dims.map((dim) => encodeBytesField(1, encodeDimension(dim)));
  const shapeProto = concatBytes(shapeParts);
  const tensorTypeProto = concatBytes([
    encodeInt64Field(1, elemType),
    encodeBytesField(2, shapeProto),
  ]);
  const typeProto = encodeBytesField(1, tensorTypeProto);
  return concatBytes([encodeStringField(1, name), encodeBytesField(2, typeProto)]);
}

function encodeFloatTensorInitializer(
  name: string,
  dims: readonly number[],
  values: readonly number[]
): Uint8Array {
  const parts: Uint8Array[] = [];
  for (const dim of dims) {
    parts.push(encodeInt64Field(1, dim));
  }
  parts.push(encodeInt64Field(2, ONNX_DATA_TYPE_FLOAT));
  parts.push(encodeStringField(8, name));
  parts.push(encodeBytesField(9, encodeFloat32Bytes(values)));
  return concatBytes(parts);
}

function encodeIntAttribute(name: string, value: number): Uint8Array {
  return concatBytes([
    encodeStringField(1, name),
    encodeInt64Field(3, value),
    encodeInt64Field(20, ONNX_ATTR_TYPE_INT),
  ]);
}

function encodeNode(params: {
  name: string;
  opType: string;
  inputs: readonly string[];
  outputs: readonly string[];
  attributes?: readonly Uint8Array[];
}): Uint8Array {
  const parts: Uint8Array[] = [];
  for (const input of params.inputs) {
    parts.push(encodeStringField(1, input));
  }
  for (const output of params.outputs) {
    parts.push(encodeStringField(2, output));
  }
  parts.push(encodeStringField(3, params.name));
  parts.push(encodeStringField(4, params.opType));
  if (params.attributes) {
    for (const attr of params.attributes) {
      parts.push(encodeBytesField(5, attr));
    }
  }
  return concatBytes(parts);
}

export function buildLinearChurnOnnxBuffer(
  weights: readonly number[],
  bias: number
): Uint8Array {
  if (weights.length === 0) {
    throw new Error('weights debe contener al menos un coeficiente.');
  }

  const featureCount = weights.length;

  const nodes: Uint8Array[] = [
    encodeNode({
      name: 'matmul_node',
      opType: 'MatMul',
      inputs: ['float_input', 'W'],
      outputs: ['matmul_out'],
    }),
    encodeNode({
      name: 'add_bias_node',
      opType: 'Add',
      inputs: ['matmul_out', 'B'],
      outputs: ['logit'],
    }),
    encodeNode({
      name: 'sigmoid_node',
      opType: 'Sigmoid',
      inputs: ['logit'],
      outputs: ['p1'],
    }),
    encodeNode({
      name: 'sub_complement_node',
      opType: 'Sub',
      inputs: ['ONE', 'p1'],
      outputs: ['p0'],
    }),
    encodeNode({
      name: 'concat_probs_node',
      opType: 'Concat',
      inputs: ['p0', 'p1'],
      outputs: ['probabilities'],
      attributes: [encodeIntAttribute('axis', 1)],
    }),
    encodeNode({
      name: 'argmax_label_node',
      opType: 'ArgMax',
      inputs: ['probabilities'],
      outputs: ['label'],
      attributes: [encodeIntAttribute('axis', 1), encodeIntAttribute('keepdims', 0)],
    }),
  ];

  const initializers: Uint8Array[] = [
    encodeFloatTensorInitializer('W', [featureCount, 1], weights),
    encodeFloatTensorInitializer('B', [1], [bias]),
    encodeFloatTensorInitializer('ONE', [1], [1.0]),
  ];

  const graphParts: Uint8Array[] = [];
  for (const node of nodes) {
    graphParts.push(encodeBytesField(1, node));
  }
  graphParts.push(encodeStringField(2, 'test_churn_logistic_regression'));
  for (const init of initializers) {
    graphParts.push(encodeBytesField(5, init));
  }
  graphParts.push(
    encodeBytesField(11, encodeValueInfo('float_input', ONNX_DATA_TYPE_FLOAT, ['batch', featureCount]))
  );
  graphParts.push(
    encodeBytesField(12, encodeValueInfo('label', ONNX_DATA_TYPE_INT64, ['batch']))
  );
  graphParts.push(
    encodeBytesField(12, encodeValueInfo('probabilities', ONNX_DATA_TYPE_FLOAT, ['batch', 2]))
  );

  const graphProto = concatBytes(graphParts);
  const opsetImportProto = concatBytes([encodeStringField(1, ''), encodeInt64Field(2, 15)]);

  return concatBytes([
    encodeInt64Field(1, 8),
    encodeStringField(2, 'marketing-mcp-test-fixture'),
    encodeBytesField(7, graphProto),
    encodeBytesField(8, opsetImportProto),
  ]);
}

export interface TestPhase2ArtifactsOptions {
  featureNames?: ChurnFeatureName[];
  weights?: number[];
  bias?: number;
  umbral?: number;
  featureMeans?: Record<string, number>;
  churnVersion?: string;
  rulesVersion?: string;
  fechaCorte?: string;
  rulesFile?: AssociationRulesFile;
  rulesMetrics?: AssociationRulesMetadata;
}

export interface WrittenPhase2Artifacts {
  churnMetrics: ChurnMetricsMetadata;
  rulesFile: AssociationRulesFile;
  rulesMetrics: AssociationRulesMetadata;
  weights: number[];
  bias: number;
}

export const DEFAULT_TEST_CHURN_FEATURES: ChurnFeatureName[] = [
  'recencia_dias',
  'frecuencia_compras',
  'monto_total',
  'afiliado_lealtad',
];

export const DEFAULT_TEST_CHURN_WEIGHTS = [0.08, -0.35, -0.002, -0.6];
export const DEFAULT_TEST_CHURN_BIAS = -1.2;

export const DEFAULT_TEST_CHURN_MEANS: Record<string, number> = {
  recencia_dias: 25,
  frecuencia_compras: 6,
  monto_total: 400,
  afiliado_lealtad: 0.5,
};

export function createDefaultTestRulesFile(
  version = '1.0.0-test',
  fechaCorte = '2026-11-30'
): AssociationRulesFile {
  return {
    version,
    fecha_corte: fechaCorte,
    reglas: [
      {
        antecedents: [{ producto_id: 1, nombre: 'Antigripal', presentacion: 'sobres x 10' }],
        consequents: [
          { producto_id: 2, nombre: 'Panuelos desechables', presentacion: 'caja x 100' },
        ],
        support: 0.12,
        confidence: 0.65,
        lift: 3.2,
      },
      {
        antecedents: [{ producto_id: 1, nombre: 'Antigripal', presentacion: 'sobres x 10' }],
        consequents: [
          { producto_id: 3, nombre: 'Antibiotico Amoxicilina', presentacion: 'capsulas x 12' },
        ],
        support: 0.09,
        confidence: 0.55,
        lift: 4.5,
      },
      {
        antecedents: [{ producto_id: 1, nombre: 'Antigripal', presentacion: 'sobres x 10' }],
        consequents: [{ producto_id: 4, nombre: 'Termometro digital', presentacion: 'unidad' }],
        support: 0.07,
        confidence: 0.45,
        lift: 2.8,
      },
      {
        antecedents: [{ producto_id: 1, nombre: 'Antigripal', presentacion: 'sobres x 10' }],
        consequents: [{ producto_id: 99, nombre: 'Producto descatalogado', presentacion: 'caja' }],
        support: 0.05,
        confidence: 0.4,
        lift: 3.9,
      },
      {
        antecedents: [
          { producto_id: 1, nombre: 'Antigripal', presentacion: 'sobres x 10' },
          { producto_id: 2, nombre: 'Panuelos desechables', presentacion: 'caja x 100' },
        ],
        consequents: [{ producto_id: 5, nombre: 'Vitamina C', presentacion: 'tabletas x 30' }],
        support: 0.06,
        confidence: 0.7,
        lift: 5.1,
      },
      {
        antecedents: [
          { producto_id: 1, nombre: 'Antigripal', presentacion: 'sobres x 10' },
          { producto_id: 5, nombre: 'Vitamina C', presentacion: 'tabletas x 30' },
        ],
        consequents: [
          { producto_id: 2, nombre: 'Panuelos desechables', presentacion: 'caja x 100' },
        ],
        support: 0.08,
        confidence: 0.85,
        lift: 6.0,
      },
    ],
  };
}

export function writeTestPhase2Artifacts(
  modelsDir: string,
  options: TestPhase2ArtifactsOptions = {}
): WrittenPhase2Artifacts {
  const featureNames = options.featureNames ?? [...DEFAULT_TEST_CHURN_FEATURES];
  const weights = options.weights ?? [...DEFAULT_TEST_CHURN_WEIGHTS];
  const bias = options.bias ?? DEFAULT_TEST_CHURN_BIAS;
  const umbral = options.umbral ?? 0.5;
  const featureMeans = options.featureMeans ?? { ...DEFAULT_TEST_CHURN_MEANS };
  const churnVersion = options.churnVersion ?? '1.0.0-test';
  const rulesVersion = options.rulesVersion ?? '1.0.0-test';
  const fechaCorte = options.fechaCorte ?? '2026-11-30';

  const abandonoDir = path.join(modelsDir, 'abandono');
  const reglasDir = path.join(modelsDir, 'reglas');
  mkdirSync(abandonoDir, { recursive: true });
  mkdirSync(reglasDir, { recursive: true });

  const onnxBytes = buildLinearChurnOnnxBuffer(weights, bias);
  writeFileSync(path.join(abandonoDir, 'model.onnx'), onnxBytes);

  const churnMetrics: ChurnMetricsMetadata = {
    version: churnVersion,
    fecha_corte: fechaCorte,
    horizonte_dias: 60,
    umbral,
    clasificador: 'LogisticRegression',
    feature_names: featureNames,
    feature_means: featureMeans,
    metricas: {
      roc_auc: 0.88,
      pr_auc: 0.81,
      f1: 0.77,
      precision: 0.75,
      recall: 0.79,
    },
    matriz_confusion: {
      tn: 20,
      fp: 4,
      fn: 3,
      tp: 13,
    },
  };
  writeFileSync(path.join(abandonoDir, 'metrics.json'), JSON.stringify(churnMetrics, null, 2));

  const rulesFile = options.rulesFile ?? createDefaultTestRulesFile(rulesVersion, fechaCorte);
  const rulesMetrics: AssociationRulesMetadata = options.rulesMetrics ?? {
    version: rulesVersion,
    fecha_corte: fechaCorte,
    algoritmo: 'FP-Growth',
    total_transacciones: 1200,
    total_reglas: rulesFile.reglas.length,
    parametros: {
      min_support: 0.02,
      min_confidence: 0.25,
      min_lift: 1.2,
    },
  };

  writeFileSync(path.join(reglasDir, 'rules.json'), JSON.stringify(rulesFile, null, 2));
  writeFileSync(path.join(reglasDir, 'metrics.json'), JSON.stringify(rulesMetrics, null, 2));

  return {
    churnMetrics,
    rulesFile,
    rulesMetrics,
    weights,
    bias,
  };
}
