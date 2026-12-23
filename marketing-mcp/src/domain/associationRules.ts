import { existsSync } from 'node:fs';
import path from 'node:path';
import { z } from 'zod';
import type { Role } from '../auth/types.js';
import { ModelNotLoadedError, ModelValidationError } from './churnModel.js';
import type {
  AssociationRule,
  AssociationRulesFile,
  AssociationRulesMetadata,
  ProductCatalogItem,
  RelatedProductItem,
  RelatedProductsOutput,
  RuleProductRef,
} from './types.js';
import { ISO_DATE_REGEX, readValidatedJsonFile } from './utils.js';

const CLIENT_COMMERCIAL_WARNING =
  'Recomendacion comercial basada en compras frecuentes; no sustituye la evaluacion clinica ni la orientacion de la tarjeta de Medicina.';

const ruleProductRefSchema = z.object({
  producto_id: z.number().int().positive(),
  nombre: z.string().trim().min(1),
  presentacion: z.string(),
});

const associationRuleSchema = z
  .object({
    antecedents: z.array(ruleProductRefSchema).min(1),
    consequents: z.array(ruleProductRefSchema).min(1),
    support: z
      .number()
      .finite()
      .refine((v) => v > 0 && v <= 1, { message: 'support debe estar en (0, 1]' }),
    confidence: z
      .number()
      .finite()
      .refine((v) => v > 0 && v <= 1, { message: 'confidence debe estar en (0, 1]' }),
    lift: z
      .number()
      .finite()
      .refine((v) => v > 0, { message: 'lift debe ser mayor que 0' }),
  })
  .superRefine((rule, ctx) => {
    const antecedentIds = new Set(rule.antecedents.map((item) => item.producto_id));
    for (const consequent of rule.consequents) {
      if (antecedentIds.has(consequent.producto_id)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `Producto ${consequent.producto_id} aparece simultaneamente en antecedents y consequents`,
          path: ['consequents'],
        });
      }
    }
  });

const associationRulesFileSchema = z.object({
  version: z.string().trim().min(1),
  fecha_corte: z.string().regex(ISO_DATE_REGEX, 'fecha_corte debe tener formato YYYY-MM-DD'),
  reglas: z.array(associationRuleSchema),
});

const associationRulesMetadataSchema = z.object({
  version: z.string().trim().min(1),
  fecha_corte: z.string().regex(ISO_DATE_REGEX, 'fecha_corte debe tener formato YYYY-MM-DD'),
  algoritmo: z.string().trim().min(1),
  total_transacciones: z.number().int().nonnegative(),
  total_reglas: z.number().int().nonnegative(),
  parametros: z.object({
    min_support: z
      .number()
      .finite()
      .refine((v) => v > 0 && v <= 1, { message: 'min_support debe estar en (0, 1]' }),
    min_confidence: z
      .number()
      .finite()
      .refine((v) => v > 0 && v <= 1, { message: 'min_confidence debe estar en (0, 1]' }),
    min_lift: z
      .number()
      .finite()
      .refine((v) => v > 0, { message: 'min_lift debe ser mayor que 0' }),
  }),
});

export function normalizeSearchText(text: string): string {
  return text
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLowerCase()
    .trim()
    .replace(/\s+/g, ' ');
}

function compareRulesDesc(a: AssociationRule, b: AssociationRule): number {
  if (b.lift !== a.lift) {
    return b.lift - a.lift;
  }
  if (b.confidence !== a.confidence) {
    return b.confidence - a.confidence;
  }
  return b.support - a.support;
}

export interface RelatedProductsParams {
  producto: string;
  n?: number;
  role: Role;
  catalog: readonly ProductCatalogItem[] | null;
}

interface CandidateRecommendation {
  consequent: RuleProductRef;
  support: number;
  confidence: number;
  lift: number;
  nivelRegla: 1 | 2;
  antecedentesRegla: string[];
}

export class AssociationRulesService {
  private readonly rulesFile: AssociationRulesFile | null;
  private readonly metadata: AssociationRulesMetadata | null;
  private readonly indexedProducts: RuleProductRef[];

  private constructor(
    rulesFile: AssociationRulesFile | null,
    metadata: AssociationRulesMetadata | null
  ) {
    this.rulesFile = rulesFile;
    this.metadata = metadata;

    const productMap = new Map<number, RuleProductRef>();
    if (rulesFile !== null) {
      for (const rule of rulesFile.reglas) {
        for (const item of rule.antecedents) {
          if (!productMap.has(item.producto_id)) {
            productMap.set(item.producto_id, item);
          }
        }
        for (const item of rule.consequents) {
          if (!productMap.has(item.producto_id)) {
            productMap.set(item.producto_id, item);
          }
        }
      }
    }
    this.indexedProducts = Array.from(productMap.values());
  }

