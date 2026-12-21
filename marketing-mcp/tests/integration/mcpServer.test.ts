import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { mkdtempSync, rmSync } from 'node:fs';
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
import type { AssociationRulesFile } from '../../src/domain/types.js';
import {
  startFakeDbMcpServer,
  type FakeDbMcpServerHandle,
} from '../helpers/fakeDbMcpServer.js';
import { writeTestPhase2Artifacts } from '../helpers/makeTestOnnx.js';
import { generateTestRsaKeyPair, mintTestUserJwt } from '../helpers/rsaKeys.js';

interface RunningServer {
  url: string;
  baseUrl: string;
  runtime: MarketingRuntime;
  close: () => Promise<void>;
}

const GERENTE_TOOLS = [
  'clientes_en_riesgo',
  'describir_segmento',
  'evaluar_k',
  'productos_relacionados',
  'proponer_campana',
  'riesgo_abandono',
  'segmentar_clientes',
  'segmento_de_cliente',
].sort();

const EXPECTED_STATIC_RESOURCES = [
  'marketing://modelos/abandono',
  'marketing://reglas-asociacion',
  'marketing://segmentacion/actual',
  'marketing://variables',
].sort();

const EXPECTED_PROMPTS = [
  'explicar_segmentacion',
  'plan_de_campanas',
  'plan_de_retencion',
].sort();

function createIntegrationRulesFile(): AssociationRulesFile {
  return {
    version: '2.0.0-int',
    fecha_corte: '2026-11-30',
    reglas: [
      {
        antecedents: [
          {
            producto_id: 2,
            nombre: 'Antigripal Dia y Noche',
            presentacion: 'sobres x 10',
          },
        ],
        consequents: [
          {
            producto_id: 3,
            nombre: 'Panuelos desechables',
            presentacion: 'caja x 100',
          },
        ],
        support: 0.14,
        confidence: 0.68,
        lift: 3.1,
      },
      {
        antecedents: [
          {
            producto_id: 2,
            nombre: 'Antigripal Dia y Noche',
            presentacion: 'sobres x 10',
          },
        ],
        consequents: [
          {
            producto_id: 4,
            nombre: 'Amoxicilina 500mg',
            presentacion: 'caja x 21 capsulas',
          },
        ],
        support: 0.08,
        confidence: 0.52,
        lift: 4.4,
      },
      {
        antecedents: [
          {
            producto_id: 2,
            nombre: 'Antigripal Dia y Noche',
            presentacion: 'sobres x 10',
          },
        ],
        consequents: [
          {
            producto_id: 5,
            nombre: 'Protector Solar SPF50',
            presentacion: 'tubo 120ml',
          },
        ],
        support: 0.06,
        confidence: 0.4,
        lift: 2.9,
      },
      {
        antecedents: [
          {
            producto_id: 2,
            nombre: 'Antigripal Dia y Noche',
            presentacion: 'sobres x 10',
          },
        ],
        consequents: [
          {
            producto_id: 6,
            nombre: 'Alcohol en Gel Solo Cerrada',
            presentacion: 'botella 250ml',
          },
        ],
        support: 0.05,
        confidence: 0.35,
        lift: 2.2,
      },
      {
        antecedents: [
          {
            producto_id: 2,
            nombre: 'Antigripal Dia y Noche',
            presentacion: 'sobres x 10',
          },
          {
            producto_id: 3,
            nombre: 'Panuelos desechables',
            presentacion: 'caja x 100',
          },
        ],
        consequents: [
          {
            producto_id: 1,
            nombre: 'Vitamina C 1000mg',
            presentacion: 'frasco x 30 tabletas',
          },
        ],
        support: 0.09,
        confidence: 0.72,
        lift: 5.0,
      },
    ],
  };
}

function hasNullTypeArray(schema: unknown): boolean {
  if (schema === null || typeof schema !== 'object') {
    return false;
  }
  if (Array.isArray(schema)) {
    return schema.some((item) => hasNullTypeArray(item));
  }
  const record = schema as Record<string, unknown>;
  if (Array.isArray(record.type) && record.type.includes('null')) {
    return true;
  }
  return Object.values(record).some((value) => hasNullTypeArray(value));
}

