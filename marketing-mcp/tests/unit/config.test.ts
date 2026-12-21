import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, describe, expect, it } from 'vitest';
import { loadConfig } from '../../src/config/env.js';
import { generateTestRsaKeyPair } from '../helpers/rsaKeys.js';

const keys = generateTestRsaKeyPair();
const tempDirs: string[] = [];

function makeTempDir(): string {
  const dir = mkdtempSync(path.join(tmpdir(), 'marketing-mcp-config-'));
  tempDirs.push(dir);
  return dir;
}

afterAll(() => {
  for (const dir of tempDirs) {
    rmSync(dir, { recursive: true, force: true });
  }
});

describe('loadConfig', () => {
  it('carga valores por defecto con claves PEM en linea (incluyendo \\n escapados)', () => {
    const inlinePublic = keys.publicKeyPem.replace(/\n/g, '\\n');
    const inlinePrivate = keys.privateKeyPem.replace(/\n/g, '\\n');

    const config = loadConfig({
      JWT_PUBLIC_KEY: inlinePublic,
      SERVICE_JWT_PRIVATE_KEY: inlinePrivate,
    });

    expect(config.host).toBe('0.0.0.0');
    expect(config.port).toBe(8003);
    expect(config.mcpPath).toBe('/mcp');
    expect(config.mcpJsonResponse).toBe(true);
    expect(config.allowedOrigins).toEqual([
      'http://localhost:*',
      'http://127.0.0.1:*',
      'http://[::1]:*',
    ]);
    expect(config.jwtIssuers).toEqual(['robotin-mcp-client']);
    expect(config.jwtLeewaySeconds).toBe(30);
    expect(config.serviceJwtKid).toBe('robotin-mcp-marketing');
    expect(config.serviceJwtIssuer).toBe('robotin-mcp-marketing');
    expect(config.serviceJwtAudience).toBe('');
    expect(config.serviceJwtTtlSeconds).toBe(300);
    expect(config.dbMcpUrl).toBe('http://localhost:8004/mcp');
    expect(config.dbMcpTimeoutMs).toBe(10000);
    expect(config.dbPageSize).toBe(500);
    expect(config.jwtPublicKeyPem).toContain('BEGIN PUBLIC KEY');
    expect(config.serviceJwtPrivateKeyPem).toContain('BEGIN PRIVATE KEY');
  });

  it('carga claves PEM desde archivo y parsea booleanos/listas CSV', () => {
    const dir = makeTempDir();
    const pubPath = path.join(dir, 'public.pem');
    const privPath = path.join(dir, 'private.pem');
    writeFileSync(pubPath, keys.publicKeyPem);
    writeFileSync(privPath, keys.privateKeyPem);

    const config = loadConfig({
      HOST: '127.0.0.1',
      PORT: '9003',
      MCP_PATH: '/custom-mcp',
      MCP_JSON_RESPONSE: 'false',
      ALLOWED_ORIGINS: 'http://localhost:6274, https://app.example ',
      JWT_PUBLIC_KEY_PATH: pubPath,
      SERVICE_JWT_PRIVATE_KEY_PATH: privPath,
      JWT_ISSUER: 'issuer-a, issuer-b',
      SERVICE_JWT_AUDIENCE: 'base-datos-mcp',
      DB_PAGE_SIZE: '250',
      MODELS_DIR: dir,
    });

    expect(config.host).toBe('127.0.0.1');
    expect(config.port).toBe(9003);
    expect(config.mcpPath).toBe('/custom-mcp');
    expect(config.mcpJsonResponse).toBe(false);
    expect(config.allowedOrigins).toEqual(['http://localhost:6274', 'https://app.example']);
    expect(config.jwtIssuers).toEqual(['issuer-a', 'issuer-b']);
    expect(config.serviceJwtAudience).toBe('base-datos-mcp');
    expect(config.dbPageSize).toBe(250);
    expect(config.modelsDir).toBe(path.resolve(dir));
  });

  it('acepta "1" y "0" para MCP_JSON_RESPONSE', () => {
    const base = {
      JWT_PUBLIC_KEY: keys.publicKeyPem,
      SERVICE_JWT_PRIVATE_KEY: keys.privateKeyPem,
    };

    expect(loadConfig({ ...base, MCP_JSON_RESPONSE: '1' }).mcpJsonResponse).toBe(true);
    expect(loadConfig({ ...base, MCP_JSON_RESPONSE: '0' }).mcpJsonResponse).toBe(false);
  });

  it('rechaza MCP_JSON_RESPONSE invalido y MCP_PATH sin slash inicial', () => {
    const base = {
      JWT_PUBLIC_KEY: keys.publicKeyPem,
      SERVICE_JWT_PRIVATE_KEY: keys.privateKeyPem,
    };

    expect(() => loadConfig({ ...base, MCP_JSON_RESPONSE: 'talvez' })).toThrow();
    expect(() => loadConfig({ ...base, MCP_PATH: 'mcp' })).toThrow();
  });

  it('rechaza ALLOWED_ORIGINS o JWT_ISSUER vacios', () => {
    const base = {
      JWT_PUBLIC_KEY: keys.publicKeyPem,
      SERVICE_JWT_PRIVATE_KEY: keys.privateKeyPem,
    };

    expect(() => loadConfig({ ...base, ALLOWED_ORIGINS: ' ,  ' })).toThrow(/ALLOWED_ORIGINS/);
    expect(() => loadConfig({ ...base, JWT_ISSUER: '   ' })).toThrow(/JWT_ISSUER/);
  });

  it('rechaza cuando faltan claves PEM o la ruta no existe o esta vacia', () => {
    const dir = makeTempDir();
    const emptyFile = path.join(dir, 'empty.pem');
    writeFileSync(emptyFile, '   \n');

    expect(() =>
      loadConfig({
        SERVICE_JWT_PRIVATE_KEY: keys.privateKeyPem,
      }),
    ).toThrow(/JWT_PUBLIC_KEY/);

    expect(() =>
      loadConfig({
        JWT_PUBLIC_KEY: keys.publicKeyPem,
      }),
    ).toThrow(/SERVICE_JWT_PRIVATE_KEY/);

    expect(() =>
      loadConfig({
        JWT_PUBLIC_KEY_PATH: path.join(dir, 'missing.pem'),
        SERVICE_JWT_PRIVATE_KEY: keys.privateKeyPem,
      }),
    ).toThrow(/No se pudo leer JWT_PUBLIC_KEY_PATH/);

    expect(() =>
      loadConfig({
        JWT_PUBLIC_KEY_PATH: emptyFile,
        SERVICE_JWT_PRIVATE_KEY: keys.privateKeyPem,
      }),
    ).toThrow(/esta vacio/);
  });
});
