import { createPublicKey } from 'node:crypto';
import type { NextFunction, Request, Response } from 'express';
import { decodeProtectedHeader, jwtVerify } from 'jose';
import { describe, expect, it, vi } from 'vitest';
import { createAuthMiddleware, getRequestClaims } from '../../src/auth/middleware.js';
import { ServiceJwtSigner } from '../../src/auth/signer.js';
import { AuthError, isOriginAllowed, JwtVerifier } from '../../src/auth/verifier.js';
import { generateTestRsaKeyPair, mintTestUserJwt } from '../helpers/rsaKeys.js';

const DEFAULT_ORIGINS = ['http://localhost:*', 'http://127.0.0.1:*', 'https://app.farmacia.local'];
const ISSUER = 'robotin-mcp-client';
const SERVICE_ISSUER = 'robotin-mcp-marketing';
const SERVICE_KID = 'robotin-mcp-marketing';

interface MockResponse {
  statusCode: number;
  headers: Record<string, string>;
  body: unknown;
  locals: Record<string, unknown>;
  status: (code: number) => MockResponse;
  json: (payload: unknown) => MockResponse;
  setHeader: (name: string, value: string) => void;
}

function createMockResponse(): MockResponse {
  const res: MockResponse = {
    statusCode: 200,
    headers: {},
    body: undefined,
    locals: {},
    status(code: number) {
      this.statusCode = code;
      return this;
    },
    json(payload: unknown) {
      this.body = payload;
      return this;
    },
    setHeader(name: string, value: string) {
      this.headers[name.toLowerCase()] = value;
    },
  };
  return res;
}

function createMockRequest(options: {
  method?: string;
  path?: string;
  headers?: Record<string, string>;
}): Request {
  return {
    method: options.method ?? 'POST',
    path: options.path ?? '/mcp',
    headers: options.headers ?? {},
  } as unknown as Request;
}

async function invokeMiddleware(
  middleware: ReturnType<typeof createAuthMiddleware>,
  req: Request,
): Promise<{ res: MockResponse; nextCalled: boolean }> {
  const res = createMockResponse();
  let nextCalled = false;

  await new Promise<void>((resolve) => {
    const originalJson = res.json.bind(res);
    res.json = (payload: unknown) => {
      originalJson(payload);
      resolve();
      return res;
    };

    const next: NextFunction = () => {
      nextCalled = true;
      resolve();
    };

    middleware(req, res as unknown as Response, next);
  });

  return { res, nextCalled };
}

describe('isOriginAllowed', () => {
  it('permite origin ausente o vacio para clientes backend', () => {
    expect(isOriginAllowed(undefined, DEFAULT_ORIGINS)).toBe(true);
    expect(isOriginAllowed('', DEFAULT_ORIGINS)).toBe(true);
    expect(isOriginAllowed('   ', DEFAULT_ORIGINS)).toBe(true);
  });

  it('soporta coincidencia exacta, comodin global y comodin de puerto', () => {
    expect(isOriginAllowed('https://app.farmacia.local', DEFAULT_ORIGINS)).toBe(true);
    expect(isOriginAllowed('http://localhost', DEFAULT_ORIGINS)).toBe(true);
    expect(isOriginAllowed('http://localhost:6274', DEFAULT_ORIGINS)).toBe(true);
    expect(isOriginAllowed('http://127.0.0.1:8003', DEFAULT_ORIGINS)).toBe(true);
    expect(isOriginAllowed('https://cualquiera.ejemplo', ['*'])).toBe(true);
  });

  it('rechaza origenes no autorizados o puertos invalidos', () => {
    expect(isOriginAllowed('https://evil.example', DEFAULT_ORIGINS)).toBe(false);
    expect(isOriginAllowed('http://localhost.evil.com', DEFAULT_ORIGINS)).toBe(false);
    expect(isOriginAllowed('http://localhost:abc', DEFAULT_ORIGINS)).toBe(false);
    expect(isOriginAllowed('http://localhost:8000/extra', DEFAULT_ORIGINS)).toBe(false);
  });
});