async function startMarketingServer(config: AppConfig): Promise<RunningServer> {
  const runtime = await bootstrapMarketingRuntime(config);
  const app = createMarketingHttpApp(config, runtime);
  const server = http.createServer(app);

  await new Promise<void>((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve());
  });

  const address = server.address() as AddressInfo;
  const baseUrl = `http://127.0.0.1:${address.port}`;

  return {
    url: `${baseUrl}${config.mcpPath}`,
    baseUrl,
    runtime,
    close: async () => {
      runtime.unsubscribeDbChanges();
      await new Promise<void>((resolve, reject) => {
        server.close((err) => {
          if (err) {
            reject(err);
            return;
          }
          resolve();
        });
      });
    },
  };
}

async function connectMcpClient(url: string, token: string): Promise<{
  client: Client;
  transport: StreamableHTTPClientTransport;
  close: () => Promise<void>;
}> {
  const transport = new StreamableHTTPClientTransport(new URL(url), {
    requestInit: {
      headers: {
        Authorization: `Bearer ${token}`,
      },
    },
  });
  const client = new Client({
    name: 'marketing-mcp-integration-test',
    version: '1.0.0',
  });
  await client.connect(transport);
  return {
    client,
    transport,
    close: async () => {
      await client.close();
    },
  };
}

function parseJsonResource(result: Awaited<ReturnType<Client['readResource']>>): Record<string, unknown> {
  const first = result.contents[0];
  if (!first || !('text' in first)) {
    throw new Error('Se esperaba un contenido de texto JSON en readResource.');
  }
  return JSON.parse(first.text) as Record<string, unknown>;
}

