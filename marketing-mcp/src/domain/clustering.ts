import { randomUUID } from 'node:crypto';
import { kmeans } from 'ml-kmeans';
import { inferSegmentNameAndArchetype } from './namingAndCampaigns.js';
import type {
  CustomerDatasetSnapshot,
  CustomerProfile,
  CustomerSegmentResult,
  CustomerTopProduct,
  DbFingerprint,
  EvaluateKResult,
  EvaluateKRow,
  SegmentationState,
  SegmentProfile,
} from './types.js';
import { fingerprintsEqual, roundTo } from './utils.js';
import {
  ClusteringValidationError,
  extractCustomerVector,
  fitStandardScaler,
  inverseTransformCentroid,
  resolveClusteringVariables,
  transformVector,
} from './variables.js';

export { ClusteringValidationError };

export class SegmentationNotActiveError extends Error {
  constructor(
    message = 'No hay una segmentacion activa en memoria. Ejecute primero segmentar_clientes.',
  ) {
    super(message);
    this.name = 'SegmentationNotActiveError';
  }
}

export const SEEDS = [42, 101, 202, 303, 404] as const;

const MAX_ITERATIONS = 300;
const BAR_WIDTH = 24;

function squaredEuclideanDistance(a: readonly number[], b: readonly number[]): number {
  let sum = 0;
  const len = Math.min(a.length, b.length);
  for (let i = 0; i < len; i++) {
    const diff = (a[i] ?? 0) - (b[i] ?? 0);
    sum += diff * diff;
  }
  return sum;
}

export function euclideanDistance(a: readonly number[], b: readonly number[]): number {
  return Math.sqrt(squaredEuclideanDistance(a, b));
}

export function computeSilhouetteScore(
  matrix: readonly (readonly number[])[],
  assignments: readonly number[],
): number {
  const n = matrix.length;
  if (n < 2 || assignments.length !== n) {
    return 0;
  }

  const clusterMembers = new Map<number, number[]>();
  for (let i = 0; i < n; i++) {
    const clusterId = assignments[i];
    if (clusterId === undefined) {
      continue;
    }
    const members = clusterMembers.get(clusterId);
    if (members) {
      members.push(i);
    } else {
      clusterMembers.set(clusterId, [i]);
    }
  }

  if (clusterMembers.size < 2 || clusterMembers.size >= n) {
    return 0;
  }

  const distMatrix = new Float64Array(n * n);
  for (let i = 0; i < n; i++) {
    const rowI = matrix[i];
    if (!rowI) {
      continue;
    }
    for (let j = i + 1; j < n; j++) {
      const rowJ = matrix[j];
      if (!rowJ) {
        continue;
      }
      const d = euclideanDistance(rowI, rowJ);
      distMatrix[i * n + j] = d;
      distMatrix[j * n + i] = d;
    }
  }

  let totalSilhouette = 0;
  for (let i = 0; i < n; i++) {
    const ownCluster = assignments[i];
    if (ownCluster === undefined) {
      continue;
    }
    const ownMembers = clusterMembers.get(ownCluster);
    if (!ownMembers || ownMembers.length <= 1) {
      continue;
    }

    let intraSum = 0;
    for (const j of ownMembers) {
      if (j !== i) {
        intraSum += distMatrix[i * n + j] ?? 0;
      }
    }
    const a = intraSum / (ownMembers.length - 1);

    let b = Number.POSITIVE_INFINITY;
    for (const [otherCluster, otherMembers] of clusterMembers.entries()) {
      if (otherCluster === ownCluster || otherMembers.length === 0) {
        continue;
      }
      let interSum = 0;
      for (const j of otherMembers) {
        interSum += distMatrix[i * n + j] ?? 0;
      }
      const avgInter = interSum / otherMembers.length;
      if (avgInter < b) {
        b = avgInter;
      }
    }

    const denom = Math.max(a, b);
    if (denom > 0 && Number.isFinite(b)) {
      totalSilhouette += (b - a) / denom;
    }
  }

  return totalSilhouette / n;
}

