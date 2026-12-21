import { createPrivateKey, randomUUID, type KeyObject } from 'node:crypto';
import { SignJWT } from 'jose';
import type {
  AuthClaims,
  OutboundServiceTokenHeader,
  OutboundServiceTokenPayload,
} from './types.js';

export interface ServiceJwtSignerOptions {
  privateKeyPem: string;
  kid: string;
  issuer: string;
  audience: string;
  ttlSeconds: number;
}

export class ServiceJwtSigner {
  private readonly privateKey: KeyObject;
  private readonly kid: string;
  private readonly issuer: string;
  private readonly audience: string;
  private readonly ttlSeconds: number;

  private constructor(
    privateKey: KeyObject,
    kid: string,
    issuer: string,
    audience: string,
    ttlSeconds: number,
  ) {
    this.privateKey = privateKey;
    this.kid = kid;
    this.issuer = issuer;
    this.audience = audience;
    this.ttlSeconds = ttlSeconds;
  }

  static async fromPem(options: ServiceJwtSignerOptions): Promise<ServiceJwtSigner> {
    const trimmedPem = options.privateKeyPem.trim();
    if (trimmedPem.length === 0) {
      throw new Error('La llave privada PEM de servicio no puede estar vacia.');
    }

    let keyObject: KeyObject;
    try {
      keyObject = createPrivateKey(trimmedPem);
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      throw new Error(`No se pudo cargar la llave privada RSA PEM: ${detail}`);
    }

    if (keyObject.asymmetricKeyType !== 'rsa') {
      throw new Error('La llave privada de servicio debe ser de tipo RSA.');
    }

    return new ServiceJwtSigner(
      keyObject,
      options.kid,
      options.issuer,
      options.audience,
      options.ttlSeconds,
    );
  }

  async signForDatabase(caller?: AuthClaims): Promise<string> {
    const now = Math.floor(Date.now() / 1000);

    const header: OutboundServiceTokenHeader = {
      alg: 'RS256',
      typ: 'JWT',
      kid: this.kid,
    };

    const payload: OutboundServiceTokenPayload = {
      sub: caller?.sub ?? 'svc-marketing',
      username: caller?.username ?? 'svc.marketing',
      role: 'gerente',
      cliente_id: null,
      sucursal_id: null,
      aud: this.audience,
      exp: now + this.ttlSeconds,
      iat: now,
      iss: this.issuer,
      jti: randomUUID(),
      nbf: now,
    };

    return new SignJWT({ ...payload }).setProtectedHeader({ ...header }).sign(this.privateKey);
  }
}