describe('Integracion end-to-end marketing-mcp (Streamable HTTP + SDK oficial)', () => {
  const userKeys = generateTestRsaKeyPair();
  const otherKeys = generateTestRsaKeyPair();
  const serviceKeys = generateTestRsaKeyPair();

  let tempModelsDir: string;
  let emptyModelsDir: string;
  let fakeDb: FakeDbMcpServerHandle;
  let fullServer: RunningServer;
  let degradedServer: RunningServer;

  let gerenteToken: string;
  let clienteToken: string;
  let farmaceuticoToken: string;

  beforeAll(async () => {
    tempModelsDir = mkdtempSync(path.join(tmpdir(), 'marketing-mcp-int-models-'));
    emptyModelsDir = mkdtempSync(path.join(tmpdir(), 'marketing-mcp-int-empty-'));

    writeTestPhase2Artifacts(tempModelsDir, {
      churnVersion: '2.0.0-int',
      rulesVersion: '2.0.0-int',
      fechaCorte: '2026-11-30',
      rulesFile: createIntegrationRulesFile(),
    });

    fakeDb = await startFakeDbMcpServer({
      publicKeyPem: serviceKeys.publicKeyPem,
      expectedIssuer: 'robotin-mcp-marketing',
      expectedKid: 'robotin-mcp-marketing',
      maxRows: 500,
    });

    const baseConfig: AppConfig = {
      host: '127.0.0.1',
      port: 0,
      mcpPath: '/mcp',
      mcpJsonResponse: true,
      allowedOrigins: ['http://localhost:*', 'http://127.0.0.1:*'],
      jwtPublicKeyPem: userKeys.publicKeyPem,
      jwtIssuers: ['robotin-mcp-client'],
      jwtLeewaySeconds: 30,
      serviceJwtPrivateKeyPem: serviceKeys.privateKeyPem,
      serviceJwtKid: 'robotin-mcp-marketing',
      serviceJwtIssuer: 'robotin-mcp-marketing',
      serviceJwtAudience: '',
      serviceJwtTtlSeconds: 300,
      dbMcpUrl: fakeDb.url,
      dbMcpTimeoutMs: 5000,
      dbPageSize: 500,
      modelsDir: tempModelsDir,
    };

    fullServer = await startMarketingServer(baseConfig);
    degradedServer = await startMarketingServer({
      ...baseConfig,
      modelsDir: emptyModelsDir,
    });

    [gerenteToken, clienteToken, farmaceuticoToken] = await Promise.all([
      mintTestUserJwt({
        privateKeyPem: userKeys.privateKeyPem,
        sub: 'gerente-1',
        username: 'gerente.prueba',
        role: 'gerente',
      }),
      mintTestUserJwt({
        privateKeyPem: userKeys.privateKeyPem,
        sub: 'cliente-1',
        username: 'cliente.prueba',
        role: 'cliente',
        clienteId: 1,
      }),
      mintTestUserJwt({
        privateKeyPem: userKeys.privateKeyPem,
        sub: 'farm-1',
        username: 'farm.prueba',
        role: 'farmaceutico',
        sucursalId: 1,
      }),
    ]);
  });

  afterAll(async () => {
    await fullServer.close();
    await degradedServer.close();
    await fakeDb.close();
    rmSync(tempModelsDir, { recursive: true, force: true });
    rmSync(emptyModelsDir, { recursive: true, force: true });
  });

  describe('1. Seguridad HTTP y JWT', () => {
    it('expone GET /health con 200 sin autenticacion', async () => {
      const res = await fetch(`${fullServer.baseUrl}/health`);
      expect(res.status).toBe(200);
      const body = (await res.json()) as Record<string, unknown>;
      expect(body.status).toBe('ok');
    });

    it('rechaza POST /mcp sin token, malformado, expirado, otra llave o issuer distinto con 401', async () => {
      const noToken = await fetch(fullServer.url, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
      });
      expect(noToken.status).toBe(401);
      expect(noToken.headers.get('www-authenticate')).toContain('Bearer');

      const malformed = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Authorization: 'Bearer no-es-un-jwt',
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
      });
      expect(malformed.status).toBe(401);

      const expiredToken = await mintTestUserJwt({
        privateKeyPem: userKeys.privateKeyPem,
        role: 'gerente',
        exp: Math.floor(Date.now() / 1000) - 3600,
      });
      const expired = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Authorization: `Bearer ${expiredToken}`,
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
      });
      expect(expired.status).toBe(401);

      const wrongKeyToken = await mintTestUserJwt({
        privateKeyPem: otherKeys.privateKeyPem,
        role: 'gerente',
      });
      const wrongKey = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Authorization: `Bearer ${wrongKeyToken}`,
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
      });
      expect(wrongKey.status).toBe(401);

      const wrongIssToken = await mintTestUserJwt({
        privateKeyPem: userKeys.privateKeyPem,
        role: 'gerente',
        iss: 'emisor-invalido',
      });
      const wrongIss = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Authorization: `Bearer ${wrongIssToken}`,
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
      });
      expect(wrongIss.status).toBe(401);
    });

    it('valida Origin (403 no permitido, 200 permitido) y rechaza GET/DELETE /mcp con 405', async () => {
      const blocked = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Origin: 'https://attacker.example',
          Authorization: `Bearer ${gerenteToken}`,
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
      });
      expect(blocked.status).toBe(403);

      const allowed = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Accept: 'application/json, text/event-stream',
          Origin: 'http://localhost:6274',
          Authorization: `Bearer ${gerenteToken}`,
        },
        body: JSON.stringify({
          jsonrpc: '2.0',
          id: 1,
          method: 'initialize',
          params: {
            protocolVersion: '2025-03-26',
            capabilities: {},
            clientInfo: { name: 'origin-test', version: '1.0.0' },
          },
        }),
      });
      expect(allowed.status).toBe(200);

      const getRes = await fetch(fullServer.url, {
        method: 'GET',
        headers: { Authorization: `Bearer ${gerenteToken}` },
      });
      expect(getRes.status).toBe(405);

      const delRes = await fetch(fullServer.url, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${gerenteToken}` },
      });
      expect(delRes.status).toBe(405);
    });

    it('devuelve 400 cuando el cuerpo JSON esta malformado', async () => {
      const res = await fetch(fullServer.url, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          Authorization: `Bearer ${gerenteToken}`,
        },
        body: '{json-invalido',
      });
      expect(res.status).toBe(400);
    });
  });

  describe('2. RBAC Capa 2 en descubrimiento y ejecucion', () => {
    it('restringe cliente y farmaceutico exclusivamente a productos_relacionados', async () => {
      for (const token of [clienteToken, farmaceuticoToken]) {
        const { client, close } = await connectMcpClient(fullServer.url, token);
        try {
          const tools = await client.listTools();
          expect(tools.tools.map((t) => t.name)).toEqual(['productos_relacionados']);

          const resources = await client.listResources();
          expect(resources.resources).toEqual([]);

          const templates = await client.listResourceTemplates();
          expect(templates.resourceTemplates).toEqual([]);

          const prompts = await client.listPrompts();
          expect(prompts.prompts).toEqual([]);

          const forbiddenTool = await client.callTool({
            name: 'evaluar_k',
            arguments: { k_min: 2, k_max: 4 },
          });
          expect(forbiddenTool.isError).toBe(true);

          await expect(client.readResource({ uri: 'marketing://variables' })).rejects.toThrow();

          await expect(
            client.getPrompt({ name: 'plan_de_campanas', arguments: { mes: 'Enero 2027' } }),
          ).rejects.toThrow();
        } finally {
          await close();
        }
      }
    });

    it('expone 8 tools (sin type: ["null", ...]), 5 resources y 3 prompts para gerente', async () => {
      const { client, close } = await connectMcpClient(fullServer.url, gerenteToken);
      try {
        const toolsResult = await client.listTools();
        expect(toolsResult.tools.map((t) => t.name).sort()).toEqual(GERENTE_TOOLS);

        for (const tool of toolsResult.tools) {
          expect(hasNullTypeArray(tool.outputSchema)).toBe(false);
        }

        const resourcesResult = await client.listResources();
        expect(resourcesResult.resources.map((r) => r.uri).sort()).toEqual(
          EXPECTED_STATIC_RESOURCES,
        );

        const templatesResult = await client.listResourceTemplates();
        expect(templatesResult.resourceTemplates.map((t) => t.uriTemplate)).toEqual([
          'marketing://segmentos/{id}',
        ]);

        const promptsResult = await client.listPrompts();
        expect(promptsResult.prompts.map((p) => p.name).sort()).toEqual(EXPECTED_PROMPTS);
      } finally {
        await close();
      }
    });
  });

  describe('3. Flujo completo de Gerente e invalidacion por huella', () => {
    it('ejecuta ciclo completo antes/despues de segmentar y detecta mutacion de huella', async () => {
      const { client, close } = await connectMcpClient(fullServer.url, gerenteToken);
      try {
        const beforeSeg = parseJsonResource(
          await client.readResource({ uri: 'marketing://segmentacion/actual' }),
        );
        expect(beforeSeg.activa).toBe(false);

        const descBefore = await client.callTool({
          name: 'describir_segmento',
          arguments: { segmento_id: 1 },
        });
        expect(descBefore.isError).toBe(true);

        const segCliBefore = await client.callTool({
          name: 'segmento_de_cliente',
          arguments: { cliente_id: 1 },
        });
        expect(segCliBefore.isError).toBe(true);

        const campBefore = await client.callTool({
          name: 'proponer_campana',
          arguments: { segmento_id: 1, objetivo: 'fidelizacion' },
        });
        expect(campBefore.isError).toBe(true);

        const riskBefore = await client.callTool({
          name: 'clientes_en_riesgo',
          arguments: { n: 5 },
        });
        expect(riskBefore.isError).not.toBe(true);
        const riskBeforeData = riskBefore.structuredContent as Record<string, unknown>;
        expect(riskBeforeData.segmentacion_activa).toBe(false);

        const evalOk = await client.callTool({
          name: 'evaluar_k',
          arguments: { k_min: 2, k_max: 5 },
        });
        expect(evalOk.isError).not.toBe(true);
        const evalData = evalOk.structuredContent as Record<string, unknown>;
        expect(evalData.k_min).toBe(2);
        expect(evalData.k_max_efectivo).toBe(5);
        expect(evalData.total_clientes_activos).toBe(18);

        const evalInvalid = await client.callTool({
          name: 'evaluar_k',
          arguments: { k_min: 6, k_max: 3 },
        });
        expect(evalInvalid.isError).toBe(true);

        const segRes = await client.callTool({
          name: 'segmentar_clientes',
          arguments: { k: 3 },
        });
        expect(segRes.isError).not.toBe(true);
        const segData = segRes.structuredContent as {
          k: number;
          segmentos: Array<{
            segmento_id: number;
            centroide_original: Record<string, number>;
          }>;
        };
        expect(segData.k).toBe(3);
        expect(segData.segmentos.map((s) => s.segmento_id)).toEqual([1, 2, 3]);
        expect(segData.segmentos[0]!.centroide_original.monto_total).toBeGreaterThanOrEqual(
          segData.segmentos[1]!.centroide_original.monto_total!,
        );
        expect(segData.segmentos[1]!.centroide_original.monto_total).toBeGreaterThanOrEqual(
          segData.segmentos[2]!.centroide_original.monto_total!,
        );

        const afterSeg = parseJsonResource(
          await client.readResource({ uri: 'marketing://segmentacion/actual' }),
        );
        expect(afterSeg.activa).toBe(true);
        expect(afterSeg.k).toBe(3);

        const seg1Resource = parseJsonResource(
          await client.readResource({ uri: 'marketing://segmentos/1' }),
        );
        expect(seg1Resource.segmento).toBeDefined();
        expect(seg1Resource.campana_propuesta).toBeDefined();

        const listedWithSeg = await client.listResources();
        expect(listedWithSeg.resources.some((r) => r.uri === 'marketing://segmentos/1')).toBe(true);

        await expect(
          client.readResource({ uri: 'marketing://segmentos/abc' }),
        ).rejects.toThrow();
        await expect(
          client.readResource({ uri: 'marketing://segmentos/99' }),
        ).rejects.toThrow();

        const desc1 = await client.callTool({
          name: 'describir_segmento',
          arguments: { segmento_id: 1 },
        });
        expect(desc1.isError).not.toBe(true);
        expect((desc1.structuredContent as Record<string, unknown>).segmento_id).toBe(1);

        const descMissing = await client.callTool({
          name: 'describir_segmento',
          arguments: { segmento_id: 99 },
        });
        expect(descMissing.isError).toBe(true);

        const segInvalidK = await client.callTool({
          name: 'segmentar_clientes',
          arguments: { k: 25 },
        });
        expect(segInvalidK.isError).toBe(true);

        const cliActive = await client.callTool({
          name: 'segmento_de_cliente',
          arguments: { cliente_id: 1 },
        });
        expect((cliActive.structuredContent as Record<string, unknown>).status).toBe('asignado');

        const cliNoPurchases = await client.callTool({
          name: 'segmento_de_cliente',
          arguments: { cliente_id: 19 },
        });
        expect((cliNoPurchases.structuredContent as Record<string, unknown>).status).toBe(
          'sin_compras',
        );

        const cliMissing = await client.callTool({
          name: 'segmento_de_cliente',
          arguments: { cliente_id: 9999 },
        });
        expect((cliMissing.structuredContent as Record<string, unknown>).status).toBe(
          'no_encontrado',
        );

        for (const segId of [1, 2, 3]) {
          const campRes = await client.callTool({
            name: 'proponer_campana',
            arguments: { segmento_id: segId, objetivo: 'fidelizacion' },
          });
          expect(campRes.isError).not.toBe(true);
          const campData = campRes.structuredContent as {
            productos: Array<{
              requiere_receta: boolean;
              descuento_sugerido_pct: number;
              margen_pct: number;
            }>;
          };
          for (const prod of campData.productos) {
            if (prod.requiere_receta) {
              expect(prod.descuento_sugerido_pct).toBe(0);
            } else {
              expect(prod.margen_pct).toBeGreaterThan(prod.descuento_sugerido_pct);
            }
          }
        }

        const riskFiltered = await client.callTool({
          name: 'clientes_en_riesgo',
          arguments: { n: 10, segmento_id: 3 },
        });
        expect(riskFiltered.isError).not.toBe(true);
        const riskFilteredData = riskFiltered.structuredContent as Record<string, unknown>;
        expect(riskFilteredData.segmentacion_activa).toBe(true);
        expect(riskFilteredData.segmento_filtrado).toBe(3);

        fakeDb.mutateSalesFingerprint({
          totalVentas: 999,
          maxFechaVenta: '2026-12-05 12:00:00',
          ventasIdentificadas: 900,
        });
        fullServer.runtime.repository.invalidateCache();

        await client.callTool({
          name: 'clientes_en_riesgo',
          arguments: { n: 5 },
        });

        const invalidated = parseJsonResource(
          await client.readResource({ uri: 'marketing://segmentacion/actual' }),
        );
        expect(invalidated.activa).toBe(false);

        await expect(
          client.readResource({ uri: 'marketing://segmentos/1' }),
        ).rejects.toThrow();
      } finally {
        await close();
      }
    });
  });

  describe('4. Modelos Fase 2, Fail-Closed, Resources, Prompts y Modo Degradado', () => {
    it('ejecuta riesgo_abandono para cliente activo, sin_compras y no_encontrado', async () => {
      const { client, close } = await connectMcpClient(fullServer.url, gerenteToken);
      try {
        const active = await client.callTool({
          name: 'riesgo_abandono',
          arguments: { cliente_id: 13 },
        });
        expect(active.isError).not.toBe(true);
        const activeData = active.structuredContent as Record<string, unknown>;
        expect(activeData.status).toBe('ok');
        expect(activeData.modelo_version).toBe('2.0.0-int');
        expect(activeData.fecha_corte).toBe('2026-11-30');
        expect((activeData.top_variables as unknown[]).length).toBeGreaterThan(0);

        const noPurchases = await client.callTool({
          name: 'riesgo_abandono',
          arguments: { cliente_id: 19 },
        });
        expect((noPurchases.structuredContent as Record<string, unknown>).status).toBe(
          'sin_compras',
        );

        const missing = await client.callTool({
          name: 'riesgo_abandono',
          arguments: { cliente_id: 9999 },
        });
        expect((missing.structuredContent as Record<string, unknown>).status).toBe('no_encontrado');
      } finally {
        await close();
      }
    });

    it('aplica politica fail-closed en productos_relacionados para cliente y muestra flags a farmaceutico/gerente', async () => {
      const clienteConn = await connectMcpClient(fullServer.url, clienteToken);
      const farmConn = await connectMcpClient(fullServer.url, farmaceuticoToken);
      const gerenteConn = await connectMcpClient(fullServer.url, gerenteToken);

      try {
        const cliRes = await clienteConn.client.callTool({
          name: 'productos_relacionados',
          arguments: { producto: 'Antigripal', n: 5 },
        });
        expect(cliRes.isError).not.toBe(true);
        const cliData = cliRes.structuredContent as {
          recomendaciones: Array<{
            requiere_receta?: boolean;
            existencias_abiertas?: number;
          }>;
          advertencia?: string;
        };
        expect(cliData.recomendaciones.length).toBeGreaterThan(0);
        for (const item of cliData.recomendaciones) {
          expect(item.requiere_receta).toBe(false);
          expect(item.existencias_abiertas).toBeGreaterThan(0);
        }
        expect(cliData.advertencia?.toLowerCase()).toContain('medicina');

        for (const conn of [farmConn, gerenteConn]) {
          const staffRes = await conn.client.callTool({
            name: 'productos_relacionados',
            arguments: { producto: 'Antigripal', n: 5 },
          });
          expect(staffRes.isError).not.toBe(true);
          const staffData = staffRes.structuredContent as {
            recomendaciones: Array<{
              producto_id: number;
              requiere_receta?: boolean;
              disponible?: boolean;
            }>;
          };
          expect(staffData.recomendaciones.some((r) => r.requiere_receta === true)).toBe(true);
          expect(staffData.recomendaciones.some((r) => r.disponible === false)).toBe(true);
        }

        fakeDb.setFailMode(true);
        fullServer.runtime.repository.invalidateCache();
        try {
          const failClosed = await clienteConn.client.callTool({
            name: 'productos_relacionados',
            arguments: { producto: 'Antigripal', n: 5 },
          });
          expect(failClosed.isError).toBe(true);

          const farmDegraded = await farmConn.client.callTool({
            name: 'productos_relacionados',
            arguments: { producto: 'Antigripal', n: 5 },
          });
          expect(farmDegraded.isError).not.toBe(true);

          const varsFallback = parseJsonResource(
            await gerenteConn.client.readResource({ uri: 'marketing://variables' }),
          );
          expect(varsFallback.incluye_variables_dinamicas).toBe(false);
        } finally {
          fakeDb.setFailMode(false);
          fullServer.runtime.repository.invalidateCache();
        }
      } finally {
        await clienteConn.close();
        await farmConn.close();
        await gerenteConn.close();
      }
    });

    it('lee resources informativos y valida estrictamente los 3 prompts', async () => {
      const { client, close } = await connectMcpClient(fullServer.url, gerenteToken);
      try {
        const vars = parseJsonResource(
          await client.readResource({ uri: 'marketing://variables' }),
        );
        expect(vars.total_variables as number).toBeGreaterThanOrEqual(7);

        const churnMeta = parseJsonResource(
          await client.readResource({ uri: 'marketing://modelos/abandono' }),
        );
        expect(churnMeta.cargado).toBe(true);
        expect(churnMeta.version).toBe('2.0.0-int');

        const rulesMeta = parseJsonResource(
          await client.readResource({ uri: 'marketing://reglas-asociacion' }),
        );
        expect(rulesMeta.cargado).toBe(true);
        expect((rulesMeta.reglas_principales as unknown[]).length).toBeGreaterThan(0);

        const campPrompt = await client.getPrompt({
          name: 'plan_de_campanas',
          arguments: { mes: 'Enero 2027' },
        });
        expect(campPrompt.messages.length).toBe(1);

        await expect(
          client.getPrompt({ name: 'plan_de_campanas', arguments: {} }),
        ).rejects.toThrow();
        await expect(
          client.getPrompt({ name: 'plan_de_campanas', arguments: { mes: '   ' } }),
        ).rejects.toThrow();

        const explainPrompt = await client.getPrompt({
          name: 'explicar_segmentacion',
          arguments: {},
        });
        expect(explainPrompt.messages.length).toBe(1);

        expect(
          (await client.getPrompt({ name: 'plan_de_retencion', arguments: {} })).messages.length,
        ).toBe(1);
        expect(
          (await client.getPrompt({ name: 'plan_de_retencion', arguments: { segmento_id: '' } }))
            .messages.length,
        ).toBe(1);
        expect(
          (await client.getPrompt({ name: 'plan_de_retencion', arguments: { segmento_id: '2' } }))
            .messages.length,
        ).toBe(1);

        await expect(
          client.getPrompt({ name: 'plan_de_retencion', arguments: { segmento_id: 'invalido' } }),
        ).rejects.toThrow();
      } finally {
        await close();
      }
    });

    it('opera en modo degradado Fase 1 cuando MODELS_DIR esta vacio', async () => {
      const { client, close } = await connectMcpClient(degradedServer.url, gerenteToken);
      try {
        const evalRes = await client.callTool({
          name: 'evaluar_k',
          arguments: { k_min: 2, k_max: 4 },
        });
        expect(evalRes.isError).not.toBe(true);

        const segRes = await client.callTool({
          name: 'segmentar_clientes',
          arguments: { k: 3 },
        });
        expect(segRes.isError).not.toBe(true);

        const churnTool = await client.callTool({
          name: 'riesgo_abandono',
          arguments: { cliente_id: 1 },
        });
        expect(churnTool.isError).toBe(true);

        const atRiskTool = await client.callTool({
          name: 'clientes_en_riesgo',
          arguments: { n: 5 },
        });
        expect(atRiskTool.isError).toBe(true);

        const relatedTool = await client.callTool({
          name: 'productos_relacionados',
          arguments: { producto: 'Antigripal', n: 5 },
        });
        expect(relatedTool.isError).toBe(true);

        const churnRes = parseJsonResource(
          await client.readResource({ uri: 'marketing://modelos/abandono' }),
        );
        expect(churnRes.cargado).toBe(false);

        const rulesRes = parseJsonResource(
          await client.readResource({ uri: 'marketing://reglas-asociacion' }),
        );
        expect(rulesRes.cargado).toBe(false);
      } finally {
        await close();
      }
    });
  });
});
