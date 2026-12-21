import { readFileSync } from 'node:fs';
import type { z } from 'zod';
import type { DbFingerprint } from './types.js';

export const ISO_DATE_REGEX = /^\d{4}-\d{2}-\d{2}$/;

export function roundTo(value: number, decimals: number): number {
  const factor = 10 ** decimals;
  return Math.round(value * factor) / factor;
}

export function fingerprintsEqual(a: DbFingerprint, b: DbFingerprint): boolean {
  return (
    a.totalVentas === b.totalVentas &&
    a.maxFechaVenta === b.maxFechaVenta &&
    a.ventasIdentificadas === b.ventasIdentificadas
  );
}

export function readValidatedJsonFile<T>(
  filePath: string,
  schema: z.ZodType<T>,
  artifactLabel: string,
  createError: (message: string) => Error,
): T {
  let rawJson: unknown;
  try {
    rawJson = JSON.parse(readFileSync(filePath, 'utf-8'));
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    throw createError(`Error al leer JSON de ${filePath}: ${detail}`);
  }

  const parsed = schema.safeParse(rawJson);
  if (!parsed.success) {
    const issues = parsed.error.issues
      .map((issue) => `${issue.path.join('.') || 'root'}: ${issue.message}`)
      .join('; ');
    throw createError(`Esquema invalido en ${artifactLabel}: ${issues}`);
  }

  return parsed.data;
}
