import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { z } from 'zod';
import { AssociationRulesService } from './associationRules.js';
import { ChurnModelService, ModelValidationError } from './churnModel.js';
import { ISO_DATE_REGEX } from './utils.js';

const SHA256_HEX_REGEX = /^[a-f0-9]{64}$/i;

const modelManifestSchema = z.object({
  release_id: z.string().trim().min(1),
  release_dir: z.string().trim().min(1).optional(),
  publicado_utc: z.string().trim().min(1).optional(),
  abandono: z.object({
    version: z.string().trim().min(1),
    fecha_corte: z.string().regex(ISO_DATE_REGEX, 'abandono.fecha_corte debe tener formato YYYY-MM-DD'),
    clasificador: z.string().trim().min(1),
    model_sha256: z.string().regex(SHA256_HEX_REGEX, 'abandono.model_sha256 invalido'),
    metrics_sha256: z.string().regex(SHA256_HEX_REGEX, 'abandono.metrics_sha256 invalido'),
  }),
  reglas: z.object({
    version: z.string().trim().min(1),
    fecha_corte: z.string().regex(ISO_DATE_REGEX, 'reglas.fecha_corte debe tener formato YYYY-MM-DD'),
    algoritmo: z.string().trim().min(1),
    rules_sha256: z.string().regex(SHA256_HEX_REGEX, 'reglas.rules_sha256 invalido'),
    metrics_sha256: z.string().regex(SHA256_HEX_REGEX, 'reglas.metrics_sha256 invalido'),
  }),
});

export type ModelReleaseManifest = z.infer<typeof modelManifestSchema>;

export interface ModelSnapshot {
  readonly churnModel: ChurnModelService;
  readonly associationRules: AssociationRulesService;
  readonly releaseId: string | null;
  readonly manifestSha256: string | null;
  readonly loadedFromDir: string;
}

export interface ModelRegistryOptions {
  logger?: Pick<Console, 'warn' | 'info'>;
}

function sha256Buffer(buffer: Buffer): string {
  return createHash('sha256').update(buffer).digest('hex');
}

function sha256File(filePath: string): string {
  try {
    return sha256Buffer(readFileSync(filePath));
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new ModelValidationError(`No se pudo leer el artefacto ${filePath}: ${detail}`);
  }
}

function assertSha256Matches(filePath: string, expectedHex: string, label: string): void {
  const actual = sha256File(filePath);
  if (actual.toLowerCase() !== expectedHex.toLowerCase()) {
    throw new ModelValidationError(
      `Integridad comprometida en ${label}: SHA-256 esperado ${expectedHex}, obtenido ${actual}.`,
    );
  }
}

function resolveSafeReleaseDir(modelsDir: string, releaseDirRaw: string | undefined): string {
  const baseDir = path.resolve(modelsDir);
  if (!releaseDirRaw || releaseDirRaw === '.') {
    return baseDir;
  }

  if (path.isAbsolute(releaseDirRaw)) {
    throw new ModelValidationError(
      `manifest.json contiene una ruta release_dir absoluta no permitida: ${releaseDirRaw}`,
    );
  }

  const resolved = path.resolve(baseDir, releaseDirRaw);
  const relative = path.relative(baseDir, resolved);
  if (relative.startsWith('..') || path.isAbsolute(relative)) {
    throw new ModelValidationError(
      `manifest.json contiene una ruta release_dir fuera de MODELS_DIR: ${releaseDirRaw}`,
    );
  }

  return resolved;
}

function parseManifest(rawBytes: Buffer): ModelReleaseManifest {
  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(rawBytes.toString('utf8'));
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new ModelValidationError(`manifest.json contiene JSON invalido: ${detail}`);
  }

  const result = modelManifestSchema.safeParse(parsedJson);
  if (!result.success) {
    const summary = result.error.issues
      .map((issue) => `${issue.path.join('.') || 'raiz'}: ${issue.message}`)
      .join('; ');
    throw new ModelValidationError(`manifest.json no cumple el contrato esperado: ${summary}`);
  }

  return result.data;
}