export function computeKneedleScores(
  points: ReadonlyArray<{ k: number; inercia: number }>,
): number[] {
  const m = points.length;
  if (m === 0) {
    return [];
  }
  if (m === 1) {
    return [1];
  }
  if (m === 2) {
    return [0, 0];
  }

  const first = points[0];
  const last = points[m - 1];
  if (!first || !last) {
    return points.map(() => 0);
  }

  const kMin = first.k;
  const kMax = last.k;
  const kSpan = kMax - kMin;
  if (kSpan <= 0) {
    return points.map(() => 0);
  }

  let wMin = Number.POSITIVE_INFINITY;
  let wMax = Number.NEGATIVE_INFINITY;
  for (const p of points) {
    if (p.inercia < wMin) {
      wMin = p.inercia;
    }
    if (p.inercia > wMax) {
      wMax = p.inercia;
    }
  }

  const wSpan = wMax - wMin;
  if (wSpan <= 1e-12) {
    return points.map(() => 0);
  }

  const x0 = 0;
  const y0 = (first.inercia - wMin) / wSpan;
  const xn = 1;
  const yn = (last.inercia - wMin) / wSpan;
  const dx = xn - x0;
  const dy = yn - y0;
  const chordLen = Math.hypot(dx, dy);

  if (chordLen <= 1e-12) {
    return points.map(() => 0);
  }

  const signedDistances = points.map((p) => {
    const xi = (p.k - kMin) / kSpan;
    const yi = (p.inercia - wMin) / wSpan;
    return (dx * (y0 - yi) + dy * (xi - x0)) / chordLen;
  });

  const nonNegative = signedDistances.map((d) => Math.max(0, d));
  const maxPos = Math.max(...nonNegative);
  if (maxPos > 1e-12) {
    return nonNegative.map((d) => d / maxPos);
  }

  const absDistances = signedDistances.map((d) => Math.abs(d));
  const maxAbs = Math.max(...absDistances);
  if (maxAbs > 1e-12) {
    return absDistances.map((d) => d / maxAbs);
  }

  return points.map(() => 0);
}

function renderBar(ratio: number, width = BAR_WIDTH): string {
  const clamped = Math.min(1, Math.max(0, Number.isFinite(ratio) ? ratio : 0));
  const filled = Math.round(clamped * width);
  return '█'.repeat(filled) + '░'.repeat(width - filled);
}

export function renderEvaluateKMarkdown(result: EvaluateKResult): string {
  const lines: string[] = [
    `### Evaluacion de numero de segmentos (k = ${result.kMin}..${result.kMaxEfectivo})`,
    '',
    `- Clientes activos evaluados: **${result.totalClientesActivos}** (fecha de corte: \`${result.fechaCorteDatos}\`)`,
    `- Variables utilizadas (${result.variables.length}): ${result.variables.map((v) => `\`${v}\``).join(', ')}`,
    `- **k_codo (Kneedle):** \`${result.kCodo}\` | **k_max_silueta:** \`${result.kMaxSilueta}\` | **k_sugerido:** \`${result.kSugerido}\``,
    '',
    result.justificacion,
    '',
    '| k | Inercia (WCSS) | Silueta | Min / Max | Codo norm. | Silueta norm. | Combinado | Estado |',
    '| ---: | ---: | ---: | :---: | ---: | ---: | ---: | :--- |',
  ];

  for (const row of result.filas) {
    const estado = row.k === result.kSugerido
      ? 'Sugerido'
      : row.degenerado
        ? 'Degenerado (<=1)'
        : 'Valido';
    lines.push(
      `| ${row.k} | ${row.inercia.toFixed(2)} | ${row.silueta.toFixed(4)} | ${row.tamanoMinimo} / ${row.tamanoMaximo} | ${row.scoreCodoNorm.toFixed(3)} | ${row.scoreSiluetaNorm.toFixed(3)} | ${row.scoreCombinado.toFixed(3)} | ${estado} |`,
    );
  }

  const maxInertia = Math.max(...result.filas.map((r) => r.inercia), 1e-9);
  lines.push('', '#### Grafica de Inercia (Metodo del Codo)', '```text');
  for (const row of result.filas) {
    const marker = row.k === result.kCodo ? '  <-- codo' : '';
    const kLabel = `k=${String(row.k).padStart(2, ' ')}`;
    lines.push(
      `${kLabel} | ${renderBar(row.inercia / maxInertia)} | ${row.inercia.toFixed(2)}${marker}`,
    );
  }
  lines.push('```');

  const maxPosSilhouette = Math.max(...result.filas.map((r) => Math.max(0, r.silueta)), 0.01);
  lines.push('', '#### Grafica de Coeficiente de Silueta', '```text');
  for (const row of result.filas) {
    const marker = row.k === result.kMaxSilueta ? '  <-- max silueta' : '';
    const kLabel = `k=${String(row.k).padStart(2, ' ')}`;
    const ratio = Math.max(0, row.silueta) / maxPosSilhouette;
    lines.push(
      `${kLabel} | ${renderBar(ratio)} | ${row.silueta.toFixed(4)}${marker}`,
    );
  }
  lines.push('```');

  return lines.join('\n');
}