  static loadFromDir(modelsDir: string): AssociationRulesService {
    const rulesDir = path.join(modelsDir, 'reglas');
    const rulesPath = path.join(rulesDir, 'rules.json');
    const metricsPath = path.join(rulesDir, 'metrics.json');

    const hasRules = existsSync(rulesPath);
    const hasMetrics = existsSync(metricsPath);

    if (!hasRules && !hasMetrics) {
      return new AssociationRulesService(null, null);
    }

    if (!hasRules || !hasMetrics) {
      throw new ModelValidationError(
        `Artefactos incompletos en ${rulesDir}: se requieren ambos archivos rules.json y metrics.json.`
      );
    }

    const rulesFile = readValidatedJsonFile(
      rulesPath,
      associationRulesFileSchema,
      'rules.json',
      (message) => new ModelValidationError(message),
    );
    const metadata = readValidatedJsonFile(
      metricsPath,
      associationRulesMetadataSchema,
      'metrics.json de reglas',
      (message) => new ModelValidationError(message),
    );

    return new AssociationRulesService(rulesFile, metadata);
  }

  isLoaded(): boolean {
    return this.rulesFile !== null && this.metadata !== null;
  }

  getMetadata(): AssociationRulesMetadata {
    if (!this.metadata || !this.isLoaded()) {
      throw new ModelNotLoadedError('reglas');
    }
    return this.metadata;
  }

  getMetadataOrNull(): AssociationRulesMetadata | null {
    return this.isLoaded() ? this.metadata : null;
  }

  getTopRules(limit?: number): AssociationRule[] {
    if (!this.rulesFile || !this.isLoaded()) {
      throw new ModelNotLoadedError('reglas');
    }

    if (limit !== undefined && (!Number.isInteger(limit) || limit < 1)) {
      throw new ModelValidationError('El parametro limit debe ser un entero mayor o igual a 1.');
    }

    const sorted = [...this.rulesFile.reglas].sort(compareRulesDesc);
    return limit !== undefined ? sorted.slice(0, limit) : sorted;
  }

  getRulesForCampaign(limit = 200): {
    rules: AssociationRule[] | undefined;
    metadata: { version: string; fechaCorte: string } | null;
  } {
    if (!this.isLoaded()) {
      return { rules: undefined, metadata: null };
    }
    const meta = this.getMetadata();
    return {
      rules: this.getTopRules(limit),
      metadata: { version: meta.version, fechaCorte: meta.fecha_corte },
    };
  }