async function loadSnapshotFromManifest(
  modelsDir: string,
  manifestBytes: Buffer,
  manifestSha256: string,
): Promise<ModelSnapshot> {
  const manifest = parseManifest(manifestBytes);
  const targetDir = resolveSafeReleaseDir(modelsDir, manifest.release_dir);

  if (!existsSync(targetDir)) {
    throw new ModelValidationError(
      `El directorio de version indicado en manifest.json no existe: ${targetDir}`,
    );
  }

  const abandonoOnnx = path.join(targetDir, 'abandono', 'model.onnx');
  const abandonoMetrics = path.join(targetDir, 'abandono', 'metrics.json');
  const reglasJson = path.join(targetDir, 'reglas', 'rules.json');
  const reglasMetrics = path.join(targetDir, 'reglas', 'metrics.json');

  // Validar los 4 hashes SHA-256 antes de cargar cualquier servicio
  assertSha256Matches(abandonoOnnx, manifest.abandono.model_sha256, 'abandono/model.onnx');
  assertSha256Matches(abandonoMetrics, manifest.abandono.metrics_sha256, 'abandono/metrics.json');
  assertSha256Matches(reglasJson, manifest.reglas.rules_sha256, 'reglas/rules.json');
  assertSha256Matches(reglasMetrics, manifest.reglas.metrics_sha256, 'reglas/metrics.json');

  const [churnModel, associationRules] = await Promise.all([
    ChurnModelService.loadFromDir(targetDir),
    Promise.resolve().then(() => AssociationRulesService.loadFromDir(targetDir)),
  ]);

  if (!churnModel.isLoaded() || !associationRules.isLoaded()) {
    throw new ModelValidationError(
      `La version ${manifest.release_id} en ${targetDir} esta incompleta: faltan artefactos de abandono o reglas.`,
    );
  }

  const churnMeta = churnModel.getMetadata();
  const rulesMeta = associationRules.getMetadata();

  if (
    churnMeta.version !== manifest.abandono.version ||
    churnMeta.fecha_corte !== manifest.abandono.fecha_corte
  ) {
    throw new ModelValidationError(
      `Desajuste de version en abandono para release ${manifest.release_id}: manifest=${manifest.abandono.version} (${manifest.abandono.fecha_corte}), metrics=${churnMeta.version} (${churnMeta.fecha_corte}).`,
    );
  }

  if (
    rulesMeta.version !== manifest.reglas.version ||
    rulesMeta.fecha_corte !== manifest.reglas.fecha_corte
  ) {
    throw new ModelValidationError(
      `Desajuste de version en reglas para release ${manifest.release_id}: manifest=${manifest.reglas.version} (${manifest.reglas.fecha_corte}), metrics=${rulesMeta.version} (${rulesMeta.fecha_corte}).`,
    );
  }

  return {
    churnModel,
    associationRules,
    releaseId: manifest.release_id,
    manifestSha256,
    loadedFromDir: targetDir,
  };
}

async function loadLegacySnapshot(modelsDir: string): Promise<ModelSnapshot> {
  const baseDir = path.resolve(modelsDir);
  const [churnModel, associationRules] = await Promise.all([
    ChurnModelService.loadFromDir(baseDir),
    Promise.resolve().then(() => AssociationRulesService.loadFromDir(baseDir)),
  ]);

  return {
    churnModel,
    associationRules,
    releaseId: null,
    manifestSha256: null,
    loadedFromDir: baseDir,
  };
}

export class ModelRegistry {
  private readonly modelsDir: string;
  private readonly manifestPath: string;
  private readonly logger: Pick<Console, 'warn' | 'info'>;
  private snapshot: ModelSnapshot;
  private lastFailedManifestSha256: string | null = null;
  private lastReloadError: string | null = null;
  private inFlightReload: Promise<boolean> | null = null;

