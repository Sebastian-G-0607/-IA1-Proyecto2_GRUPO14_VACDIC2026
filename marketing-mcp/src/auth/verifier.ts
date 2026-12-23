import { createPublicKey, type KeyObject } from 'node:crypto';
import { jwtVerify, type JWTPayload } from 'jose';
import { VALID_ROLES, type AuthClaims, type Role } from './types.js';

export class AuthError extends Error {
  readonly statusCode: 401 | 403;
  readonly wwwAuthenticate?: string;

  constructor(statusCode: 401 | 403, message: string, wwwAuthenticate?: string) {
    super(message);
    this.name = 'AuthError';
    this.statusCode = statusCode;
    this.wwwAuthenticate = wwwAuthenticate;
  }
}

export function isOriginAllowed(
  origin: string | undefined,
  allowedOrigins: readonly string[],
): boolean {
  if (origin === undefined) {
    return true;
  }

  const trimmedOrigin = origin.trim();
  if (trimmedOrigin.length === 0) {
    return true;
  }

  for (const rawPattern of allowedOrigins) {
    const pattern = rawPattern.trim();
    if (pattern.length === 0) {
      continue;
    }
    if (pattern === '*' || pattern === trimmedOrigin) {
      return true;
    }
    if (pattern.endsWith(':*')) {
      const prefix = pattern.slice(0, -2);
      if (trimmedOrigin === prefix) {
        return true;
      }
      if (trimmedOrigin.startsWith(`${prefix}:`)) {
        const portPart = trimmedOrigin.slice(prefix.length + 1);
        if (/^\d+$/.test(portPart)) {
          return true;
        }
      }
    }
  }

  return false;
}

function parseRole(raw: unknown): Role {
  if (typeof raw !== 'string') {
    throw new AuthError(401, 'El claim role es obligatorio.', 'Bearer error="invalid_token"');
  }
  const normalized = raw.trim().toLowerCase();
  if ((VALID_ROLES as readonly string[]).includes(normalized)) {
    return normalized as Role;
  }
  throw new AuthError(401, 'El claim role no es valido.', 'Bearer error="invalid_token"');
}

function parseNullableIntClaim(raw: unknown, claimName: string): number | null {
  if (raw === undefined || raw === null) {
    return null;
  }
  if (typeof raw === 'number') {
    if (!Number.isSafeInteger(raw)) {
      throw new AuthError(
        401,
        `El claim ${claimName} debe ser un entero valido.`,
        'Bearer error="invalid_token"',
      );
    }
    return raw;
  }
  if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (trimmed.length === 0) {
      return null;
    }
    if (!/^-?\d+$/.test(trimmed)) {
      throw new AuthError(
        401,
        `El claim ${claimName} debe ser un entero valido.`,
        'Bearer error="invalid_token"',
      );
    }
    const parsed = Number(trimmed);
    if (!Number.isSafeInteger(parsed)) {
      throw new AuthError(
        401,
        `El claim ${claimName} esta fuera del rango entero seguro.`,
        'Bearer error="invalid_token"',
      );
    }
    return parsed;
  }
  throw new AuthError(
    401,
    `El claim ${claimName} tiene un tipo no soportado.`,
    'Bearer error="invalid_token"',
  );
}

function extractClaims(payload: JWTPayload): AuthClaims {
  if (typeof payload.exp !== 'number' || !Number.isFinite(payload.exp)) {
    throw new AuthError(401, 'El token no contiene claim exp valido.', 'Bearer error="invalid_token"');
  }

  const sub = typeof payload.sub === 'string' ? payload.sub.trim() : '';
  if (sub.length === 0) {
    throw new AuthError(401, 'El token no contiene claim sub valido.', 'Bearer error="invalid_token"');
  }

  const role = parseRole(payload.role);
  const rawUsername = typeof payload.username === 'string' ? payload.username.trim() : '';
  const username = rawUsername.length > 0 ? rawUsername : sub;
  const clienteId = parseNullableIntClaim(payload.cliente_id, 'cliente_id');
  const sucursalId = parseNullableIntClaim(payload.sucursal_id, 'sucursal_id');
  const iss = typeof payload.iss === 'string' && payload.iss.length > 0 ? payload.iss : null;
  const jti = typeof payload.jti === 'string' && payload.jti.length > 0 ? payload.jti : null;
  const iat = typeof payload.iat === 'number' && Number.isFinite(payload.iat) ? payload.iat : null;

  return {
    sub,
    username,
    role,
    clienteId,
    sucursalId,
    iss,
    jti,
    exp: payload.exp,
    iat,
  };
}

export interface JwtVerifierOptions {
  publicKeyPem: string;
  issuers: readonly string[];
  leewaySeconds: number;
}

export class JwtVerifier {
  private readonly publicKey: KeyObject;
  private readonly issuers: readonly string[];
  private readonly leewaySeconds: number;

  private constructor(
    publicKey: KeyObject,
    issuers: readonly string[],
    leewaySeconds: number,
  ) {
    this.publicKey = publicKey;
    this.issuers = issuers;
    this.leewaySeconds = leewaySeconds;
  }

  static async fromPem(options: JwtVerifierOptions): Promise<JwtVerifier> {
    const trimmedPem = options.publicKeyPem.trim();
    if (trimmedPem.length === 0) {
      throw new Error('La llave publica PEM no puede estar vacia.');
    }

    let keyObject: KeyObject;
    try {
      keyObject = createPublicKey(trimmedPem);
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      throw new Error(`No se pudo cargar la llave publica RSA PEM: ${detail}`);
    }

    if (keyObject.asymmetricKeyType !== 'rsa') {
      throw new Error('La llave publica debe ser de tipo RSA.');
    }

    const issuers = options.issuers.map((item) => item.trim()).filter((item) => item.length > 0);
    return new JwtVerifier(keyObject, issuers, options.leewaySeconds);
  }

  async verifyBearerHeader(authorizationHeader: string | undefined): Promise<AuthClaims> {
    if (authorizationHeader === undefined) {
      throw new AuthError(401, 'Falta el encabezado Authorization.', 'Bearer');
    }

    const match = authorizationHeader.trim().match(/^Bearer\s+(\S+)$/i);
    const token = match?.[1];
    if (!token) {
      throw new AuthError(
        401,
        'El encabezado Authorization debe usar el esquema Bearer.',
        'Bearer',
      );
    }

    return this.verifyToken(token);
  }

  async verifyToken(token: string): Promise<AuthClaims> {
    const trimmedToken = token.trim();
    if (trimmedToken.length === 0) {
      throw new AuthError(401, 'El token JWT esta vacio.', 'Bearer error="invalid_token"');
    }

    let payload: JWTPayload;
    try {
      const result = await jwtVerify(trimmedToken, this.publicKey, {
        algorithms: ['RS256'],
        clockTolerance: this.leewaySeconds,
        ...(this.issuers.length > 0 ? { issuer: [...this.issuers] } : {}),
      });
      payload = result.payload;
    } catch {
      throw new AuthError(401, 'Token JWT invalido o expirado.', 'Bearer error="invalid_token"');
    }

    return extractClaims(payload);
  }
}
