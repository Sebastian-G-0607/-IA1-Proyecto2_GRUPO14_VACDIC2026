import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { ModelValidationError } from '../../src/domain/churnModel.js';
import { ModelRegistry } from '../../src/domain/modelRegistry.js';
import {
  writeTestPhase2Artifacts,
  type TestPhase2ArtifactsOptions,
} from '../helpers/makeTestOnnx.js';

function sha256(filePath: string): string {
  return createHash('sha256').update(readFileSync(filePath)).digest('hex');
}

function publishVersionedRelease(
  modelsDir: string,
  releaseId: string,
  options: TestPhase2ArtifactsOptions,
): { releaseDir: string; manifestPath: string } {
  const releaseRel = `releases/${releaseId}`;
  const releaseDir = path.join(modelsDir, releaseRel);
  const written = writeTestPhase2Artifacts(releaseDir, options);

  const manifest = {
    release_id: releaseId,
    release_dir: releaseRel,
    publicado_utc: new Date().toISOString(),
    abandono: {
      version: written.churnMetrics.version,
      fecha_corte: written.churnMetrics.fecha_corte,
      clasificador: written.churnMetrics.clasificador,
      model_sha256: sha256(path.join(releaseDir, 'abandono', 'model.onnx')),
      metrics_sha256: sha256(path.join(releaseDir, 'abandono', 'metrics.json')),
    },
    reglas: {
      version: written.rulesMetrics.version,
      fecha_corte: written.rulesMetrics.fecha_corte,
      algoritmo: written.rulesMetrics.algoritmo,
      rules_sha256: sha256(path.join(releaseDir, 'reglas', 'rules.json')),
      metrics_sha256: sha256(path.join(releaseDir, 'reglas', 'metrics.json')),
    },
  };

  const manifestPath = path.join(modelsDir, 'manifest.json');
  const tmpManifest = path.join(modelsDir, `.manifest.${releaseId}.tmp`);
  writeFileSync(tmpManifest, JSON.stringify(manifest, null, 2), 'utf8');
  renameSync(tmpManifest, manifestPath);

  return { releaseDir, manifestPath };
}

const silentLogger = {
  info: () => {},
  warn: () => {},
};