interface MultiStartKMeansOutcome {
  clusters: number[];
  centroids: number[][];
  inercia: number;
  seed: number;
}

function computeInertia(
  scaledMatrix: readonly (readonly number[])[],
  clusters: readonly number[],
  centroids: readonly (readonly number[])[],
): number {
  let total = 0;
  for (let i = 0; i < scaledMatrix.length; i++) {
    const point = scaledMatrix[i];
    const clusterIdx = clusters[i];
    if (!point || clusterIdx === undefined) {
      continue;
    }
    const centroid = centroids[clusterIdx];
    if (!centroid) {
      continue;
    }
    total += squaredEuclideanDistance(point, centroid);
  }
  return total;
}

function hasFiniteCentroids(centroids: readonly (readonly number[])[]): boolean {
  return centroids.every((row) => row.every((val) => Number.isFinite(val)));
}

function runMultiStartKMeans(scaledMatrix: number[][], k: number): MultiStartKMeansOutcome {
  let best: MultiStartKMeansOutcome | null = null;

  for (const seed of SEEDS) {
    let result;
    try {
      result = kmeans(scaledMatrix, k, {
        initialization: 'kmeans++',
        seed,
        maxIterations: MAX_ITERATIONS,
      });
      if (!hasFiniteCentroids(result.centroids)) {
        result = kmeans(scaledMatrix, k, {
          initialization: 'random',
          seed,
          maxIterations: MAX_ITERATIONS,
        });
      }
    } catch {
      result = kmeans(scaledMatrix, k, {
        initialization: 'random',
        seed,
        maxIterations: MAX_ITERATIONS,
      });
    }

    const inercia = computeInertia(scaledMatrix, result.clusters, result.centroids);
    if (!best || inercia < best.inercia) {
      best = {
        clusters: [...result.clusters],
        centroids: result.centroids.map((c) => [...c]),
        inercia,
        seed,
      };
    }
  }

  if (!best) {
    throw new ClusteringValidationError('No se pudo ejecutar K-means sobre los datos proporcionados.');
  }

  return best;
}

function aggregateShareMap(
  members: readonly CustomerProfile[],
  mapSelector: (customer: CustomerProfile) => Readonly<Record<string, number>>,
  fallbackSelector: (customer: CustomerProfile) => string | null,
): Array<{ key: string; participacion: number }> {
  const totals = new Map<string, number>();
  let totalWeight = 0;

  for (const customer of members) {
    const shareMap = mapSelector(customer);
    const entries = Object.entries(shareMap).filter(
      ([k, v]) => k.trim().length > 0 && Number.isFinite(v) && v > 0,
    );

    if (entries.length > 0) {
      for (const [key, value] of entries) {
        totals.set(key, (totals.get(key) ?? 0) + value);
        totalWeight += value;
      }
    } else {
      const fallback = fallbackSelector(customer)?.trim();
      if (fallback && fallback.length > 0) {
        totals.set(fallback, (totals.get(fallback) ?? 0) + 1);
        totalWeight += 1;
      }
    }
  }

  if (totalWeight <= 0) {
    return [];
  }

  return [...totals.entries()]
    .map(([key, value]) => ({
      key,
      participacion: roundTo(value / totalWeight, 4),
    }))
    .sort((a, b) => b.participacion - a.participacion || a.key.localeCompare(b.key))
    .slice(0, 5);
}

