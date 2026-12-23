import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import { importSPKI, jwtVerify } from 'jose';
import { z } from 'zod';
import type { CustomerTopProduct, DbFingerprint } from '../../src/domain/types.js';

export const SQLGUARD_FORBIDDEN_KEYWORDS = [
  'insert',
  'update',
  'delete',
  'merge',
  'upsert',
  'create',
  'alter',
  'drop',
  'truncate',
  'rename',
  'grant',
  'revoke',
  'copy',
  'call',
  'do',
  'execute',
  'prepare',
  'deallocate',
  'vacuum',
  'analyze',
  'reindex',
  'cluster',
  'refresh',
  'lock',
  'listen',
  'notify',
  'unlisten',
  'load',
  'discard',
  'checkpoint',
  'begin',
  'commit',
  'rollback',
  'savepoint',
  'release',
  'start',
  'set',
  'reset',
  'show',
  'into',
] as const;

export function stripSqlStringLiterals(sql: string): string {
  return sql.replace(/'(?:''|[^'])*'/g, "''");
}

export function findForbiddenSqlKeyword(sql: string): string | null {
  const sanitized = stripSqlStringLiterals(sql);
  for (const kw of SQLGUARD_FORBIDDEN_KEYWORDS) {
    const regex = new RegExp(`\\b${kw}\\b`, 'i');
    if (regex.test(sanitized)) {
      return kw;
    }
  }
  return null;
}

export interface FakeCustomerRecord {
  cliente_id: number;
  nombre: string;
  correo_disponible: boolean;
  municipio: string | null;
  afiliado_lealtad: boolean;
  fecha_registro: string;
  fecha_corte: string;
  tiene_compras: boolean;
  antiguedad_dias: number;
  recencia_dias: number;
  frecuencia_compras: number;
  monto_total: number;
  ticket_promedio: number;
  dias_entre_compras_promedio: number;
  tendencia_gasto_30d: number;
  uso_promociones_pct: number;
  diversidad_categorias: number;
  concentracion_sucursal_pct: number;
  categoria_preferida: string | null;
  participacion_categorias_json: string;
  sucursal_habitual: string | null;
  region_habitual: string | null;
  participacion_sucursales_json: string;
  top_productos_json: string;
}

export interface FakeProductRecord {
  producto_id: number;
  nombre: string;
  presentacion: string;
  categoria: string;
  precio_venta: number;
  costo: number;
  requiere_receta: boolean;
  existencias_abiertas: number;
}

export interface FakeDataset {
  fingerprint: DbFingerprint;
  customers: FakeCustomerRecord[];
  products: FakeProductRecord[];
}

export interface FakeDbMcpServerOptions {
  publicKeyPem: string;
  expectedIssuer?: string;
  expectedKid?: string;
  maxRows?: number;
  dataset?: FakeDataset;
}

export interface FakeDbMcpServerHandle {
  url: string;
  close: () => Promise<void>;
  setDataset: (dataset: FakeDataset) => void;
  mutateSalesFingerprint: (next?: Partial<DbFingerprint>) => DbFingerprint;
  setFailMode: (enabled: boolean, message?: string) => void;
  getQueryCount: () => number;
  resetQueryCount: () => void;
}

const CUSTOMER_COLUMNS = [
  'cliente_id',
  'nombre',
  'correo_disponible',
  'municipio',
  'afiliado_lealtad',
  'fecha_registro',
  'fecha_corte',
  'tiene_compras',
  'antiguedad_dias',
  'recencia_dias',
  'frecuencia_compras',
  'monto_total',
  'ticket_promedio',
  'dias_entre_compras_promedio',
  'tendencia_gasto_30d',
  'uso_promociones_pct',
  'diversidad_categorias',
  'concentracion_sucursal_pct',
  'categoria_preferida',
  'participacion_categorias_json',
  'sucursal_habitual',
  'region_habitual',
  'participacion_sucursales_json',
  'top_productos_json',
] as const;

