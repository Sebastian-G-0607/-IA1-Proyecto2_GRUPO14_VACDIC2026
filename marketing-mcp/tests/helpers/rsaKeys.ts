import { createPrivateKey, createPublicKey, generateKeyPairSync, randomUUID } from 'node:crypto';
import { SignJWT } from 'jose';
import type { Role } from '../../src/auth/types.js';

export interface TestRsaKeyPair {
  publicKeyPem: string;
  privateKeyPem: string;
  publicKeyPkcs1Pem: string;
  privateKeyPkcs1Pem: string;
}

export function generateTestRsaKeyPair(): TestRsaKeyPair {
  const { publicKey, privateKey } = generateKeyPairSync('rsa', {
    modulusLength: 2048,
    publicKeyEncoding: { type: 'spki', format: 'pem' },
    privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  });

  const publicKeyPkcs1Pem = createPublicKey(publicKey)
    .export({ type: 'pkcs1', format: 'pem' })
    .toString();
  const privateKeyPkcs1Pem = createPrivateKey(privateKey)
    .export({ type: 'pkcs1', format: 'pem' })
    .toString();

  return {
    publicKeyPem: publicKey,
    privateKeyPem: privateKey,
    publicKeyPkcs1Pem,
    privateKeyPkcs1Pem,
  };
}

export interface MintTestUserJwtOptions {
  privateKeyPem: string;
  sub?: string | null;
  username?: string | null;
  role?: Role | string | null;
  clienteId?: number | string | boolean | null;
  sucursalId?: number | string | boolean | null;
  iss?: string | null;
  jti?: string | null;
  exp?: number | null;
  nbf?: number;
  iat?: number;
  kid?: string;
}

export async function mintTestUserJwt(options: MintTestUserJwtOptions): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  const keyObject = createPrivateKey(options.privateKeyPem);

  const payload: Record<string, unknown> = {};

  if (options.sub !== null) {
    payload.sub = options.sub ?? 'user-1';
  }
  if (options.username !== null) {
    payload.username = options.username ?? 'usuario.prueba';
  }
  if (options.role !== null) {
    payload.role = options.role ?? 'gerente';
  }
  if (options.clienteId !== undefined) {
    payload.cliente_id = options.clienteId;
  }
  if (options.sucursalId !== undefined) {
    payload.sucursal_id = options.sucursalId;
  }
  if (options.iss !== null) {
    payload.iss = options.iss ?? 'robotin-mcp-client';
  }
  if (options.jti !== null) {
    payload.jti = options.jti ?? randomUUID();
  }
  if (options.iat !== undefined) {
    payload.iat = options.iat;
  } else {
    payload.iat = now;
  }
  if (options.nbf !== undefined) {
    payload.nbf = options.nbf;
  }
  if (options.exp !== null) {
    payload.exp = options.exp ?? now + 300;
  }

  return new SignJWT(payload)
    .setProtectedHeader({
      alg: 'RS256',
      typ: 'JWT',
      ...(options.kid ? { kid: options.kid } : {}),
    })
    .sign(keyObject);
}