function aggregateRegions(
  members: readonly CustomerProfile[],
): Array<{ region: string; participacion: number }> {
  const counts = new Map<string, number>();
  let total = 0;
  for (const customer of members) {
    const region = customer.regionHabitual?.trim();
    if (region && region.length > 0) {
      counts.set(region, (counts.get(region) ?? 0) + 1);
      total += 1;
    }
  }
  if (total === 0) {
    return [];
  }
  return [...counts.entries()]
    .map(([region, count]) => ({
      region,
      participacion: roundTo(count / total, 4),
    }))
    .sort((a, b) => b.participacion - a.participacion || a.region.localeCompare(b.region))
    .slice(0, 5);
}

function aggregateTopProducts(members: readonly CustomerProfile[]): CustomerTopProduct[] {
  const byProduct = new Map<number, CustomerTopProduct>();
  for (const customer of members) {
    for (const prod of customer.topProductos) {
      const existing = byProduct.get(prod.productoId);
      if (existing) {
        existing.unidades += prod.unidades;
        existing.gasto = roundTo(existing.gasto + prod.gasto, 2);
      } else {
        byProduct.set(prod.productoId, {
          productoId: prod.productoId,
          nombre: prod.nombre,
          presentacion: prod.presentacion,
          categoria: prod.categoria,
          unidades: prod.unidades,
          gasto: roundTo(prod.gasto, 2),
        });
      }
    }
  }

  return [...byProduct.values()]
    .sort((a, b) => b.gasto - a.gasto || b.unidades - a.unidades || a.productoId - b.productoId)
    .slice(0, 5);
}

export class ClusteringService {
  private state: SegmentationState | null = null;

  public syncWithFingerprint(fingerprint: DbFingerprint): boolean {
    if (this.state === null) {
      return false;
    }
    if (!fingerprintsEqual(this.state.fingerprint, fingerprint)) {
      this.state = null;
      return true;
    }
    return false;
  }

  public getCurrentState(): SegmentationState | null {
    return this.state;
  }

