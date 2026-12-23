import express, { type NextFunction, type Request, type Response } from 'express';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import { createAuthMiddleware, getRequestClaims } from './auth/middleware.js';
import { ServiceJwtSigner } from './auth/signer.js';
import { AuthError, JwtVerifier } from './auth/verifier.js';
import type { AppConfig } from './config/env.js';
import { McpDbClient } from './db/mcpDbClient.js';
import { DbMarketingRepository } from './db/repository.js';
import { AssociationRulesService } from './domain/associationRules.js';
import { ChurnModelService } from './domain/churnModel.js';
import { ClusteringService } from './domain/clustering.js';
import { createScopedMcpServer, type MarketingServices } from './mcp/serverFactory.js';

export interface MarketingRuntime {
  verifier: JwtVerifier;
  signer: ServiceJwtSigner;
  dbClient: McpDbClient;
  repository: DbMarketingRepository;
  services: MarketingServices;
  unsubscribeDbChanges: () => void;
}

export async function bootstrapMarketingRuntime(config: AppConfig): Promise<MarketingRuntime> {
  const [verifier, signer, churnModel] = await Promise.all([
    JwtVerifier.fromPem({
      publicKeyPem: config.jwtPublicKeyPem,
      issuers: config.jwtIssuers,
      leewaySeconds: config.jwtLeewaySeconds,
    }),
    ServiceJwtSigner.fromPem({
      privateKeyPem: config.serviceJwtPrivateKeyPem,
      kid: config.serviceJwtKid,
      issuer: config.serviceJwtIssuer,
      audience: config.serviceJwtAudience,
      ttlSeconds: config.serviceJwtTtlSeconds,
    }),
    ChurnModelService.loadFromDir(config.modelsDir),
  ]);

  const associationRules = AssociationRulesService.loadFromDir(config.modelsDir);

  const dbClient = new McpDbClient({
    url: config.dbMcpUrl,
    timeoutMs: config.dbMcpTimeoutMs,
    getServiceToken: (caller) => signer.signForDatabase(caller),
  });

  const repository = new DbMarketingRepository({
    client: dbClient,
    pageSize: config.dbPageSize,
  });

  const clustering = new ClusteringService();
  const unsubscribeDbChanges = repository.onDatabaseChanged((fingerprint) => {
    clustering.syncWithFingerprint(fingerprint);
  });

  const services: MarketingServices = {
    repository,
    clustering,
    churnModel,
    associationRules,
  };

  return {
    verifier,
    signer,
    dbClient,
    repository,
    services,
    unsubscribeDbChanges,
  };
}

function sendMethodNotAllowed(_req: Request, res: Response): void {
  res.setHeader('Allow', 'POST');
  res.status(405).json({
    jsonrpc: '2.0',
    error: {
      code: -32000,
      message: 'Method Not Allowed: este servidor MCP opera en modo stateless (use POST).',
    },
    id: null,
  });
}

export function createMarketingHttpApp(
  config: AppConfig,
  runtime: MarketingRuntime,
): express.Express {
  const app = express();
  app.disable('x-powered-by');

  app.use(
    createAuthMiddleware({
      verifier: runtime.verifier,
      allowedOrigins: config.allowedOrigins,
      healthPath: '/health',
      serviceName: 'marketing-mcp',
    }),
  );

  app.use(express.json({ limit: '1mb' }));

  app.use((err: unknown, _req: Request, res: Response, next: NextFunction): void => {
    if (err instanceof SyntaxError && 'body' in err) {
      res.status(400).json({
        jsonrpc: '2.0',
        error: {
          code: -32700,
          message: 'Parse error: cuerpo JSON invalido.',
        },
        id: null,
      });
      return;
    }
    next(err);
  });

  app.post(config.mcpPath, async (req: Request, res: Response): Promise<void> => {
    let mcpServer: ReturnType<typeof createScopedMcpServer> | null = null;
    let transport: StreamableHTTPServerTransport | null = null;

    try {
      const claims = getRequestClaims(res);
      mcpServer = createScopedMcpServer(claims, runtime.services);
      transport = new StreamableHTTPServerTransport({
        sessionIdGenerator: undefined,
        enableJsonResponse: config.mcpJsonResponse,
      });

      const currentServer = mcpServer;
      const currentTransport = transport;
      res.on('close', () => {
        void currentTransport.close();
        void currentServer.close();
      });

      await mcpServer.connect(transport);
      await transport.handleRequest(req, res, req.body);
    } catch (err) {
      if (transport) {
        void transport.close();
      }
      if (mcpServer) {
        void mcpServer.close();
      }

      if (res.headersSent) {
        return;
      }

      if (err instanceof AuthError) {
        if (err.wwwAuthenticate) {
          res.setHeader('WWW-Authenticate', err.wwwAuthenticate);
        }
        res.status(err.statusCode).json({ error: err.message });
        return;
      }

      res.status(500).json({
        jsonrpc: '2.0',
        error: {
          code: -32603,
          message: 'Internal server error procesando la solicitud MCP.',
        },
        id: null,
      });
    }
  });

  app.get(config.mcpPath, sendMethodNotAllowed);
  app.delete(config.mcpPath, sendMethodNotAllowed);

  return app;
}