const PRODUCT_COLUMNS = [
  'producto_id',
  'nombre',
  'presentacion',
  'categoria',
  'precio_venta',
  'costo',
  'requiere_receta',
  'existencias_abiertas',
] as const;

const FINGERPRINT_COLUMNS = [
  'total_ventas',
  'max_fecha_venta',
  'ventas_identificadas',
] as const;

function makeTopProducts(items: CustomerTopProduct[]): string {
  return JSON.stringify(items);
}

export function createDefaultFakeDataset(): FakeDataset {
  const fechaCorte = '2026-11-30';
  const customers: FakeCustomerRecord[] = [];

  for (let i = 1; i <= 6; i += 1) {
    customers.push({
      cliente_id: i,
      nombre: `Cliente Fiel ${i}`,
      correo_disponible: true,
      municipio: 'Guatemala',
      afiliado_lealtad: true,
      fecha_registro: '2025-01-15',
      fecha_corte: fechaCorte,
      tiene_compras: true,
      antiguedad_dias: 684,
      recencia_dias: 3 + i,
      frecuencia_compras: 22 + i,
      monto_total: 1800 + i * 120,
      ticket_promedio: Number(((1800 + i * 120) / (22 + i)).toFixed(2)),
      dias_entre_compras_promedio: 18,
      tendencia_gasto_30d: 1.15,
      uso_promociones_pct: 0.08,
      diversidad_categorias: 5,
      concentracion_sucursal_pct: 0.85,
      categoria_preferida: 'Cuidado Personal',
      participacion_categorias_json: JSON.stringify({
        'Cuidado Personal': 0.6,
        Vitaminas: 0.4,
      }),
      sucursal_habitual: 'Sucursal Central',
      region_habitual: 'Metropolitana',
      participacion_sucursales_json: JSON.stringify({
        'Sucursal Central': 0.85,
        'Sucursal Norte': 0.15,
      }),
      top_productos_json: makeTopProducts([
        {
          productoId: 1,
          nombre: 'Vitamina C 1000mg',
          presentacion: 'frasco x 30 tabletas',
          categoria: 'Vitaminas',
          unidades: 8,
          gasto: 480,
        },
      ]),
    });
  }

  for (let i = 7; i <= 12; i += 1) {
    customers.push({
      cliente_id: i,
      nombre: `Cliente Promo ${i}`,
      correo_disponible: i % 2 === 0,
      municipio: 'Mixco',
      afiliado_lealtad: true,
      fecha_registro: '2025-06-10',
      fecha_corte: fechaCorte,
      tiene_compras: true,
      antiguedad_dias: 538,
      recencia_dias: 18 + (i - 7) * 2,
      frecuencia_compras: 10 + (i - 7),
      monto_total: 620 + (i - 7) * 40,
      ticket_promedio: 58,
      dias_entre_compras_promedio: 32,
      tendencia_gasto_30d: 0.9,
      uso_promociones_pct: 0.65,
      diversidad_categorias: 3,
      concentracion_sucursal_pct: 0.55,
      categoria_preferida: 'OTC',
      participacion_categorias_json: JSON.stringify({
        OTC: 0.7,
        'Cuidado Personal': 0.3,
      }),
      sucursal_habitual: 'Sucursal Norte',
      region_habitual: 'Metropolitana',
      participacion_sucursales_json: JSON.stringify({
        'Sucursal Norte': 0.55,
        'Sucursal Central': 0.45,
      }),
      top_productos_json: makeTopProducts([
        {
          productoId: 2,
          nombre: 'Antigripal Dia y Noche',
          presentacion: 'sobres x 10',
          categoria: 'OTC',
          unidades: 6,
          gasto: 270,
        },
      ]),
    });
  }

  for (let i = 13; i <= 18; i += 1) {
    customers.push({
      cliente_id: i,
      nombre: `Cliente Riesgo ${i}`,
      correo_disponible: false,
      municipio: 'Villa Nueva',
      afiliado_lealtad: false,
      fecha_registro: '2025-03-01',
      fecha_corte: fechaCorte,
      tiene_compras: true,
      antiguedad_dias: 639,
      recencia_dias: 85 + (i - 13) * 10,
      frecuencia_compras: 3,
      monto_total: 240 + (i - 13) * 25,
      ticket_promedio: 85,
      dias_entre_compras_promedio: 95,
      tendencia_gasto_30d: 0.1,
      uso_promociones_pct: 0.2,
      diversidad_categorias: 2,
      concentracion_sucursal_pct: 1.0,
      categoria_preferida: 'Medicamentos Receta',
      participacion_categorias_json: JSON.stringify({
        'Medicamentos Receta': 0.8,
        OTC: 0.2,
      }),
      sucursal_habitual: 'Sucursal Sur',
      region_habitual: 'Sur',
      participacion_sucursales_json: JSON.stringify({
        'Sucursal Sur': 1.0,
      }),
      top_productos_json: makeTopProducts([
        {
          productoId: 4,
          nombre: 'Amoxicilina 500mg',
          presentacion: 'caja x 21 capsulas',
          categoria: 'Medicamentos Receta',
          unidades: 3,
          gasto: 210,
        },
      ]),
    });
  }

  customers.push({
    cliente_id: 19,
    nombre: 'Cliente Sin Compras',
    correo_disponible: true,
    municipio: 'Guatemala',
    afiliado_lealtad: false,
    fecha_registro: '2026-11-20',
    fecha_corte: fechaCorte,
    tiene_compras: false,
    antiguedad_dias: 10,
    recencia_dias: 0,
    frecuencia_compras: 0,
    monto_total: 0,
    ticket_promedio: 0,
    dias_entre_compras_promedio: 0,
    tendencia_gasto_30d: 0,
    uso_promociones_pct: 0,
    diversidad_categorias: 0,
    concentracion_sucursal_pct: 0,
    categoria_preferida: null,
    participacion_categorias_json: '{}',
    sucursal_habitual: null,
    region_habitual: null,
    participacion_sucursales_json: '{}',
    top_productos_json: '[]',
  });

  const products: FakeProductRecord[] = [
    {
      producto_id: 1,
      nombre: 'Vitamina C 1000mg',
      presentacion: 'frasco x 30 tabletas',
      categoria: 'Vitaminas',
      precio_venta: 60,
      costo: 32,
      requiere_receta: false,
      existencias_abiertas: 45,
    },
    {
      producto_id: 2,
      nombre: 'Antigripal Dia y Noche',
      presentacion: 'sobres x 10',
      categoria: 'OTC',
      precio_venta: 45,
      costo: 22,
      requiere_receta: false,
      existencias_abiertas: 30,
    },
    {
      producto_id: 3,
      nombre: 'Panuelos desechables',
      presentacion: 'caja x 100',
      categoria: 'Cuidado Personal',
      precio_venta: 18,
      costo: 9,
      requiere_receta: false,
      existencias_abiertas: 80,
    },
    {
      producto_id: 4,
      nombre: 'Amoxicilina 500mg',
      presentacion: 'caja x 21 capsulas',
      categoria: 'Medicamentos Receta',
      precio_venta: 70,
      costo: 40,
      requiere_receta: true,
      existencias_abiertas: 25,
    },
    {
      producto_id: 5,
      nombre: 'Protector Solar SPF50',
      presentacion: 'tubo 120ml',
      categoria: 'Cuidado Personal',
      precio_venta: 135,
      costo: 75,
      requiere_receta: false,
      existencias_abiertas: 0,
    },
    {
      producto_id: 6,
      nombre: 'Alcohol en Gel Solo Cerrada',
      presentacion: 'botella 250ml',
      categoria: 'Higiene',
      precio_venta: 28,
      costo: 12,
      requiere_receta: false,
      existencias_abiertas: 0,
    },
  ];

  return {
    fingerprint: {
      totalVentas: 250,
      maxFechaVenta: '2026-11-30 18:45:00',
      ventasIdentificadas: 210,
    },
    customers,
    products,
  };
}