  public evaluateK(
    snapshot: CustomerDatasetSnapshot,
    kMin = 2,
    kMax = 10,
    variables?: readonly string[],
  ): { result: EvaluateKResult; markdown: string } {
    if (!Number.isInteger(kMin) || !Number.isInteger(kMax)) {
      throw new ClusteringValidationError('k_min y k_max deben ser numeros enteros.');
    }
    if (kMin < 2 || kMax > 25 || kMin > kMax) {
      throw new ClusteringValidationError(
        `Rango invalido (k_min=${kMin}, k_max=${kMax}). Debe cumplirse 2 <= k_min <= k_max <= 25.`,
      );
    }

    const activeCustomers = snapshot.clientes.filter((c) => c.tieneCompras);
    if (activeCustomers.length < 3) {
      throw new ClusteringValidationError(
        `Se requieren al menos 3 clientes activos con compras para evaluar k; actualmente hay ${activeCustomers.length}.`,
      );
    }
    if (activeCustomers.length <= kMin) {
      throw new ClusteringValidationError(
        `Clientes activos insuficientes (${activeCustomers.length}) para k_min=${kMin}. Se requieren al menos ${kMin + 1} clientes activos.`,
      );
    }

    const resolvedVariables = resolveClusteringVariables(variables, activeCustomers);
    const kMaxEfectivo = Math.min(kMax, activeCustomers.length - 1);

    const rawMatrix = activeCustomers.map((customer) =>
      extractCustomerVector(customer, resolvedVariables),
    );
    const { scaledMatrix } = fitStandardScaler(rawMatrix, resolvedVariables);

    const preliminary: Array<{
      k: number;
      inercia: number;
      silueta: number;
      tamanoMinimo: number;
      tamanoMaximo: number;
      degenerado: boolean;
    }> = [];

    for (let k = kMin; k <= kMaxEfectivo; k++) {
      const run = runMultiStartKMeans(scaledMatrix, k);
      const silueta = computeSilhouetteScore(scaledMatrix, run.clusters);
      const sizes = new Array<number>(k).fill(0);
      for (const clusterIdx of run.clusters) {
        if (clusterIdx >= 0 && clusterIdx < k) {
          sizes[clusterIdx] = (sizes[clusterIdx] ?? 0) + 1;
        }
      }
      const tamanoMinimo = Math.min(...sizes);
      const tamanoMaximo = Math.max(...sizes);

      preliminary.push({
        k,
        inercia: roundTo(run.inercia, 4),
        silueta: roundTo(silueta, 4),
        tamanoMinimo,
        tamanoMaximo,
        degenerado: tamanoMinimo <= 1,
      });
    }

    const kneedleScores = computeKneedleScores(
      preliminary.map((row) => ({ k: row.k, inercia: row.inercia })),
    );

    const siluetas = preliminary.map((row) => row.silueta);
    const minSil = Math.min(...siluetas);
    const maxSil = Math.max(...siluetas);
    const silSpan = maxSil - minSil;

    const filas: EvaluateKRow[] = preliminary.map((row, index) => {
      const scoreCodoNorm = roundTo(kneedleScores[index] ?? 0, 4);
      const scoreSiluetaNorm = roundTo(
        silSpan <= 1e-12 ? (maxSil > 0 ? 1 : 0) : (row.silueta - minSil) / silSpan,
        4,
      );
      const scoreCombinado = roundTo(0.5 * scoreCodoNorm + 0.5 * scoreSiluetaNorm, 4);
      return {
        ...row,
        scoreCodoNorm,
        scoreSiluetaNorm,
        scoreCombinado,
      };
    });

    const bestElbowRow = filas.reduce((best, curr) =>
      curr.scoreCodoNorm > best.scoreCodoNorm ? curr : best,
    );
    const bestSilhouetteRow = filas.reduce((best, curr) =>
      curr.silueta > best.silueta ? curr : best,
    );

    const nonDegenerate = filas.filter((row) => !row.degenerado);
    const candidatePool = nonDegenerate.length > 0 ? nonDegenerate : filas;
    const suggestedRow = candidatePool.reduce((best, curr) => {
      if (curr.scoreCombinado > best.scoreCombinado) {
        return curr;
      }
      if (curr.scoreCombinado === best.scoreCombinado && curr.silueta > best.silueta) {
        return curr;
      }
      return best;
    });

    const capNote =
      kMaxEfectivo < kMax
        ? ` El limite superior se acoto de ${kMax} a ${kMaxEfectivo} por la cantidad de clientes activos (${activeCustomers.length}).`
        : '';
    const degenerateCount = filas.length - nonDegenerate.length;
    const degenerateNote =
      degenerateCount > 0 && nonDegenerate.length > 0
        ? ` Se descartaron ${degenerateCount} valor(es) de k con clusters degenerados de tamano <= 1.`
        : '';

    const justificacion =
      `El metodo del codo (Kneedle) identifica k=${bestElbowRow.k} (WCSS=${bestElbowRow.inercia.toFixed(2)}), ` +
      `mientras que el coeficiente de silueta alcanza su maximo en k=${bestSilhouetteRow.k} (silueta=${bestSilhouetteRow.silueta.toFixed(4)}). ` +
      `Se sugiere k=${suggestedRow.k} al maximizar el puntaje combinado codo+silueta (${suggestedRow.scoreCombinado.toFixed(3)}, ` +
      `silueta=${suggestedRow.silueta.toFixed(4)}, tamanos de ${suggestedRow.tamanoMinimo} a ${suggestedRow.tamanoMaximo} clientes).` +
      `${capNote}${degenerateNote}`;

    const result: EvaluateKResult = {
      kMin,
      kMaxSolicitado: kMax,
      kMaxEfectivo,
      totalClientesActivos: activeCustomers.length,
      fechaCorteDatos: snapshot.fechaCorte,
      variables: resolvedVariables,
      filas,
      kCodo: bestElbowRow.k,
      kMaxSilueta: bestSilhouetteRow.k,
      kSugerido: suggestedRow.k,
      justificacion,
    };

    return {
      result,
      markdown: renderEvaluateKMarkdown(result),
    };
  }

