import { ResourceTemplate, type McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { ErrorCode, McpError, type ReadResourceResult } from '@modelcontextprotocol/sdk/types.js';
import type { AuthClaims } from '../auth/types.js';
import { DatabaseMcpError } from '../db/mcpDbClient.js';
import {
  ClusteringValidationError,
  SegmentationNotActiveError,
} from '../domain/clustering.js';
import { buildCampaignProposal } from '../domain/namingAndCampaigns.js';
import { getVariableDefinitions } from '../domain/variables.js';
import { mapCampaignProposalBody, mapSegmentProfileOutput } from './mappers.js';
import type { MarketingServices } from './serverFactory.js';

const JSON_MIME_TYPE = 'application/json';
const TOP_RULES_RESOURCE_LIMIT = 50;

function jsonResourceResponse(uri: URL, payload: unknown): ReadResourceResult {
  return {
    contents: [
      {
        uri: uri.toString(),
        mimeType: JSON_MIME_TYPE,
        text: JSON.stringify(payload, null, 2),
      },
    ],
  };
}

export function registerMarketingResources(
  server: McpServer,
  claims: AuthClaims,
  services: MarketingServices,
): void {
  if (claims.role !== 'gerente') {
    return;
  }

  server.registerResource(
    'variables_clustering',
    'marketing://variables',
    {
      title: 'Catalogo de variables de clustering',
      description:
        'Definicion matematica, fuente SQL y metodo de escalado Z-score de las variables usadas en la segmentacion de clientes.',
      mimeType: JSON_MIME_TYPE,
    },
    async (uri) => {
      let definitions = getVariableDefinitions();
      let incluyeDinamicas = false;
      try {
        const snapshot = await services.repository.getCustomerSnapshot(claims);
        services.clustering.syncWithFingerprint(snapshot.fingerprint);
        const activeCustomers = snapshot.clientes.filter((c) => c.tieneCompras);
        definitions = getVariableDefinitions(activeCustomers);
        incluyeDinamicas = definitions.some((def) => !def.porDefecto);
      } catch {
        // Fallback al catalogo base si base-datos-mcp no responde.
      }

      return jsonResourceResponse(uri, {
        total_variables: definitions.length,
        incluye_variables_dinamicas: incluyeDinamicas,
        variables: definitions.map((def) => ({
          nombre: def.nombre,
          descripcion: def.descripcion,
          fuente_sql: def.fuenteSql,
          formula: def.formula,
          escalado: def.escalado,
          por_defecto: def.porDefecto,
        })),
      });
    },
  );

  server.registerResource(
    'segmentacion_actual',
    'marketing://segmentacion/actual',
    {
      title: 'Segmentacion actual de clientes',
      description:
        'Resumen de la ultima segmentacion activa en memoria: k, silueta, inercia, fecha de ejecucion, variables y segmentos 1..k.',
      mimeType: JSON_MIME_TYPE,
    },
    async (uri) => {
      const state = services.clustering.getCurrentState();
      if (state === null) {
        return jsonResourceResponse(uri, {
          activa: false,
          mensaje:
            'No hay una segmentacion activa en memoria. Ejecute evaluar_k y luego segmentar_clientes.',
        });
      }

      return jsonResourceResponse(uri, {
        activa: true,
        segmentacion_id: state.segmentacionId,
        k: state.k,
        silueta: state.silueta,
        inercia: state.inercia,
        fecha_ejecucion: state.fechaEjecucion,
        fecha_corte_datos: state.fechaCorteDatos,
        variables: state.variables,
        total_clientes_activos: state.totalClientesActivos,
        total_clientes_sin_compras: state.totalClientesSinCompras,
        segmentos: state.segmentos.map((seg) => ({
          segmento_id: seg.segmentoId,
          nombre: seg.nombre,
          arquetipo: seg.arquetipo,
          tamano: seg.tamano,
          porcentaje_clientes: seg.porcentajeClientes,
        })),
      });
    },
  );

  const segmentTemplate = new ResourceTemplate('marketing://segmentos/{id}', {
    list: () => {
      const state = services.clustering.getCurrentState();
      if (state === null) {
        return { resources: [] };
      }
      return {
        resources: state.segmentos.map((seg) => ({
          uri: `marketing://segmentos/${seg.segmentoId}`,
          name: `segmento_${seg.segmentoId}`,
          title: `Segmento ${seg.segmentoId}: ${seg.nombre}`,
          description: `Perfil y campana propuesta para el segmento ${seg.segmentoId} (${seg.tamano} clientes).`,
          mimeType: JSON_MIME_TYPE,
        })),
      };
    },
  });

  server.registerResource(
    'segmento_detalle',
    segmentTemplate,
    {
      title: 'Perfil y campana de un segmento',
      description:
        'Devuelve el perfil detallado de un segmento activo (1..k) junto con su campana comercial propuesta.',
      mimeType: JSON_MIME_TYPE,
    },
    async (uri, variables) => {
      const rawId = Array.isArray(variables.id) ? variables.id[0] : variables.id;
      if (typeof rawId !== 'string' || !/^[1-9]\d*$/.test(rawId.trim())) {
        throw new McpError(
          ErrorCode.InvalidParams,
          `Identificador de segmento invalido ("${String(rawId ?? '')}"). Debe ser un entero positivo (1..k).`,
        );
      }

      const segmentoId = Number(rawId.trim());

      try {
        const segment = services.clustering.describeSegment(segmentoId);
        const catalog = await services.repository.getProductCatalog(claims);
        const { rules, metadata } = services.associationRules.getRulesForCampaign();

        const campana = buildCampaignProposal({
          segment,
          catalog,
          associationRules: rules,
          rulesMetadata: metadata,
        });

        return jsonResourceResponse(uri, {
          segmento: mapSegmentProfileOutput(segment),
          campana_propuesta: mapCampaignProposalBody(campana),
        });
      } catch (err) {
        if (err instanceof McpError) {
          throw err;
        }
        if (err instanceof SegmentationNotActiveError || err instanceof ClusteringValidationError) {
          throw new McpError(ErrorCode.InvalidParams, err.message);
        }
        if (err instanceof DatabaseMcpError) {
          throw new McpError(ErrorCode.InternalError, err.message);
        }
        throw new McpError(
          ErrorCode.InternalError,
          'No se pudo construir el detalle del segmento solicitado.',
        );
      }
    },
  );

  server.registerResource(
    'modelo_abandono',
    'marketing://modelos/abandono',
    {
      title: 'Ficha tecnica del modelo de abandono',
      description:
        'Metadatos del modelo ONNX de abandono (version, fecha de corte, clasificador, horizonte, umbral, variables, metricas y matriz de confusion).',
      mimeType: JSON_MIME_TYPE,
    },
    async (uri) => {
      if (!services.churnModel.isLoaded()) {
        return jsonResourceResponse(uri, {
          cargado: false,
          mensaje:
            'El modelo de abandono (Fase 2) no esta cargado en MODELS_DIR/abandono. El servidor opera en modo degradado de Fase 1.',
        });
      }

      const metadata = services.churnModel.getMetadata();
      return jsonResourceResponse(uri, {
        cargado: true,
        ...metadata,
      });
    },
  );

  server.registerResource(
    'reglas_asociacion',
    'marketing://reglas-asociacion',
    {
      title: 'Reglas de asociacion principales',
      description:
        'Metadatos del modelo de reglas de asociacion y las 50 reglas principales ordenadas por lift descendente.',
      mimeType: JSON_MIME_TYPE,
    },
    async (uri) => {
      if (!services.associationRules.isLoaded()) {
        return jsonResourceResponse(uri, {
          cargado: false,
          mensaje:
            'El modelo de reglas de asociacion (Fase 2) no esta cargado en MODELS_DIR/reglas. El servidor opera en modo degradado de Fase 1.',
        });
      }

      const metadata = services.associationRules.getMetadata();
      const topRules = services.associationRules.getTopRules(TOP_RULES_RESOURCE_LIMIT);

      return jsonResourceResponse(uri, {
        cargado: true,
        version: metadata.version,
        fecha_corte: metadata.fecha_corte,
        algoritmo: metadata.algoritmo,
        total_transacciones: metadata.total_transacciones,
        total_reglas: metadata.total_reglas,
        parametros: metadata.parametros,
        reglas_principales: topRules,
      });
    },
  );
}
