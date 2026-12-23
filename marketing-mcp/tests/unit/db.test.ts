import { generateKeyPairSync, randomUUID } from 'node:crypto';
import { importPKCS8, SignJWT } from 'jose';
import { afterEach, describe, expect, it } from 'vitest';
import type { AuthClaims } from '../../src/auth/types.js';
import { DatabaseMcpError, McpDbClient } from '../../src/db/mcpDbClient.js';
import {
  buildCustomerProfilesPageSql,
  buildFingerprintSql,
  buildProductCatalogSql,
} from '../../src/db/queries.js';
import { DbMarketingRepository } from '../../src/db/repository.js';
import {
  findForbiddenSqlKeyword,
  startFakeDbMcpServer,
  type FakeDbMcpServerHandle,
} from '../helpers/fakeDbMcpServer.js';

function createEphemeralRsaKeys(): { privateKeyPem: string; publicKeyPem: string } {
  const { privateKey, publicKey } = generateKeyPairSync('rsa', {
    modulusLength: 2048,
    publicKeyEncoding: { type: 'spki', format: 'pem' },
    privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  });
  return { privateKeyPem: privateKey, publicKeyPem: publicKey };
}

async function signServiceToken(
  privateKeyPem: string,
  options?: { kid?: string; issuer?: string; role?: string },
): Promise<string> {
  const key = await importPKCS8(privateKeyPem, 'RS256');
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({
    sub: 'svc-marketing',
    username: 'marketing-mcp',
    role: options?.role ?? 'gerente',
    cliente_id: null,
    sucursal_id: null,
    aud: '',
  })
    .setProtectedHeader({
      alg: 'RS256',
      typ: 'JWT',
      kid: options?.kid ?? 'robotin-mcp-marketing',
    })
    .setIssuer(options?.issuer ?? 'robotin-mcp-marketing')
    .setJti(randomUUID())
    .setIssuedAt(now)
    .setNotBefore(now)
    .setExpirationTime(now + 300)
    .sign(key);
}

describe('db/queries sqlguard compatibility', () => {
  it('generates SELECT/WITH statements without forbidden sqlguard keywords', () => {
    const queries = [
      buildFingerprintSql(),
      buildCustomerProfilesPageSql(500, 0),
      buildCustomerProfilesPageSql(5, 10),
      buildProductCatalogSql(500, 0),
    ];

    for (const sql of queries) {
      expect(/^(SELECT|WITH)\b/i.test(sql.trim())).toBe(true);
      expect(sql.includes(';')).toBe(false);
      expect(findForbiddenSqlKeyword(sql)).toBeNull();
    }
  });

  it('rejects invalid limit and offset parameters', () => {
    expect(() => buildCustomerProfilesPageSql(0, 0)).toThrow(RangeError);
    expect(() => buildCustomerProfilesPageSql(10, -1)).toThrow(RangeError);
    expect(() => buildProductCatalogSql(-5, 0)).toThrow(RangeError);
  });
});