  public segmentCustomers(
    snapshot: CustomerDatasetSnapshot,
    k: number,
    variables?: readonly string[],
  ): SegmentationState {
    if (!Number.isInteger(k) || k < 2) {
      throw new ClusteringValidationError(
        `El parametro k debe ser un entero mayor o igual a 2 (recibido: ${String(k)}).`,
      );
    }

    const activeCustomers = snapshot.clientes.filter((c) => c.tieneCompras);
    const totalClientesSinCompras = snapshot.clientes.length - activeCustomers.length;

    if (activeCustomers.length < 3 || k >= activeCustomers.length) {
      throw new ClusteringValidationError(
        `No es posible segmentar con k=${k} para ${activeCustomers.length} clientes activos. Debe cumplirse 2 <= k < ${activeCustomers.length}.`,
      );
    }

    const resolvedVariables = resolveClusteringVariables(variables, activeCustomers);
    const rawMatrix = activeCustomers.map((customer) =>
      extractCustomerVector(customer, resolvedVariables),
    );
    const { scaledMatrix, scaler } = fitStandardScaler(rawMatrix, resolvedVariables);

    const bestRun = runMultiStartKMeans(scaledMatrix, k);
    const silueta = roundTo(computeSilhouetteScore(scaledMatrix, bestRun.clusters), 4);

    const rawBuckets = new Array<number[]>(k);
    for (let idx = 0; idx < k; idx++) {
      rawBuckets[idx] = [];
    }
    for (let i = 0; i < activeCustomers.length; i++) {
      const rawCluster = bestRun.clusters[i];
      if (rawCluster !== undefined && rawCluster >= 0 && rawCluster < k) {
        rawBuckets[rawCluster]?.push(i);
      }
    }

    const rawOrderInfo = rawBuckets.map((memberIndices, rawClusterId) => {
      const count = memberIndices.length;
      const montoPromedio =
        count > 0
          ? memberIndices.reduce((acc, idx) => acc + (activeCustomers[idx]?.montoTotal ?? 0), 0) /
            count
          : 0;
      const frecuenciaPromedio =
        count > 0
          ? memberIndices.reduce(
              (acc, idx) => acc + (activeCustomers[idx]?.frecuenciaCompras ?? 0),
              0,
            ) / count
          : 0;
      return { rawClusterId, memberIndices, montoPromedio, frecuenciaPromedio, count };
    });

    rawOrderInfo.sort(
      (a, b) =>
        b.montoPromedio - a.montoPromedio ||
        b.count - a.count ||
        b.frecuenciaPromedio - a.frecuenciaPromedio ||
        a.rawClusterId - b.rawClusterId,
    );

    const asignacionesPorCliente: Record<number, number> = {};
    const distanciasPorCliente: Record<number, number> = {};
    const centroidesScaled: number[][] = [];
    const segmentos: SegmentProfile[] = [];

    for (let pos = 0; pos < rawOrderInfo.length; pos++) {
      const info = rawOrderInfo[pos];
      if (!info) {
        continue;
      }
      const segmentoId = pos + 1;
      const scaledCentroid = bestRun.centroids[info.rawClusterId] ?? new Array<number>(resolvedVariables.length).fill(0);
      centroidesScaled.push([...scaledCentroid]);

      const members: CustomerProfile[] = [];
      let distanceSum = 0;

      for (const customerIdx of info.memberIndices) {
        const customer = activeCustomers[customerIdx];
        const scaledVec = scaledMatrix[customerIdx];
        if (!customer || !scaledVec) {
          continue;
        }
        members.push(customer);
        const dist = roundTo(euclideanDistance(scaledVec, scaledCentroid), 4);
        asignacionesPorCliente[customer.clienteId] = segmentoId;
        distanciasPorCliente[customer.clienteId] = dist;
        distanceSum += dist;
      }

      const tamano = members.length;
      const avg = (getter: (c: CustomerProfile) => number): number =>
        tamano > 0 ? roundTo(members.reduce((sum, c) => sum + getter(c), 0) / tamano, 2) : 0;

      const avgRatio = (getter: (c: CustomerProfile) => number): number =>
        tamano > 0 ? roundTo(members.reduce((sum, c) => sum + getter(c), 0) / tamano, 4) : 0;

      const afiliadosCount = members.filter((c) => c.afiliadoLealtad).length;
      const correoCount = members.filter((c) => c.correoDisponible).length;

      const categoriasPrincipales = aggregateShareMap(
        members,
        (c) => c.participacionCategorias,
        (c) => c.categoriaPreferida,
      ).map((entry) => ({ categoria: entry.key, participacion: entry.participacion }));

      const sucursalesPrincipales = aggregateShareMap(
        members,
        (c) => c.participacionSucursales,
        (c) => c.sucursalHabitual,
      ).map((entry) => ({ sucursal: entry.key, participacion: entry.participacion }));

      const regionesPrincipales = aggregateRegions(members);
      const topProductos = aggregateTopProducts(members);

      const centroideOriginalRaw = inverseTransformCentroid(scaledCentroid, scaler);
      const centroideOriginal: Record<string, number> = {};
      const centroideZScore: Record<string, number> = {};
      for (let j = 0; j < resolvedVariables.length; j++) {
        const varName = resolvedVariables[j];
        if (!varName) {
          continue;
        }
        centroideOriginal[varName] = roundTo(centroideOriginalRaw[varName] ?? 0, 4);
        centroideZScore[varName] = roundTo(scaledCentroid[j] ?? 0, 4);
      }

      const { arquetipo, nombre } = inferSegmentNameAndArchetype(
        centroideZScore,
        categoriasPrincipales[0]?.categoria ?? null,
      );

      segmentos.push({
        segmentoId,
        nombre,
        arquetipo,
        tamano,
        porcentajeClientes: roundTo((tamano / activeCustomers.length) * 100, 2),
        centroideOriginal,
        centroideZScore,
        recenciaPromedio: avg((c) => c.recenciaDias),
        frecuenciaPromedio: avg((c) => c.frecuenciaCompras),
        montoPromedio: avg((c) => c.montoTotal),
        ticketPromedio: avg((c) => c.ticketPromedio),
        usoPromocionesPromedio: avgRatio((c) => c.usoPromocionesPct),
        diversidadCategoriasPromedio: avg((c) => c.diversidadCategorias),
        concentracionSucursalPromedio: avgRatio((c) => c.concentracionSucursalPct),
        porcentajeAfiliadosLealtad: tamano > 0 ? roundTo((afiliadosCount / tamano) * 100, 2) : 0,
        porcentajeCorreoDisponible: tamano > 0 ? roundTo((correoCount / tamano) * 100, 2) : 0,
        categoriasPrincipales,
        sucursalesPrincipales,
        regionesPrincipales,
        topProductos,
        distanciaMediaCentroide: tamano > 0 ? roundTo(distanceSum / tamano, 4) : 0,
      });
    }

    const segmentationState: SegmentationState = {
      segmentacionId: `seg-${randomUUID().slice(0, 8)}`,
      k,
      silueta,
      inercia: roundTo(bestRun.inercia, 4),
      fechaEjecucion: new Date().toISOString(),
      fechaCorteDatos: snapshot.fechaCorte,
      fingerprint: { ...snapshot.fingerprint },
      variables: resolvedVariables,
      scaler,
      centroidesScaled,
      asignacionesPorCliente,
      distanciasPorCliente,
      segmentos,
      totalClientesActivos: activeCustomers.length,
      totalClientesSinCompras,
    };

    this.state = segmentationState;
    return segmentationState;
  }

