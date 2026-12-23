import type { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import type { CallToolResult, ToolAnnotations } from '@modelcontextprotocol/sdk/types.js';
import type { AuthClaims } from '../auth/types.js';
import { AuthError } from '../auth/verifier.js';
import { DatabaseMcpError } from '../db/mcpDbClient.js';
import { ModelNotLoadedError, ModelValidationError } from '../domain/churnModel.js';
import {
  ClusteringValidationError,
  SegmentationNotActiveError,
} from '../domain/clustering.js';
import { buildCampaignProposal } from '../domain/namingAndCampaigns.js';
import type { ProductCatalogItem } from '../domain/types.js';
import {
  formatAtRiskCustomersMarkdown,
  formatCampaignProposalMarkdown,
  formatChurnPredictionMarkdown,
  formatRelatedProductsMarkdown,
  formatSegmentationMarkdown,
  formatSegmentProfileMarkdown,
} from './formatters.js';
import {
  mapAtRiskCustomersOutput,
  mapCampaignProposalOutput,
  mapChurnPredictionOutput,
  mapCustomerSegmentOutput,
  mapEvaluateKOutput,
  mapRelatedProductsOutput,
  mapSegmentationOutput,
  mapSegmentProfileOutput,
} from './mappers.js';
import {
  clientesEnRiesgoInputSchema,
  clientesEnRiesgoOutputSchema,
  describirSegmentoInputSchema,
  describirSegmentoOutputSchema,
  evaluarKInputSchema,
  evaluarKOutputSchema,
  productosRelacionadosInputSchema,
  productosRelacionadosOutputSchema,
  proponerCampanaInputSchema,
  proponerCampanaOutputSchema,
  riesgoAbandonoInputSchema,
  riesgoAbandonoOutputSchema,
  segmentarClientesInputSchema,
  segmentarClientesOutputSchema,
  segmentoDeClienteInputSchema,
  segmentoDeClienteOutputSchema,
} from './schemas.js';
import type { MarketingServices } from './serverFactory.js';

const READ_ONLY_ANNOTATIONS: ToolAnnotations = {
  readOnlyHint: true,
  destructiveHint: false,
  idempotentHint: true,
  openWorldHint: false,
};

const STATEFUL_ANALYSIS_ANNOTATIONS: ToolAnnotations = {
  readOnlyHint: false,
  destructiveHint: false,
  idempotentHint: true,
  openWorldHint: false,
};

function assertGerente(claims: AuthClaims): void {
  if (claims.role !== 'gerente') {
    throw new AuthError(
      403,
      `Acceso denegado: la operacion requiere rol gerente (rol actual: ${claims.role}).`,
    );
  }
}

function makeToolError(message: string): CallToolResult {
  return {
    isError: true,
    content: [{ type: 'text', text: message }],
  };
}

function formatToolError(err: unknown): CallToolResult {
  if (
    err instanceof ClusteringValidationError ||
    err instanceof SegmentationNotActiveError ||
    err instanceof ModelNotLoadedError ||
    err instanceof ModelValidationError ||
    err instanceof DatabaseMcpError ||
    err instanceof AuthError
  ) {
    return makeToolError(err.message);
  }
  return makeToolError('Ocurrio un error interno inesperado al procesar la solicitud de marketing.');
}

function registerProductosRelacionados(
  server: McpServer,
  claims: AuthClaims,
  services: MarketingServices,
): void {
  server.registerTool(
    'productos_relacionados',
    {
      title: 'Productos relacionados',
      description:
        'Devuelve productos comprados frecuentemente junto al producto indicado segun reglas de asociacion (support, confidence, lift). Para el rol cliente aplica filtrado estricto fail-closed excluyendo medicamentos con receta y productos sin existencias en sucursales abiertas.',
      inputSchema: productosRelacionadosInputSchema,
      outputSchema: productosRelacionadosOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        let catalog: ProductCatalogItem[] | null = null;
        try {
          catalog = await services.repository.getProductCatalog(claims);
        } catch (dbErr) {
          if (claims.role === 'cliente') {
            return makeToolError(
              'No fue posible verificar receta y existencias en base-datos-mcp. Por politica fail-closed no se emiten recomendaciones al rol cliente sin verificacion en vivo.',
            );
          }
          if (!(dbErr instanceof DatabaseMcpError)) {
            throw dbErr;
          }
          catalog = null;
        }

        const result = services.associationRules.getRelatedProducts({
          producto: args.producto,
          n: args.n,
          role: claims.role,
          catalog,
        });

        return {
          structuredContent: mapRelatedProductsOutput(result),
          content: [{ type: 'text', text: formatRelatedProductsMarkdown(result) }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );
}

function registerGerenteTools(
  server: McpServer,
  claims: AuthClaims,
  services: MarketingServices,
): void {
  server.registerTool(
    'evaluar_k',
    {
      title: 'Evaluar numero de segmentos (k)',
      description:
        'Evalua valores de k entre k_min y k_max usando K-means multi-start sobre variables escaladas (Z-score), calculando inercia (metodo del codo Kneedle) y coeficiente de silueta para sugerir un k justificado.',
      inputSchema: evaluarKInputSchema,
      outputSchema: evaluarKOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const snapshot = await services.repository.getCustomerSnapshot(claims);
        services.clustering.syncWithFingerprint(snapshot.fingerprint);
        const { result, markdown } = services.clustering.evaluateK(
          snapshot,
          args.k_min,
          args.k_max,
        );
        return {
          structuredContent: mapEvaluateKOutput(result),
          content: [{ type: 'text', text: markdown }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );

  server.registerTool(
    'segmentar_clientes',
    {
      title: 'Segmentar clientes con K-means',
      description:
        'Ejecuta K-means con k segmentos sobre variables escaladas (Z-score), guarda la segmentacion activa (ordenada 1..k por monto promedio descendente) y devuelve tamanos, centroides en escala original, nombres dinamicos y coeficiente de silueta.',
      inputSchema: segmentarClientesInputSchema,
      outputSchema: segmentarClientesOutputSchema,
      annotations: STATEFUL_ANALYSIS_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const snapshot = await services.repository.getCustomerSnapshot(claims);
        services.clustering.syncWithFingerprint(snapshot.fingerprint);
        const state = services.clustering.segmentCustomers(snapshot, args.k, args.variables);
        return {
          structuredContent: mapSegmentationOutput(state),
          content: [{ type: 'text', text: formatSegmentationMarkdown(state) }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );

  server.registerTool(
    'describir_segmento',
    {
      title: 'Describir segmento',
      description:
        'Devuelve el perfil detallado del segmento indicado (1..k) de la segmentacion activa: RFM promedio, ticket, categorias y sucursales principales, uso de promociones, productos principales y nombre propuesto.',
      inputSchema: describirSegmentoInputSchema,
      outputSchema: describirSegmentoOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const profile = services.clustering.describeSegment(args.segmento_id);
        return {
          structuredContent: mapSegmentProfileOutput(profile),
          content: [{ type: 'text', text: formatSegmentProfileMarkdown(profile) }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );

  server.registerTool(
    'segmento_de_cliente',
    {
      title: 'Segmento de cliente',
      description:
        'Identifica el segmento al que pertenece un cliente en la segmentacion activa y su distancia Z-score al centroide del cluster.',
      inputSchema: segmentoDeClienteInputSchema,
      outputSchema: segmentoDeClienteOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const snapshot = await services.repository.getCustomerSnapshot(claims);
        services.clustering.syncWithFingerprint(snapshot.fingerprint);
        const result = services.clustering.getCustomerSegment(snapshot, args.cliente_id);
        return {
          structuredContent: mapCustomerSegmentOutput(result),
          content: [{ type: 'text', text: result.mensaje }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );

  server.registerTool(
    'riesgo_abandono',
    {
      title: 'Riesgo de abandono de cliente',
      description:
        'Calcula la probabilidad de abandono de un cliente usando el modelo ONNX de Fase 2, indica si supera el umbral y explica por perturbacion local las variables que mas pesan en el caso.',
      inputSchema: riesgoAbandonoInputSchema,
      outputSchema: riesgoAbandonoOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const snapshot = await services.repository.getCustomerSnapshot(claims);
        services.clustering.syncWithFingerprint(snapshot.fingerprint);
        const result = await services.churnModel.predictCustomerChurn(snapshot, args.cliente_id);
        return {
          structuredContent: mapChurnPredictionOutput(result),
          content: [{ type: 'text', text: formatChurnPredictionMarkdown(result) }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );

  server.registerTool(
    'clientes_en_riesgo',
    {
      title: 'Clientes en riesgo de abandono',
      description:
        'Evalua en lote los clientes activos con el modelo ONNX de Fase 2 y devuelve los n clientes con mayor probabilidad de abandono por encima del umbral, opcionalmente filtrados por segmento_id.',
      inputSchema: clientesEnRiesgoInputSchema,
      outputSchema: clientesEnRiesgoOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const snapshot = await services.repository.getCustomerSnapshot(claims);
        services.clustering.syncWithFingerprint(snapshot.fingerprint);
        const result = await services.churnModel.getCustomersAtRisk(snapshot, {
          n: args.n,
          segmentoId: args.segmento_id,
          segmentation: services.clustering.getCurrentState(),
        });
        return {
          structuredContent: mapAtRiskCustomersOutput(result),
          content: [{ type: 'text', text: formatAtRiskCustomersMarkdown(result) }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );

  server.registerTool(
    'proponer_campana',
    {
      title: 'Proponer campana para segmento',
      description:
        'Genera una propuesta de campana concreta para un segmento activo con objetivo, productos reales con stock, canal, descuento protegido por margen (0% en medicamentos con receta), mensaje y metrica de exito.',
      inputSchema: proponerCampanaInputSchema,
      outputSchema: proponerCampanaOutputSchema,
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async (args) => {
      try {
        assertGerente(claims);
        const segment = services.clustering.describeSegment(args.segmento_id);
        const catalog = await services.repository.getProductCatalog(claims);
        const { rules, metadata } = services.associationRules.getRulesForCampaign();

        const proposal = buildCampaignProposal({
          segment,
          catalog,
          associationRules: rules,
          rulesMetadata: metadata,
          objetivo: args.objetivo,
        });

        return {
          structuredContent: mapCampaignProposalOutput(proposal),
          content: [{ type: 'text', text: formatCampaignProposalMarkdown(proposal) }],
        };
      } catch (err) {
        return formatToolError(err);
      }
    },
  );
}

export function registerMarketingTools(
  server: McpServer,
  claims: AuthClaims,
  services: MarketingServices,
): void {
  registerProductosRelacionados(server, claims, services);

  if (claims.role === 'gerente') {
    registerGerenteTools(server, claims, services);
  }
}
