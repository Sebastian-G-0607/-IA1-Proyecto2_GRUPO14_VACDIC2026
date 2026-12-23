import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { z } from 'zod';

const DEFAULT_ALLOWED_ORIGINS = 'http://localhost:*,http://127.0.0.1:*,http://[::1]:*';

function parseCsvList(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

const booleanFromEnv = z
  .string()
  .trim()
  .transform((val, ctx) => {
    const lower = val.toLowerCase();
    if (lower === 'true' || lower === '1') {
      return true;
    }
    if (lower === 'false' || lower === '0') {
      return false;
    }
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: `Valor booleano invalido: "${val}". Use true/false o 1/0.`,
    });
    return z.NEVER;
  });

const rawEnvSchema = z.object({
  HOST: z.string().trim().min(1).default('0.0.0.0'),
  PORT: z.coerce.number().int().min(1).max(65535).default(8003),
  MCP_PATH: z
    .string()
    .trim()
    .min(1)
    .refine((p) => p.startsWith('/'), 'MCP_PATH debe iniciar con "/"')
    .default('/mcp'),
  MCP_JSON_RESPONSE: booleanFromEnv.default(true),
  ALLOWED_ORIGINS: z.string().default(DEFAULT_ALLOWED_ORIGINS),
  JWT_PUBLIC_KEY: z.string().optional(),
  JWT_PUBLIC_KEY_PATH: z.string().optional(),
  JWT_ISSUER: z.string().default('robotin-mcp-client'),
  JWT_LEEWAY_SECONDS: z.coerce.number().int().min(0).max(300).default(30),
  SERVICE_JWT_PRIVATE_KEY: z.string().optional(),
  SERVICE_JWT_PRIVATE_KEY_PATH: z.string().optional(),
  SERVICE_JWT_KID: z.string().trim().min(1).default('robotin-mcp-marketing'),
  SERVICE_JWT_ISSUER: z.string().trim().min(1).default('robotin-mcp-marketing'),
  SERVICE_JWT_AUDIENCE: z.string().trim().default(''),
  SERVICE_JWT_TTL_SECONDS: z.coerce.number().int().min(30).max(3600).default(300),
  DB_MCP_URL: z.string().trim().url().default('http://localhost:8004/mcp'),
  DB_MCP_TIMEOUT_MS: z.coerce.number().int().min(500).max(120000).default(10000),
  DB_PAGE_SIZE: z.coerce.number().int().min(1).max(500).default(500),
  MODELS_DIR: z.string().trim().min(1).default('./models'),
});

export interface AppConfig {
  host: string;
  port: number;
  mcpPath: string;
  mcpJsonResponse: boolean;
  allowedOrigins: string[];
  jwtPublicKeyPem: string;
  jwtIssuers: string[];
  jwtLeewaySeconds: number;
  serviceJwtPrivateKeyPem: string;
  serviceJwtKid: string;
  serviceJwtIssuer: string;
  serviceJwtAudience: string;
  serviceJwtTtlSeconds: number;
  dbMcpUrl: string;
  dbMcpTimeoutMs: number;
  dbPageSize: number;
  modelsDir: string;
}

function normalizeInlinePem(raw: string): string {
  return raw.replace(/\\n/g, '\n').trim();
}

function resolvePemKey(
  inlineValue: string | undefined,
  filePath: string | undefined,
  inlineEnvName: string,
  pathEnvName: string,
): string {
  const trimmedInline = inlineValue?.trim() ?? '';
  if (trimmedInline.length > 0) {
    return normalizeInlinePem(trimmedInline);
  }

  const trimmedPath = filePath?.trim() ?? '';
  if (trimmedPath.length === 0) {
    throw new Error(`Debe configurar ${inlineEnvName} o ${pathEnvName}.`);
  }

  const resolvedPath = resolve(trimmedPath);
  let content: string;
  try {
    content = readFileSync(resolvedPath, 'utf8').trim();
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new Error(`No se pudo leer ${pathEnvName} (${resolvedPath}): ${detail}`);
  }

  if (content.length === 0) {
    throw new Error(`El archivo especificado en ${pathEnvName} (${resolvedPath}) esta vacio.`);
  }

  return content;
}

export function loadConfig(rawEnv: NodeJS.ProcessEnv = process.env): AppConfig {
  const parsed = rawEnvSchema.parse(rawEnv);

  const allowedOrigins = parseCsvList(parsed.ALLOWED_ORIGINS);
  if (allowedOrigins.length === 0) {
    throw new Error('ALLOWED_ORIGINS debe contener al menos un origen valido.');
  }

  const jwtIssuers = parseCsvList(parsed.JWT_ISSUER);
  if (jwtIssuers.length === 0) {
    throw new Error('JWT_ISSUER debe contener al menos un emisor valido.');
  }

  const jwtPublicKeyPem = resolvePemKey(
    parsed.JWT_PUBLIC_KEY,
    parsed.JWT_PUBLIC_KEY_PATH,
    'JWT_PUBLIC_KEY',
    'JWT_PUBLIC_KEY_PATH',
  );

  const serviceJwtPrivateKeyPem = resolvePemKey(
    parsed.SERVICE_JWT_PRIVATE_KEY,
    parsed.SERVICE_JWT_PRIVATE_KEY_PATH,
    'SERVICE_JWT_PRIVATE_KEY',
    'SERVICE_JWT_PRIVATE_KEY_PATH',
  );

  return {
    host: parsed.HOST,
    port: parsed.PORT,
    mcpPath: parsed.MCP_PATH,
    mcpJsonResponse: parsed.MCP_JSON_RESPONSE,
    allowedOrigins,
    jwtPublicKeyPem,
    jwtIssuers,
    jwtLeewaySeconds: parsed.JWT_LEEWAY_SECONDS,
    serviceJwtPrivateKeyPem,
    serviceJwtKid: parsed.SERVICE_JWT_KID,
    serviceJwtIssuer: parsed.SERVICE_JWT_ISSUER,
    serviceJwtAudience: parsed.SERVICE_JWT_AUDIENCE,
    serviceJwtTtlSeconds: parsed.SERVICE_JWT_TTL_SECONDS,
    dbMcpUrl: parsed.DB_MCP_URL,
    dbMcpTimeoutMs: parsed.DB_MCP_TIMEOUT_MS,
    dbPageSize: parsed.DB_PAGE_SIZE,
    modelsDir: resolve(parsed.MODELS_DIR),
  };
}