  public describeSegment(segmentoId: number): SegmentProfile {
    if (this.state === null) {
      throw new SegmentationNotActiveError();
    }
    if (!Number.isInteger(segmentoId) || segmentoId < 1 || segmentoId > this.state.k) {
      throw new ClusteringValidationError(
        `segmento_id invalido (${String(segmentoId)}). Debe ser un entero entre 1 y ${this.state.k}.`,
      );
    }
    const profile = this.state.segmentos.find((seg) => seg.segmentoId === segmentoId);
    if (!profile) {
      throw new ClusteringValidationError(`No se encontro el segmento ${segmentoId}.`);
    }
    return profile;
  }

  public getCustomerSegment(
    snapshot: CustomerDatasetSnapshot,
    clienteId: number,
  ): CustomerSegmentResult {
    this.syncWithFingerprint(snapshot.fingerprint);
    if (this.state === null) {
      throw new SegmentationNotActiveError();
    }

    const customer = snapshot.clientes.find((c) => c.clienteId === clienteId);
    if (!customer) {
      return {
        status: 'no_encontrado',
        clienteId,
        nombre: null,
        segmentacionId: this.state.segmentacionId,
        segmentoId: null,
        segmentoNombre: null,
        distanciaCentroide: null,
        distanciaMediaCluster: null,
        mensaje: `No se encontro ningun cliente con cliente_id=${clienteId}.`,
      };
    }

    if (!customer.tieneCompras) {
      return {
        status: 'sin_compras',
        clienteId,
        nombre: customer.nombre,
        segmentacionId: this.state.segmentacionId,
        segmentoId: null,
        segmentoNombre: null,
        distanciaCentroide: null,
        distanciaMediaCluster: null,
        mensaje: `El cliente "${customer.nombre}" (ID ${clienteId}) no registra compras, por lo que no pertenece a ningun segmento activo.`,
      };
    }

    let segmentoId = this.state.asignacionesPorCliente[clienteId];
    let distanciaCentroide = this.state.distanciasPorCliente[clienteId];

    if (segmentoId === undefined || distanciaCentroide === undefined) {
      const scaled = transformVector(
        extractCustomerVector(customer, this.state.variables),
        this.state.scaler,
      );
      let nearestIdx = 0;
      let nearestDist = Number.POSITIVE_INFINITY;
      for (let i = 0; i < this.state.centroidesScaled.length; i++) {
        const centroid = this.state.centroidesScaled[i];
        if (!centroid) {
          continue;
        }
        const dist = euclideanDistance(scaled, centroid);
        if (dist < nearestDist) {
          nearestDist = dist;
          nearestIdx = i;
        }
      }
      segmentoId = nearestIdx + 1;
      distanciaCentroide = roundTo(nearestDist, 4);
    }

    const segment = this.state.segmentos.find((seg) => seg.segmentoId === segmentoId);
    const segmentoNombre = segment?.nombre ?? `Segmento ${segmentoId}`;
    const distanciaMediaCluster = segment?.distanciaMediaCentroide ?? 0;

    return {
      status: 'asignado',
      clienteId,
      nombre: customer.nombre,
      segmentacionId: this.state.segmentacionId,
      segmentoId,
      segmentoNombre,
      distanciaCentroide,
      distanciaMediaCluster,
      mensaje: `El cliente "${customer.nombre}" (ID ${clienteId}) pertenece al segmento ${segmentoId} (${segmentoNombre}), a distancia Z-score ${distanciaCentroide.toFixed(4)} del centroide (media del cluster: ${distanciaMediaCluster.toFixed(4)}).`,
    };
  }
}