function parseLimitOffset(sql: string, defaultLimit: number): { limit: number; offset: number } {
  const limitMatch = /\bLIMIT\s+(\d+)/i.exec(sql);
  const offsetMatch = /\bOFFSET\s+(\d+)/i.exec(sql);
  const limit = limitMatch?.[1] !== undefined ? Number(limitMatch[1]) : defaultLimit;
  const offset = offsetMatch?.[1] !== undefined ? Number(offsetMatch[1]) : 0;
  return { limit, offset };
}

function formatMarkdownTable(columnas: readonly string[], filas: unknown[][]): string {
  const header = `| ${columnas.join(' | ')} |`;
  const sep = `| ${columnas.map(() => '---').join(' | ')} |`;
  const body = filas.map((fila) => `| ${fila.map((cell) => String(cell ?? '')).join(' | ')} |`);
  return [header, sep, ...body].join('\n');
}

function buildToolPayload(
  columnas: readonly string[],
  filas: unknown[][],
  truncado: boolean,
  limiteAplicado: number,
  sql: string,
): Record<string, unknown> {
  return {
    columnas: [...columnas],
    filas,
    num_filas: filas.length,
    truncado,
    limite_aplicado: limiteAplicado,
    sql_ejecutado: sql,
    tabla_markdown: formatMarkdownTable(columnas, filas),
  };
}

