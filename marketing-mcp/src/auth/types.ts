export type Role = 'cliente' | 'farmaceutico' | 'gerente';

export const VALID_ROLES: readonly Role[] = ['cliente', 'farmaceutico', 'gerente'] as const;

export interface AuthClaims {
  sub: string;
  username: string;
  role: Role;
  clienteId: number | null;
  sucursalId: number | null;
  iss: string | null;
  jti: string | null;
  exp: number;
  iat: number | null;
}

export interface OutboundServiceTokenHeader {
  alg: 'RS256';
  typ: 'JWT';
  kid: string;
}

export interface OutboundServiceTokenPayload {
  sub: string;
  username: string;
  role: Role;
  cliente_id: number | null;
  sucursal_id: number | null;
  aud: string;
  exp: number;
  iat: number;
  iss: string;
  jti: string;
  nbf: number;
}