describe('ModelRegistry', () => {
  const dirsToCleanup: string[] = [];

  const makeTmpDir = (): string => {
    const dir = mkdtempSync(path.join(tmpdir(), 'marketing-registry-'));
    dirsToCleanup.push(dir);
    return dir;
  };

  afterEach(() => {
    while (dirsToCleanup.length > 0) {
      const dir = dirsToCleanup.pop();
      if (dir) {
        rmSync(dir, { recursive: true, force: true });
      }
    }
  });

  it('carga una version inmutable validando SHA-256 y recarga atomicamente al cambiar manifest.json', async () => {
    const modelsDir = makeTmpDir();
    publishVersionedRelease(modelsDir, 'rel-001', {
      churnVersion: '1.0.0',
      rulesVersion: '1.0.0',
      umbral: 0.42,
      fechaCorte: '2026-10-31',
    });

    const registry = await ModelRegistry.create(modelsDir, { logger: silentLogger });
    expect(registry.getActiveReleaseId()).toBe('rel-001');
    expect(registry.getSnapshot().churnModel.getMetadata().version).toBe('1.0.0');
    expect(registry.getSnapshot().churnModel.getMetadata().umbral).toBe(0.42);
    expect(registry.getSnapshot().associationRules.getMetadata().version).toBe('1.0.0');

    // Sin cambios no recarga
    expect(await registry.ensureFresh()).toBe(false);

    // Publicar nueva version inmutable rel-002
    publishVersionedRelease(modelsDir, 'rel-002', {
      churnVersion: '2.0.0',
      rulesVersion: '2.0.0',
      umbral: 0.58,
      fechaCorte: '2026-11-30',
    });

    expect(await registry.ensureFresh()).toBe(true);
    const snap2 = registry.getSnapshot();
    expect(snap2.releaseId).toBe('rel-002');
    expect(snap2.churnModel.getMetadata().version).toBe('2.0.0');
    expect(snap2.churnModel.getMetadata().umbral).toBe(0.58);
    expect(snap2.associationRules.getMetadata().version).toBe('2.0.0');
    expect(registry.getLastReloadError()).toBeNull();
  });

  it('conserva la version anterior funcional ante ONNX corrupto, SHA-256 alterado, JSON invalido o path traversal', async () => {
    const modelsDir = makeTmpDir();
    publishVersionedRelease(modelsDir, 'rel-buena', {
      churnVersion: '1.0.0',
      rulesVersion: '1.0.0',
      umbral: 0.45,
    });

    const registry = await ModelRegistry.create(modelsDir, { logger: silentLogger });
    expect(registry.getActiveReleaseId()).toBe('rel-buena');

    // 1. ONNX corrupto (con SHA-256 coincidente para forzar fallo en onnxruntime)
    const badOnnxDir = path.join(modelsDir, 'releases', 'rel-onnx-corrupto');
    const writtenBad = writeTestPhase2Artifacts(badOnnxDir, {
      churnVersion: '9.0.0',
      rulesVersion: '9.0.0',
    });
    writeFileSync(path.join(badOnnxDir, 'abandono', 'model.onnx'), Buffer.from('not-an-onnx'));
    writeFileSync(
      path.join(modelsDir, 'manifest.json'),
      JSON.stringify({
        release_id: 'rel-onnx-corrupto',
        release_dir: 'releases/rel-onnx-corrupto',
        abandono: {
          version: writtenBad.churnMetrics.version,
          fecha_corte: writtenBad.churnMetrics.fecha_corte,
          clasificador: writtenBad.churnMetrics.clasificador,
          model_sha256: sha256(path.join(badOnnxDir, 'abandono', 'model.onnx')),
          metrics_sha256: sha256(path.join(badOnnxDir, 'abandono', 'metrics.json')),
        },
        reglas: {
          version: writtenBad.rulesMetrics.version,
          fecha_corte: writtenBad.rulesMetrics.fecha_corte,
          algoritmo: writtenBad.rulesMetrics.algoritmo,
          rules_sha256: sha256(path.join(badOnnxDir, 'reglas', 'rules.json')),
          metrics_sha256: sha256(path.join(badOnnxDir, 'reglas', 'metrics.json')),
        },
      }),
    );

    expect(await registry.ensureFresh()).toBe(false);
    expect(registry.getActiveReleaseId()).toBe('rel-buena');
    expect(registry.getSnapshot().churnModel.getMetadata().version).toBe('1.0.0');
    expect(registry.getSnapshot().associationRules.getMetadata().version).toBe('1.0.0');
    expect(registry.getLastReloadError()).toBeTruthy();

    // 2. SHA-256 no coincide con el archivo en disco
    const tamperedDir = path.join(modelsDir, 'releases', 'rel-hash-roto');
    const writtenTampered = writeTestPhase2Artifacts(tamperedDir, {
      churnVersion: '3.0.0',
      rulesVersion: '3.0.0',
    });
    writeFileSync(
      path.join(modelsDir, 'manifest.json'),
      JSON.stringify({
        release_id: 'rel-hash-roto',
        release_dir: 'releases/rel-hash-roto',
        abandono: {
          version: writtenTampered.churnMetrics.version,
          fecha_corte: writtenTampered.churnMetrics.fecha_corte,
          clasificador: writtenTampered.churnMetrics.clasificador,
          model_sha256: 'a'.repeat(64),
          metrics_sha256: sha256(path.join(tamperedDir, 'abandono', 'metrics.json')),
        },
        reglas: {
          version: writtenTampered.rulesMetrics.version,
          fecha_corte: writtenTampered.rulesMetrics.fecha_corte,
          algoritmo: writtenTampered.rulesMetrics.algoritmo,
          rules_sha256: sha256(path.join(tamperedDir, 'reglas', 'rules.json')),
          metrics_sha256: sha256(path.join(tamperedDir, 'reglas', 'metrics.json')),
        },
      }),
    );

    expect(await registry.ensureFresh()).toBe(false);
    expect(registry.getActiveReleaseId()).toBe('rel-buena');
    expect(registry.getLastReloadError()).toContain('Integridad comprometida');

    // 3. Path traversal fuera de MODELS_DIR
    writeFileSync(
      path.join(modelsDir, 'manifest.json'),
      JSON.stringify({
        release_id: 'rel-traversal',
        release_dir: '../afuera',
        abandono: {
          version: '4.0.0',
          fecha_corte: '2026-11-30',
          clasificador: 'LogisticRegression',
          model_sha256: 'b'.repeat(64),
          metrics_sha256: 'b'.repeat(64),
        },
        reglas: {
          version: '4.0.0',
          fecha_corte: '2026-11-30',
          algoritmo: 'FP-Growth',
          rules_sha256: 'b'.repeat(64),
          metrics_sha256: 'b'.repeat(64),
        },
      }),
    );

    expect(await registry.ensureFresh()).toBe(false);
    expect(registry.getActiveReleaseId()).toBe('rel-buena');

    // 4. JSON truncado / corrupto
    writeFileSync(path.join(modelsDir, 'manifest.json'), '{corrupto');
    expect(await registry.ensureFresh()).toBe(false);
    expect(registry.getActiveReleaseId()).toBe('rel-buena');

    // 5. Recuperacion limpia al publicar una version valida posterior
    publishVersionedRelease(modelsDir, 'rel-recuperada', {
      churnVersion: '5.0.0',
      rulesVersion: '5.0.0',
      umbral: 0.55,
    });
    expect(await registry.ensureFresh()).toBe(true);
    expect(registry.getActiveReleaseId()).toBe('rel-recuperada');
    expect(registry.getSnapshot().churnModel.getMetadata().version).toBe('5.0.0');
    expect(registry.getSnapshot().associationRules.getMetadata().version).toBe('5.0.0');
  });

  it('mantiene coherencia de version ante recargas y publicaciones concurrentes', async () => {
    const modelsDir = makeTmpDir();
    publishVersionedRelease(modelsDir, 'rel-c1', {
      churnVersion: '1.0.0',
      rulesVersion: '1.0.0',
      umbral: 0.35,
    });

    const registry = await ModelRegistry.create(modelsDir, { logger: silentLogger });

    // Disparar multiples publicaciones sucesivas y consultas concurrentes
    const tareas: Promise<void>[] = [];
    for (let i = 2; i <= 6; i += 1) {
      publishVersionedRelease(modelsDir, `rel-c${i}`, {
        churnVersion: `${i}.0.0`,
        rulesVersion: `${i}.0.0`,
        umbral: 0.3 + i * 0.05,
      });
      for (let req = 0; req < 4; req += 1) {
        tareas.push(
          registry.ensureFresh().then(() => {
            const snap = registry.getSnapshot();
            // Regla critica: abandono y reglas NUNCA pueden pertenecer a versiones distintas
            expect(snap.churnModel.getMetadata().version).toBe(
              snap.associationRules.getMetadata().version,
            );
          }),
        );
      }
    }

    await Promise.all(tareas);
    await registry.ensureFresh();

    const finalSnap = registry.getSnapshot();
    expect(finalSnap.releaseId).toBe('rel-c6');
    expect(finalSnap.churnModel.getMetadata().version).toBe('6.0.0');
    expect(finalSnap.associationRules.getMetadata().version).toBe('6.0.0');
  });

  it('inicia en modo degradado sin manifest y carga automaticamente al publicarse el primer release', async () => {
    const modelsDir = makeTmpDir();
    const registry = await ModelRegistry.create(modelsDir, { logger: silentLogger });
    expect(registry.getSnapshot().churnModel.isLoaded()).toBe(false);
    expect(registry.getSnapshot().associationRules.isLoaded()).toBe(false);

    publishVersionedRelease(modelsDir, 'rel-inicial', {
      churnVersion: '1.0.0',
      rulesVersion: '1.0.0',
      umbral: 0.5,
    });

    expect(await registry.ensureFresh()).toBe(true);
    expect(registry.getSnapshot().churnModel.isLoaded()).toBe(true);
    expect(registry.getSnapshot().associationRules.isLoaded()).toBe(true);
    expect(registry.getActiveReleaseId()).toBe('rel-inicial');
  });

  it('falla al iniciar si manifest.json inicial esta corrupto', async () => {
    const modelsDir = makeTmpDir();
    writeFileSync(path.join(modelsDir, 'manifest.json'), '{"release_id": ""}', 'utf8');
    await expect(ModelRegistry.create(modelsDir, { logger: silentLogger })).rejects.toThrow(
      ModelValidationError,
    );
  });
});
