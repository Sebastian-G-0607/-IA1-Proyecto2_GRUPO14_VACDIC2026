import type { NextFunction, Request, RequestHandler, Response } from 'express';
import type { AuthClaims } from './types.js';
import { AuthError, isOriginAllowed, type JwtVerifier } from './verifier.js';

export interface AuthMiddlewareOptions {
  verifier: JwtVerifier;
  allowedOrigins: readonly string[];
  healthPath?: string;
  serviceName?: string;
}

export function createAuthMiddleware(options: AuthMiddlewareOptions): RequestHandler {
  const healthPath = options.healthPath ?? '/health';
  const serviceName = options.serviceName ?? 'marketing-mcp';

  return (req: Request, res: Response, next: NextFunction): void => {
    if (req.method === 'GET' && req.path === healthPath) {
      res.status(200).json({ status: 'ok', service: serviceName });
      return;
    }

    const originHeader = req.headers.origin;
    const origin = typeof originHeader === 'string' ? originHeader : undefined;
    if (!isOriginAllowed(origin, options.allowedOrigins)) {
      res.status(403).json({ error: 'Origen no permitido.' });
      return;
    }

    const authHeader = req.headers.authorization;
    const authorization = typeof authHeader === 'string' ? authHeader : undefined;

    options.verifier
      .verifyBearerHeader(authorization)
      .then((claims) => {
        res.locals.authClaims = claims;
        next();
      })
      .catch((err: unknown) => {
        if (err instanceof AuthError) {
          if (err.wwwAuthenticate) {
            res.setHeader('WWW-Authenticate', err.wwwAuthenticate);
          }
          res.status(err.statusCode).json({ error: err.message });
          return;
        }
        res.setHeader('WWW-Authenticate', 'Bearer error="invalid_token"');
        res.status(401).json({ error: 'Token JWT invalido.' });
      });
  };
}

export function getRequestClaims(res: Response): AuthClaims {
  const claims = res.locals.authClaims as AuthClaims | undefined;
  if (!claims) {
    throw new AuthError(401, 'No existen claims de autenticacion en la peticion.', 'Bearer');
  }
  return claims;
}
