import { createHash } from 'node:crypto';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
  bootstrapMarketingRuntime,
  createMarketingHttpApp,
  type MarketingRuntime,
} from '../../src/app.js';
import type { AppConfig } from '../../src/config/env.js';
import {
  startFakeDbMcpServer,
  type FakeDbMcpServerHandle,
} from '../helpers/fakeDbMcpServer.js';
import {
  writeTestPhase2Artifacts,
  type TestPhase2ArtifactsOptions,
} from '../helpers/makeTestOnnx.js';
import { generateTestRsaKeyPair, mintTestUserJwt } from '../helpers/rsaKeys.js';

function sha256(filePath: string): string {
  return createHash('sha256').update(readFileSync(filePath)).digest('hex');
}

function publishRelease(
  modelsDir: string,
  releaseId: string,
  options: TestPhase2ArtifactsOptions,
): void {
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

  const tmpPath = path.join(modelsDir, `.manifest.${releaseId}.tmp`);
  writeFileSync(tmpPath, JSON.stringify(manifest, null, 2), 'utf8');
  renameSync(tmpPath, path.join(modelsDir, 'manifest.json'));
}

describe('Recarga automatica en vivo de marketing-mcp sobre HTTP', () => {
  let fakeDb: FakeDbMcpServerHandle;
  let modelsDir: string;
  let serverUrl: string;
  let httpServer: http.Server;
  let runtime: MarketingRuntime;
  let gerenteToken: string;

  beforeAll(async () => {
    const userKeys = generateTestRsaKeyPair();
    const serviceKeys = generateTestRsaKeyPair();

    fakeDb = await startFakeDbMcpServer({
      publicKeyPem: serviceKeys.publicKeyPem,
      expectedIssuer: 'robotin-mcp-marketing',
      expectedKid: 'test-marketing-kid',
    });

    modelsDir = mkdtempSync(path.join(tmpdir(), 'marketing-hot-reload-'));
    publishRelease(modelsDir, 'rel-live-v1', {
      churnVersion: '1.0.0-live',
      rulesVersion: '1.0.0-live',
      umbral: 0.4,
      fechaCorte: '2026-10-31',
    });

    const config: AppConfig = {
      host: '127.0.0.1',
      port: 0,
      mcpPath: '/mcp',
      mcpJsonResponse: true,
      allowedOrigins: ['http://localhost:*', 'http://127.0.0.1:*'],
      jwtPublicKeyPem: userKeys.publicKeyPem,
      jwtIssuers: ['robotin-mcp-client'],
      jwtLeewaySeconds: 30,
      serviceJwtPrivateKeyPem: serviceKeys.privateKeyPem,
      serviceJwtKid: 'test-marketing-kid',
      serviceJwtIssuer: 'robotin-mcp-marketing',
      serviceJwtAudience: '',
      serviceJwtTtlSeconds: 300,
      dbMcpUrl: fakeDb.url,
      dbMcpTimeoutMs: 5000,
      dbPageSize: 100,
      modelsDir,
    };

    runtime = await bootstrapMarketingRuntime(config);
    const app = createMarketingHttpApp(config, runtime);
    httpServer = http.createServer(app);
    await new Promise<void>((resolve) => {
      httpServer.listen(0, '127.0.0.1', () => resolve());
    });
    const addr = httpServer.address() as AddressInfo;
    serverUrl = `http://127.0.0.1:${addr.port}/mcp`;

    gerenteToken = await mintTestUserJwt({
      privateKeyPem: userKeys.privateKeyPem,
      sub: 'gerente-live',
      username: 'gerente',
      role: 'gerente',
      clienteId: null,
      sucursalId: null,
    });
  });

  afterAll(async () => {
    runtime?.unsubscribeDbChanges();
    if (httpServer) {
      await new Promise<void>((resolve, reject) => {
        httpServer.close((err) => (err ? reject(err) : resolve()));
      });
    }
    if (fakeDb) {
      await fakeDb.close();
    }
    if (modelsDir) {
      rmSync(modelsDir, { recursive: true, force: true });
    }
  });

  async function withGerenteClient<T>(fn: (client: Client) => Promise<T>): Promise<T> {
    const transport = new StreamableHTTPClientTransport(new URL(serverUrl), {
      requestInit: {
        headers: {
          Authorization: `Bearer ${gerenteToken}`,
        },
      },
    });
    const client = new Client({ name: 'hot-reload-test', version: '1.0.0' });
    await client.connect(transport);
    try {
      return await fn(client);
    } finally {
      await client.close();
    }
  }

  it('recarga v2 sin reiniciar el servidor y conserva v2 si v3 llega corrupta', async () => {
    // 1. Verificar v1 activa
    await withGerenteClient(async (client) => {
      const abRes = await client.readResource({ uri: 'marketing://modelos/abandono' });
      const regRes = await client.readResource({ uri: 'marketing://reglas-asociacion' });
      const ab = JSON.parse((abRes.contents[0] as { text: string }).text);
      const reg = JSON.parse((regRes.contents[0] as { text: string }).text);
      expect(ab.version).toBe('1.0.0-live');
      expect(ab.umbral).toBe(0.4);
      expect(reg.version).toBe('1.0.0-live');
    });

    // 2. Publicar v2 mientras el servidor HTTP sigue corriendo
    publishRelease(modelsDir, 'rel-live-v2', {
      churnVersion: '2.0.0-live',
      rulesVersion: '2.0.0-live',
      umbral: 0.62,
      fechaCorte: '2026-11-30',
    });

    // 3. Sin reiniciar, la siguiente solicitud MCP ya sirve v2 en herramientas y recursos
    await withGerenteClient(async (client) => {
      const abRes = await client.readResource({ uri: 'marketing://modelos/abandono' });
      const regRes = await client.readResource({ uri: 'marketing://reglas-asociacion' });
      const ab = JSON.parse((abRes.contents[0] as { text: string }).text);
      const reg = JSON.parse((regRes.contents[0] as { text: string }).text);
      expect(ab.version).toBe('2.0.0-live');
      expect(ab.umbral).toBe(0.62);
      expect(reg.version).toBe('2.0.0-live');

      const pred = await client.callTool({ name: 'riesgo_abandono', arguments: { cliente_id: 1 } });
      expect(pred.isError).toBeFalsy();
      expect((pred.structuredContent as { modelo_version: string }).modelo_version).toBe('2.0.0-live');
    });

    // 4. Publicar manifest corrupto -> servidor sigue sirviendo v2 sin caerse ni mezclar versiones
    writeFileSync(path.join(modelsDir, 'manifest.json'), '{"release_id": "roto", "release_dir": "../no"}');

    await withGerenteClient(async (client) => {
      const abRes = await client.readResource({ uri: 'marketing://modelos/abandono' });
      const regRes = await client.readResource({ uri: 'marketing://reglas-asociacion' });
      const ab = JSON.parse((abRes.contents[0] as { text: string }).text);
      const reg = JSON.parse((regRes.contents[0] as { text: string }).text);
      expect(ab.version).toBe('2.0.0-live');
      expect(reg.version).toBe('2.0.0-live');
    });
  });
});