  getRelatedProducts(params: RelatedProductsParams): RelatedProductsOutput {
    if (!this.rulesFile || !this.metadata) {
      throw new ModelNotLoadedError('reglas');
    }

    const queryTrimmed = params.producto.trim();
    if (queryTrimmed.length === 0) {
      throw new ModelValidationError('El parametro producto no puede estar vacio.');
    }

    const limit = params.n ?? 5;
    if (!Number.isInteger(limit) || limit < 1) {
      throw new ModelValidationError('El parametro n debe ser un entero mayor o igual a 1.');
    }

    if (params.role === 'cliente' && params.catalog === null) {
      throw new ModelValidationError(
        'No fue posible consultar el catalogo vivo para verificar receta y existencias; por politica fail-closed no se emiten recomendaciones al rol cliente.'
      );
    }

    const queryNorm = normalizeSearchText(queryTrimmed);
    const resolved = this.resolveProduct(queryNorm, params.catalog);
    const warning = params.role === 'cliente' ? CLIENT_COMMERCIAL_WARNING : null;

    if (resolved === null) {
      return {
        productoConsultado: params.producto,
        productoResuelto: null,
        rolConsultante: params.role,
        recomendaciones: [],
        excluidosPorPoliticaCliente: 0,
        modeloVersion: this.metadata.version,
        fechaCorte: this.metadata.fecha_corte,
        advertencia: warning,
      };
    }

    const resolvedNorm = normalizeSearchText(resolved.nombre);
    const level1Rules: AssociationRule[] = [];
    const level2Rules: AssociationRule[] = [];

    for (const rule of this.rulesFile.reglas) {
      const matchesAntecedent = rule.antecedents.some(
        (item) =>
          item.producto_id === resolved.producto_id ||
          normalizeSearchText(item.nombre) === resolvedNorm
      );
      if (!matchesAntecedent) {
        continue;
      }

      if (rule.antecedents.length === 1) {
        level1Rules.push(rule);
      } else {
        level2Rules.push(rule);
      }
    }

    level1Rules.sort(compareRulesDesc);
    level2Rules.sort(compareRulesDesc);

    const bestByConsequentId = new Map<number, CandidateRecommendation>();

    const collectFromRules = (rules: AssociationRule[], nivelRegla: 1 | 2): void => {
      for (const rule of rules) {
        const antecedentesRegla = rule.antecedents.map((item) => item.nombre);
        for (const consequent of rule.consequents) {
          if (
            consequent.producto_id === resolved.producto_id ||
            normalizeSearchText(consequent.nombre) === resolvedNorm
          ) {
            continue;
          }
          if (bestByConsequentId.has(consequent.producto_id)) {
            continue;
          }
          bestByConsequentId.set(consequent.producto_id, {
            consequent,
            support: rule.support,
            confidence: rule.confidence,
            lift: rule.lift,
            nivelRegla,
            antecedentesRegla,
          });
        }
      }
    };

    collectFromRules(level1Rules, 1);
    collectFromRules(level2Rules, 2);

    const catalogById = new Map<number, ProductCatalogItem>();
    const catalogByNormName = new Map<string, ProductCatalogItem>();
    if (params.catalog !== null) {
      for (const item of params.catalog) {
        catalogById.set(item.productoId, item);
        const normName = normalizeSearchText(item.nombre);
        if (!catalogByNormName.has(normName)) {
          catalogByNormName.set(normName, item);
        }
      }
    }

    const recommendations: RelatedProductItem[] = [];
    let excluidosPorPoliticaCliente = 0;

    for (const candidate of bestByConsequentId.values()) {
      const catalogItem =
        catalogById.get(candidate.consequent.producto_id) ??
        catalogByNormName.get(normalizeSearchText(candidate.consequent.nombre)) ??
        null;

      if (params.role === 'cliente') {
        if (
          catalogItem === null ||
          catalogItem.requiereReceta ||
          catalogItem.existenciasAbiertas <= 0 ||
          !catalogItem.disponible
        ) {
          excluidosPorPoliticaCliente += 1;
          continue;
        }

        recommendations.push({
          productoId: catalogItem.productoId,
          nombre: catalogItem.nombre,
          presentacion: catalogItem.presentacion,
          categoria: catalogItem.categoria,
          precioVenta: catalogItem.precioVenta,
          support: candidate.support,
          confidence: candidate.confidence,
          lift: candidate.lift,
          nivelRegla: candidate.nivelRegla,
          antecedentesRegla: candidate.antecedentesRegla,
          requiereReceta: false,
          existenciasAbiertas: catalogItem.existenciasAbiertas,
          disponible: true,
        });
      } else {
        recommendations.push({
          productoId: catalogItem?.productoId ?? candidate.consequent.producto_id,
          nombre: catalogItem?.nombre ?? candidate.consequent.nombre,
          presentacion: catalogItem?.presentacion ?? candidate.consequent.presentacion,
          categoria: catalogItem?.categoria ?? null,
          precioVenta: catalogItem?.precioVenta ?? null,
          support: candidate.support,
          confidence: candidate.confidence,
          lift: candidate.lift,
          nivelRegla: candidate.nivelRegla,
          antecedentesRegla: candidate.antecedentesRegla,
          requiereReceta: catalogItem?.requiereReceta ?? null,
          existenciasAbiertas: catalogItem?.existenciasAbiertas ?? null,
          disponible: catalogItem?.disponible ?? null,
        });
      }
    }

    return {
      productoConsultado: params.producto,
      productoResuelto: resolved,
      rolConsultante: params.role,
      recomendaciones: recommendations.slice(0, limit),
      excluidosPorPoliticaCliente,
      modeloVersion: this.metadata.version,
      fechaCorte: this.metadata.fecha_corte,
      advertencia: warning,
    };
  }

  private resolveProduct(
    queryNorm: string,
    catalog: readonly ProductCatalogItem[] | null
  ): RuleProductRef | null {
    if (catalog !== null) {
      for (const item of catalog) {
        if (normalizeSearchText(item.nombre) === queryNorm) {
          return {
            producto_id: item.productoId,
            nombre: item.nombre,
            presentacion: item.presentacion,
          };
        }
      }
    }

    for (const item of this.indexedProducts) {
      if (normalizeSearchText(item.nombre) === queryNorm) {
        return item;
      }
    }

    if (catalog !== null) {
      for (const item of catalog) {
        if (normalizeSearchText(item.nombre).includes(queryNorm)) {
          return {
            producto_id: item.productoId,
            nombre: item.nombre,
            presentacion: item.presentacion,
          };
        }
      }
    }

    for (const item of this.indexedProducts) {
      if (normalizeSearchText(item.nombre).includes(queryNorm)) {
        return item;
      }
    }

    return null;
  }
}