describe('McpDbClient and DbMarketingRepository', () => {
  let activeServer: FakeDbMcpServerHandle | null = null;

  afterEach(async () => {
    if (activeServer !== null) {
      await activeServer.close();
      activeServer = null;
    }
  });

  it('authenticates with RS256 kid="robotin-mcp-marketing" and paginates all 19 customers across 4 pages', async () => {
    const keys = createEphemeralRsaKeys();
    activeServer = await startFakeDbMcpServer({
      publicKeyPem: keys.publicKeyPem,
      expectedIssuer: 'robotin-mcp-marketing',
      expectedKid: 'robotin-mcp-marketing',
      maxRows: 5,
    });

    const client = new McpDbClient({
      url: activeServer.url,
      timeoutMs: 5000,
      getServiceToken: () => signServiceToken(keys.privateKeyPem),
    });

    const repo = new DbMarketingRepository({
      client,
      pageSize: 5,
      cacheTtlMs: 60_000,
    });

    const caller: AuthClaims = {
      sub: 'u-1',
      username: 'gerente1',
      role: 'gerente',
      clienteId: null,
      sucursalId: null,
      iss: 'robotin-mcp-client',
      jti: 'j-1',
      exp: Math.floor(Date.now() / 1000) + 600,
      iat: Math.floor(Date.now() / 1000),
    };

    const snapshot = await repo.getCustomerSnapshot(caller);

    expect(snapshot.clientes).toHaveLength(19);
    expect(snapshot.fechaCorte).toBe('2026-11-30');
    // 1 huella + 4 paginas (5 + 5 + 5 + 4 = 19)
    expect(activeServer.getQueryCount()).toBe(5);

    const sinCompras = snapshot.clientes.find((c) => c.clienteId === 19);
    expect(sinCompras).toBeDefined();
    expect(sinCompras?.tieneCompras).toBe(false);
    expect(sinCompras?.frecuenciaCompras).toBe(0);
    expect(sinCompras?.topProductos).toEqual([]);

    const primero = snapshot.clientes.find((c) => c.clienteId === 1);
    expect(primero?.tieneCompras).toBe(true);
    expect(primero?.participacionCategorias['Cuidado Personal']).toBe(0.6);
    expect(primero?.topProductos[0]?.productoId).toBe(1);

    const ids = snapshot.clientes.map((c) => c.clienteId);
    expect(new Set(ids).size).toBe(19);

    // Segunda lectura dentro del TTL debe usar cache
    const cached = await repo.getCustomerSnapshot(caller);
    expect(cached).toBe(snapshot);
    expect(activeServer.getQueryCount()).toBe(5);

    const catalog = await repo.getProductCatalog(caller);
    expect(catalog).toHaveLength(6);
    expect(catalog.find((p) => p.productoId === 1)?.disponible).toBe(true);
    expect(catalog.find((p) => p.productoId === 4)?.requiereReceta).toBe(true);
    expect(catalog.find((p) => p.productoId === 5)?.disponible).toBe(false);
    expect(catalog.find((p) => p.productoId === 6)?.disponible).toBe(false);
  });

  it('invalidates cache and triggers onDatabaseChanged when sales fingerprint mutates', async () => {
    const keys = createEphemeralRsaKeys();
    activeServer = await startFakeDbMcpServer({
      publicKeyPem: keys.publicKeyPem,
      maxRows: 500,
    });

    const client = new McpDbClient({
      url: activeServer.url,
      timeoutMs: 5000,
      getServiceToken: () => signServiceToken(keys.privateKeyPem),
    });

    const repo = new DbMarketingRepository({
      client,
      pageSize: 500,
      cacheTtlMs: 0,
    });

    const events: number[] = [];
    const unsubscribe = repo.onDatabaseChanged((fp) => {
      events.push(fp.totalVentas);
    });

    const first = await repo.getCustomerSnapshot();
    expect(first.fingerprint.totalVentas).toBe(250);
    expect(events).toEqual([]);

    const mutated = activeServer.mutateSalesFingerprint({
      totalVentas: 255,
      maxFechaVenta: '2026-12-01 10:00:00',
      ventasIdentificadas: 215,
    });

    const second = await repo.getCustomerSnapshot();
    expect(second.fingerprint).toEqual(mutated);
    expect(events).toEqual([255]);

    unsubscribe();
    activeServer.mutateSalesFingerprint({ totalVentas: 260 });
    await repo.getCustomerSnapshot();
    expect(events).toEqual([255]);
  });

  it('throws DatabaseMcpError on 401 unauthorized token or server error', async () => {
    const keys = createEphemeralRsaKeys();
    activeServer = await startFakeDbMcpServer({
      publicKeyPem: keys.publicKeyPem,
      expectedKid: 'robotin-mcp-marketing',
    });

    const wrongKidClient = new McpDbClient({
      url: activeServer.url,
      timeoutMs: 5000,
      getServiceToken: () => signServiceToken(keys.privateKeyPem, { kid: 'otro-kid' }),
    });

    await expect(wrongKidClient.consultar(buildFingerprintSql(), 1)).rejects.toThrow(
      DatabaseMcpError,
    );

    const validClient = new McpDbClient({
      url: activeServer.url,
      timeoutMs: 5000,
      getServiceToken: () => signServiceToken(keys.privateKeyPem),
    });

    activeServer.setFailMode(true, 'Fallo simulado de BD');
    await expect(validClient.consultar(buildFingerprintSql(), 1)).rejects.toThrow(
      /Fallo simulado de BD/,
    );
  });

  it('throws DatabaseMcpError when server is unreachable', async () => {
    const keys = createEphemeralRsaKeys();
    const deadServer = await startFakeDbMcpServer({
      publicKeyPem: keys.publicKeyPem,
    });
    const deadUrl = deadServer.url;
    await deadServer.close();

    const client = new McpDbClient({
      url: deadUrl,
      timeoutMs: 2000,
      getServiceToken: () => signServiceToken(keys.privateKeyPem),
    });

    await expect(client.consultar(buildFingerprintSql(), 1)).rejects.toThrow(DatabaseMcpError);
  });
});