describe('JwtVerifier', () => {
  const keys = generateTestRsaKeyPair();
  const otherKeys = generateTestRsaKeyPair();

  it('valida tokens RS256 para los tres roles usando SPKI y PKCS#1', async () => {
    const verifierSpki = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });
    const verifierPkcs1 = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPkcs1Pem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });

    const cases = [
      { role: 'cliente', clienteId: 12, sucursalId: null },
      { role: 'FARMACEUTICO', clienteId: null, sucursalId: '3' },
      { role: 'gerente', clienteId: null, sucursalId: 1 },
    ] as const;

    for (const item of cases) {
      const token = await mintTestUserJwt({
        privateKeyPem: keys.privateKeyPem,
        sub: `sub-${item.role}`,
        username: `usr-${item.role}`,
        role: item.role,
        clienteId: item.clienteId,
        sucursalId: item.sucursalId,
      });

      const claimsSpki = await verifierSpki.verifyBearerHeader(`Bearer ${token}`);
      const claimsPkcs1 = await verifierPkcs1.verifyToken(token);

      expect(claimsSpki.role).toBe(item.role.toLowerCase());
      expect(claimsSpki.sub).toBe(`sub-${item.role}`);
      expect(claimsSpki.username).toBe(`usr-${item.role}`);
      expect(claimsSpki.iss).toBe(ISSUER);
      expect(claimsPkcs1.role).toBe(item.role.toLowerCase());
    }

    const clienteClaims = await verifierSpki.verifyToken(
      await mintTestUserJwt({
        privateKeyPem: keys.privateKeyPem,
        sub: 'u-99',
        username: null,
        role: 'cliente',
        clienteId: 42,
      }),
    );
    expect(clienteClaims.username).toBe('u-99');
    expect(clienteClaims.clienteId).toBe(42);
    expect(clienteClaims.sucursalId).toBeNull();
  });

  it('rechaza encabezado faltante o sin esquema Bearer con WWW-Authenticate', async () => {
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });

    await expect(verifier.verifyBearerHeader(undefined)).rejects.toMatchObject({
      name: 'AuthError',
      statusCode: 401,
      wwwAuthenticate: 'Bearer',
    });

    await expect(verifier.verifyBearerHeader('Basic abc123')).rejects.toMatchObject({
      name: 'AuthError',
      statusCode: 401,
      wwwAuthenticate: 'Bearer',
    });
  });

  it('rechaza tokens expirados, nbf futuro, issuer incorrecto o llave distinta', async () => {
    const now = Math.floor(Date.now() / 1000);
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });

    const expired = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      exp: now - 120,
    });
    const futureNbf = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      nbf: now + 120,
    });
    const wrongIssuer = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      iss: 'otro-emisor',
    });
    const wrongKey = await mintTestUserJwt({
      privateKeyPem: otherKeys.privateKeyPem,
    });
    const noExp = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      exp: null,
    });

    for (const badToken of [expired, futureNbf, wrongIssuer, wrongKey, noExp]) {
      await expect(verifier.verifyToken(badToken)).rejects.toMatchObject({
        name: 'AuthError',
        statusCode: 401,
        wwwAuthenticate: 'Bearer error="invalid_token"',
      });
    }
  });

  it('rechaza rol invalido, sub ausente y cliente_id mal tipado', async () => {
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });

    const invalidRole = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      role: 'admin',
    });
    const missingSub = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      sub: null,
    });
    const boolClienteId = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      clienteId: true,
    });
    const nonIntClienteId = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      clienteId: '12.5',
    });

    for (const badToken of [invalidRole, missingSub, boolClienteId, nonIntClienteId]) {
      await expect(verifier.verifyToken(badToken)).rejects.toBeInstanceOf(AuthError);
    }
  });

  it('rechaza llave publica vacia o invalida', async () => {
    await expect(
      JwtVerifier.fromPem({ publicKeyPem: '   ', issuers: [ISSUER], leewaySeconds: 30 }),
    ).rejects.toThrow();

    await expect(
      JwtVerifier.fromPem({ publicKeyPem: 'not-a-pem', issuers: [ISSUER], leewaySeconds: 30 }),
    ).rejects.toThrow();
  });
});