  private constructor(
    modelsDir: string,
    initialSnapshot: ModelSnapshot,
    options: ModelRegistryOptions = {},
  ) {
    this.modelsDir = path.resolve(modelsDir);
    this.manifestPath = path.join(this.modelsDir, 'manifest.json');
    this.snapshot = initialSnapshot;
    this.logger = options.logger ?? console;
  }

  static async create(
    modelsDir: string,
    options: ModelRegistryOptions = {},
  ): Promise<ModelRegistry> {
    const baseDir = path.resolve(modelsDir);
    const manifestPath = path.join(baseDir, 'manifest.json');

    let initial: ModelSnapshot;
    if (existsSync(manifestPath)) {
      const manifestBytes = readFileSync(manifestPath);
      const manifestSha256 = sha256Buffer(manifestBytes);
      initial = await loadSnapshotFromManifest(baseDir, manifestBytes, manifestSha256);
    } else {
      initial = await loadLegacySnapshot(baseDir);
    }

    return new ModelRegistry(baseDir, initial, options);
  }

  getSnapshot(): ModelSnapshot {
    return this.snapshot;
  }

  getActiveReleaseId(): string | null {
    return this.snapshot.releaseId;
  }

  getLastReloadError(): string | null {
    return this.lastReloadError;
  }

  /**
   * Comprueba si manifest.json cambio y recarga de forma atomica y deduplicada.
   * Si la nueva version falla cualquier validacion, conserva intacta la version activa previa.
   */
  async ensureFresh(): Promise<boolean> {
    if (this.inFlightReload !== null) {
      return this.inFlightReload;
    }

    const manifestBytes = this.readManifestIfPresent();
    if (manifestBytes === null) {
      return false;
    }

    const candidateSha = sha256Buffer(manifestBytes);
    if (
      candidateSha === this.snapshot.manifestSha256 ||
      candidateSha === this.lastFailedManifestSha256
    ) {
      return false;
    }

    const reloadPromise = this.performReloadLoop();
    this.inFlightReload = reloadPromise;
    try {
      return await reloadPromise;
    } finally {
      if (this.inFlightReload === reloadPromise) {
        this.inFlightReload = null;
      }
    }
  }

  private readManifestIfPresent(): Buffer | null {
    if (!existsSync(this.manifestPath)) {
      return null;
    }
    try {
      return readFileSync(this.manifestPath);
    } catch {
      return null;
    }
  }

  private async performReloadLoop(): Promise<boolean> {
    let reloaded = false;

    for (let intento = 0; intento < 3; intento += 1) {
      const manifestBytes = this.readManifestIfPresent();
      if (manifestBytes === null) {
        break;
      }

      const candidateSha = sha256Buffer(manifestBytes);
      if (
        candidateSha === this.snapshot.manifestSha256 ||
        candidateSha === this.lastFailedManifestSha256
      ) {
        break;
      }

      try {
        const nextSnapshot = await loadSnapshotFromManifest(
          this.modelsDir,
          manifestBytes,
          candidateSha,
        );
        this.snapshot = nextSnapshot;
        this.lastFailedManifestSha256 = null;
        this.lastReloadError = null;
        reloaded = true;
        this.logger.info(
          `ModelRegistry recargo atomicamente release=${nextSnapshot.releaseId ?? 'legacy'} (abandono=${nextSnapshot.churnModel.getMetadata().version}, reglas=${nextSnapshot.associationRules.getMetadata().version}).`,
        );
      } catch (err) {
        const detail = err instanceof Error ? err.message : String(err);
        this.lastFailedManifestSha256 = candidateSha;
        this.lastReloadError = detail;
        this.logger.warn(
          `ModelRegistry rechazo la nueva version y conserva release=${this.snapshot.releaseId ?? 'legacy'}: ${detail}`,
        );
        break;
      }
    }

    return reloaded;
  }
}
