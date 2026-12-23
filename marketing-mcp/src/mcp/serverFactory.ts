import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import {
  ErrorCode,
  GetPromptRequestSchema,
  ListPromptsRequestSchema,
  ListResourcesRequestSchema,
  ListResourceTemplatesRequestSchema,
  McpError,
  ReadResourceRequestSchema,
} from '@modelcontextprotocol/sdk/types.js';
import type { AuthClaims } from '../auth/types.js';
import type { AssociationRulesService } from '../domain/associationRules.js';
import type { ChurnModelService } from '../domain/churnModel.js';
import type { ClusteringService } from '../domain/clustering.js';
import type { MarketingRepository } from '../domain/types.js';
import { registerMarketingPrompts } from './prompts.js';
import { registerMarketingResources } from './resources.js';
import { registerMarketingTools } from './tools.js';

export interface MarketingServices {
  repository: MarketingRepository;
  clustering: ClusteringService;
  churnModel: ChurnModelService;
  associationRules: AssociationRulesService;
}

const SERVER_INSTRUCTIONS =
  'Servidor MCP de Marketing de la farmacia. Expone segmentacion K-means, propuestas de campana protegidas por margen, prediccion de abandono (ONNX) y reglas de asociacion filtradas por rol.';

export function createScopedMcpServer(
  claims: AuthClaims,
  services: MarketingServices,
): McpServer {
  const server = new McpServer(
    {
      name: 'marketing-mcp',
      version: '0.1.0',
    },
    {
      capabilities: {
        tools: {},
        resources: {},
        prompts: {},
      },
      instructions: SERVER_INSTRUCTIONS,
    },
  );

  registerMarketingTools(server, claims, services);

  if (claims.role === 'gerente') {
    registerMarketingResources(server, claims, services);
    registerMarketingPrompts(server, claims);
  } else {
    server.server.setRequestHandler(ListResourcesRequestSchema, async () => ({
      resources: [],
    }));
    server.server.setRequestHandler(ListResourceTemplatesRequestSchema, async () => ({
      resourceTemplates: [],
    }));
    server.server.setRequestHandler(ListPromptsRequestSchema, async () => ({
      prompts: [],
    }));
    server.server.setRequestHandler(ReadResourceRequestSchema, async () => {
      throw new McpError(
        ErrorCode.InvalidRequest,
        `Acceso denegado: el rol "${claims.role}" no tiene permisos para leer recursos de marketing. Se requiere rol gerente.`,
      );
    });
    server.server.setRequestHandler(GetPromptRequestSchema, async () => {
      throw new McpError(
        ErrorCode.InvalidRequest,
        `Acceso denegado: el rol "${claims.role}" no tiene permisos para obtener prompts de marketing. Se requiere rol gerente.`,
      );
    });
  }

  return server;
}