describe('ServiceJwtSigner', () => {
  const keys = generateTestRsaKeyPair();

  it('emite JWT RS256 valido con header kid y payload de servicio desde PKCS#8 y PKCS#1', async () => {
    const uuidV4Regex =
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

    for (const privateKeyPem of [keys.privateKeyPem, keys.privateKeyPkcs1Pem]) {
      const signer = await ServiceJwtSigner.fromPem({
        privateKeyPem,
        kid: SERVICE_KID,
        issuer: SERVICE_ISSUER,
        audience: '',
        ttlSeconds: 300,
      });

      const token = await signer.signForDatabase();
      const header = decodeProtectedHeader(token);
      expect(header).toEqual({
        alg: 'RS256',
        typ: 'JWT',
        kid: 'robotin-mcp-marketing',
      });

      const { payload } = await jwtVerify(token, createPublicKey(keys.publicKeyPem), {
        algorithms: ['RS256'],
        issuer: SERVICE_ISSUER,
      });

      expect(payload.sub).toBe('svc-marketing');
      expect(payload.username).toBe('svc.marketing');
      expect(payload.role).toBe('gerente');
      expect(payload.cliente_id).toBeNull();
      expect(payload.sucursal_id).toBeNull();
      expect(payload.aud).toBe('');
      expect(payload.iss).toBe(SERVICE_ISSUER);
      expect(typeof payload.jti).toBe('string');
      expect(payload.jti).toMatch(uuidV4Regex);
      expect(typeof payload.iat).toBe('number');
      expect(payload.nbf).toBe(payload.iat);
      expect((payload.exp ?? 0) - (payload.iat ?? 0)).toBe(300);
    }
  });

  it('propaga sub y username del caller manteniendo privilegio de servicio gerente', async () => {
    const signer = await ServiceJwtSigner.fromPem({
      privateKeyPem: keys.privateKeyPem,
      kid: SERVICE_KID,
      issuer: SERVICE_ISSUER,
      audience: '',
      ttlSeconds: 180,
    });

    const token = await signer.signForDatabase({
      sub: 'cliente-77',
      username: 'maria.lopez',
      role: 'cliente',
      clienteId: 77,
      sucursalId: null,
      iss: ISSUER,
      jti: 'jti-orig',
      exp: Math.floor(Date.now() / 1000) + 300,
      iat: Math.floor(Date.now() / 1000),
    });

    const { payload } = await jwtVerify(token, createPublicKey(keys.publicKeyPem), {
      algorithms: ['RS256'],
    });
    expect(payload.sub).toBe('cliente-77');
    expect(payload.username).toBe('maria.lopez');
    expect(payload.role).toBe('gerente');
    expect(payload.cliente_id).toBeNull();
    expect(payload.sucursal_id).toBeNull();
    expect((payload.exp ?? 0) - (payload.iat ?? 0)).toBe(180);
  });
});

describe('createAuthMiddleware y getRequestClaims', () => {
  const keys = generateTestRsaKeyPair();

  it('responde 200 en GET /health sin autenticacion', async () => {
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });
    const middleware = createAuthMiddleware({
      verifier,
      allowedOrigins: DEFAULT_ORIGINS,
    });

    const { res, nextCalled } = await invokeMiddleware(
      middleware,
      createMockRequest({ method: 'GET', path: '/health' }),
    );
    expect(nextCalled).toBe(false);
    expect(res.statusCode).toBe(200);
    expect(res.body).toEqual({ status: 'ok', service: 'marketing-mcp' });
  });

  it('responde 403 cuando Origin no esta permitido', async () => {
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });
    const middleware = createAuthMiddleware({
      verifier,
      allowedOrigins: DEFAULT_ORIGINS,
    });

    const { res, nextCalled } = await invokeMiddleware(
      middleware,
      createMockRequest({ headers: { origin: 'https://sitio-no-autorizado.com' } }),
    );
    expect(nextCalled).toBe(false);
    expect(res.statusCode).toBe(403);
  });

  it('responde 401 con WWW-Authenticate cuando falta Authorization o el token es invalido', async () => {
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });
    const middleware = createAuthMiddleware({
      verifier,
      allowedOrigins: DEFAULT_ORIGINS,
    });

    const missingAuth = await invokeMiddleware(middleware, createMockRequest({}));
    expect(missingAuth.nextCalled).toBe(false);
    expect(missingAuth.res.statusCode).toBe(401);
    expect(missingAuth.res.headers['www-authenticate']).toBe('Bearer');

    const invalidAuth = await invokeMiddleware(
      middleware,
      createMockRequest({ headers: { authorization: 'Bearer token.invalido.aqui' } }),
    );
    expect(invalidAuth.nextCalled).toBe(false);
    expect(invalidAuth.res.statusCode).toBe(401);
    expect(invalidAuth.res.headers['www-authenticate']).toBe('Bearer error="invalid_token"');
  });

  it('inyecta AuthClaims y permite recuperarlos con getRequestClaims', async () => {
    const verifier = await JwtVerifier.fromPem({
      publicKeyPem: keys.publicKeyPem,
      issuers: [ISSUER],
      leewaySeconds: 30,
    });
    const middleware = createAuthMiddleware({
      verifier,
      allowedOrigins: DEFAULT_ORIGINS,
    });

    const token = await mintTestUserJwt({
      privateKeyPem: keys.privateKeyPem,
      sub: 'gerente-1',
      username: 'ana.gerente',
      role: 'gerente',
      sucursalId: 2,
    });

    const { res, nextCalled } = await invokeMiddleware(
      middleware,
      createMockRequest({
        headers: {
          origin: 'http://localhost:6274',
          authorization: `Bearer ${token}`,
        },
      }),
    );

    expect(nextCalled).toBe(true);
    const claims = getRequestClaims(res as unknown as Response);
    expect(claims.sub).toBe('gerente-1');
    expect(claims.username).toBe('ana.gerente');
    expect(claims.role).toBe('gerente');
    expect(claims.sucursalId).toBe(2);

    const emptyRes = createMockResponse();
    expect(() => getRequestClaims(emptyRes as unknown as Response)).toThrow(AuthError);
    vi.restoreAllMocks();
  });
});