export async function startFakeDbMcpServer(
  options: FakeDbMcpServerOptions,
): Promise<FakeDbMcpServerHandle> {
  const expectedIssuer = options.expectedIssuer ?? 'robotin-mcp-marketing';
  const expectedKid = options.expectedKid ?? 'robotin-mcp-marketing';
  const maxRows = options.maxRows ?? 500;
  const publicKey = await importSPKI(options.publicKeyPem, 'RS256');

  let dataset: FakeDataset = options.dataset ?? createDefaultFakeDataset();
  let failMode = false;
  let failMessage = 'Servicio base-datos-mcp temporalmente no disponible';
  let queryCount = 0;

  const createServer = (): McpServer => {
    const server = new McpServer({
      name: 'fake-base-datos-mcp',
      version: '0.1.0',
    });

    server.registerTool(
      'consultar',
      {
        description: 'Ejecuta una consulta SQL de solo lectura sobre la base de la farmacia.',
        inputSchema: {
          sql: z.string(),
          limite: z.number().int().positive().optional(),
        },
      },
      async ({ sql, limite }) => {
        queryCount += 1;

        if (failMode) {
          return {
            isError: true,
            content: [{ type: 'text', text: failMessage }],
          };
        }

        const trimmed = sql.trim();
        if (!/^(SELECT|WITH)\b/i.test(trimmed)) {
          return {
            isError: true,
            content: [{ type: 'text', text: 'sqlguard: solo se permiten sentencias SELECT o WITH.' }],
          };
        }

        const forbidden = findForbiddenSqlKeyword(trimmed);
        if (forbidden !== null) {
          return {
            isError: true,
            content: [{ type: 'text', text: `sqlguard: palabra reservada prohibida detectada: ${forbidden}` }],
          };
        }

        const requestedLimit = limite ?? maxRows;
        const effectiveLimit = Math.min(requestedLimit, maxRows);
        const { limit: sqlLimit, offset } = parseLimitOffset(trimmed, effectiveLimit);
        const appliedLimit = Math.min(effectiveLimit, sqlLimit);

        let payload: Record<string, unknown>;

        if (/\bFROM\s+farmacia\.venta\b/i.test(trimmed) && /\btotal_ventas\b/i.test(trimmed)) {
          const row = [
            dataset.fingerprint.totalVentas,
            dataset.fingerprint.maxFechaVenta,
            dataset.fingerprint.ventasIdentificadas,
          ];
          payload = buildToolPayload(FINGERPRINT_COLUMNS, [row], false, appliedLimit, trimmed);
        } else if (/\bFROM\s+farmacia\.cliente\b/i.test(trimmed)) {
          const slice = dataset.customers.slice(offset, offset + appliedLimit);
          const hasMore = offset + slice.length < dataset.customers.length;
          const filas = slice.map((c) => CUSTOMER_COLUMNS.map((col) => c[col]));
          payload = buildToolPayload(CUSTOMER_COLUMNS, filas, hasMore, appliedLimit, trimmed);
        } else if (/\bFROM\s+farmacia\.producto\b/i.test(trimmed)) {
          const slice = dataset.products.slice(offset, offset + appliedLimit);
          const hasMore = offset + slice.length < dataset.products.length;
          const filas = slice.map((p) => PRODUCT_COLUMNS.map((col) => p[col]));
          payload = buildToolPayload(PRODUCT_COLUMNS, filas, hasMore, appliedLimit, trimmed);
        } else {
          return {
            isError: true,
            content: [{ type: 'text', text: `Consulta no soportada en fakeDbMcpServer: ${trimmed}` }],
          };
        }

        return {
          structuredContent: payload,
          content: [{ type: 'text', text: JSON.stringify(payload) }],
        };
      },
    );

    return server;
  };

  const httpServer = http.createServer(async (req, res) => {
    if (req.url === '/health' && req.method === 'GET') {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ status: 'ok' }));
      return;
    }

    if (req.url !== '/mcp') {
      res.writeHead(404, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: 'not_found' }));
      return;
    }

    const authHeader = req.headers.authorization;
    if (!authHeader || !authHeader.startsWith('Bearer ')) {
      res.writeHead(401, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: 'missing_bearer_token' }));
      return;
    }

    const token = authHeader.slice('Bearer '.length).trim();
    try {
      const verified = await jwtVerify(token, publicKey, {
        algorithms: ['RS256'],
        issuer: expectedIssuer,
      });

      if (verified.protectedHeader.kid !== expectedKid) {
        res.writeHead(401, { 'content-type': 'application/json' });
        res.end(JSON.stringify({ error: 'invalid_kid' }));
        return;
      }

      if (verified.payload.role !== 'gerente') {
        res.writeHead(401, { 'content-type': 'application/json' });
        res.end(JSON.stringify({ error: 'invalid_role' }));
        return;
      }
    } catch {
      res.writeHead(401, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: 'invalid_token' }));
      return;
    }

    if (req.method !== 'POST') {
      res.writeHead(405, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: 'method_not_allowed' }));
      return;
    }

    const chunks: Buffer[] = [];
    for await (const chunk of req) {
      chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
    }

    let body: unknown;
    try {
      body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    } catch {
      res.writeHead(400, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: 'invalid_json' }));
      return;
    }

    const server = createServer();
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
      enableJsonResponse: true,
    });

    res.on('close', () => {
      void transport.close();
      void server.close();
    });

    await server.connect(transport);
    await transport.handleRequest(req, res, body);
  });

  await new Promise<void>((resolve) => {
    httpServer.listen(0, '127.0.0.1', () => resolve());
  });

  const address = httpServer.address() as AddressInfo;
  const url = `http://127.0.0.1:${address.port}/mcp`;

  return {
    url,
    close: async () => {
      await new Promise<void>((resolve, reject) => {
        httpServer.close((err) => {
          if (err) {
            reject(err);
            return;
          }
          resolve();
        });
      });
    },
    setDataset: (nextDataset: FakeDataset) => {
      dataset = nextDataset;
    },
    mutateSalesFingerprint: (next?: Partial<DbFingerprint>) => {
      dataset = {
        ...dataset,
        fingerprint: {
          totalVentas: next?.totalVentas ?? dataset.fingerprint.totalVentas + 1,
          maxFechaVenta: next?.maxFechaVenta ?? '2026-12-01 09:00:00',
          ventasIdentificadas: next?.ventasIdentificadas ?? dataset.fingerprint.ventasIdentificadas + 1,
        },
      };
      return dataset.fingerprint;
    },
    setFailMode: (enabled: boolean, message?: string) => {
      failMode = enabled;
      if (message !== undefined) {
        failMessage = message;
      }
    },
    getQueryCount: () => queryCount,
    resetQueryCount: () => {
      queryCount = 0;
    },
  };
}
