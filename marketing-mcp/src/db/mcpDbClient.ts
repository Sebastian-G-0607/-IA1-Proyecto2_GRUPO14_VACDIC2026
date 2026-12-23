import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import type { AuthClaims } from '../auth/types.js';

export class DatabaseMcpError extends Error {
  public readonly causeDetail: unknown;

  constructor(message: string, causeDetail?: unknown) {
    super(message);
    this.name = 'DatabaseMcpError';
    this.causeDetail = causeDetail;
  }
}

export interface DbQueryResult {
  columnas: string[];
  filas: unknown[][];
  numFilas: number;
  truncado: boolean;
  limiteAplicado: number;
}

export interface DbQueryObjectsResult {
  rows: Record<string, unknown>[];
  truncado: boolean;
  numFilas: number;
  limiteAplicado: number;
}

export interface McpDbClientOptions {
  url: string;
  timeoutMs: number;
  getServiceToken: (caller?: AuthClaims) => Promise<string>;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function extractTextFromContent(content: unknown): string | null {
  if (!Array.isArray(content)) {
    return null;
  }
  for (const item of content) {
    if (isRecord(item) && item.type === 'text' && typeof item.text === 'string') {
      return item.text;
    }
  }
  return null;
}

function parseRawDbPayload(raw: unknown, requestedLimit: number): DbQueryResult {
  if (!isRecord(raw)) {
    throw new DatabaseMcpError('La respuesta de base-datos-mcp no contiene un objeto JSON valido.');
  }

  const rawColumnas = raw.columnas;
  const rawFilas = raw.filas;

  if (!Array.isArray(rawColumnas) || !rawColumnas.every((col): col is string => typeof col === 'string')) {
    throw new DatabaseMcpError('La respuesta de base-datos-mcp no incluye un arreglo valido en "columnas".');
  }

  if (!Array.isArray(rawFilas) || !rawFilas.every((row): row is unknown[] => Array.isArray(row))) {
    throw new DatabaseMcpError('La respuesta de base-datos-mcp no incluye una matriz valida en "filas".');
  }

  const numFilas =
    typeof raw.num_filas === 'number' && Number.isFinite(raw.num_filas)
      ? raw.num_filas
      : rawFilas.length;

  const truncado = typeof raw.truncado === 'boolean' ? raw.truncado : false;

  const limiteAplicado =
    typeof raw.limite_aplicado === 'number' && Number.isFinite(raw.limite_aplicado)
      ? raw.limite_aplicado
      : requestedLimit;

  return {
    columnas: rawColumnas,
    filas: rawFilas,
    numFilas,
    truncado,
    limiteAplicado,
  };
}

function withTimeout<T>(promise: Promise<T>, timeoutMs: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new DatabaseMcpError(message));
    }, timeoutMs);

    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err: unknown) => {
        clearTimeout(timer);
        reject(err);
      },
    );
  });
}

export class McpDbClient {
  private readonly url: string;
  private readonly timeoutMs: number;
  private readonly getServiceToken: (caller?: AuthClaims) => Promise<string>;

  constructor(options: McpDbClientOptions) {
    this.url = options.url;
    this.timeoutMs = options.timeoutMs;
    this.getServiceToken = options.getServiceToken;
  }

  public async consultar(sql: string, limite: number, caller?: AuthClaims): Promise<DbQueryResult> {
    let token: string;
    try {
      token = await this.getServiceToken(caller);
    } catch (err) {
      throw new DatabaseMcpError(
        `No se pudo emitir el token de servicio para base-datos-mcp: ${err instanceof Error ? err.message : String(err)}`,
        err,
      );
    }

    const abortController = new AbortController();
    const timer = setTimeout(() => {
      abortController.abort(new Error(`Timeout de ${this.timeoutMs}ms alcanzado`));
    }, this.timeoutMs);

    const transport = new StreamableHTTPClientTransport(new URL(this.url), {
      requestInit: {
        headers: {
          Authorization: `Bearer ${token}`,
        },
        signal: abortController.signal,
      },
    });

    const client = new Client({
      name: 'marketing-mcp-db-client',
      version: '0.1.0',
    });

    try {
      await withTimeout(
        (async () => {
          await client.connect(transport);
        })(),
        this.timeoutMs,
        `Timeout conectando con base-datos-mcp (${this.url}) tras ${this.timeoutMs}ms.`,
      );

      const toolResult = await withTimeout(
        client.callTool({
          name: 'consultar',
          arguments: { sql, limite },
        }),
        this.timeoutMs,
        `Timeout ejecutando tool "consultar" en base-datos-mcp tras ${this.timeoutMs}ms.`,
      );

      if (toolResult.isError === true) {
        const errorText = extractTextFromContent(toolResult.content) ?? 'Error desconocido en base-datos-mcp.';
        throw new DatabaseMcpError(`base-datos-mcp rechazo la consulta: ${errorText}`);
      }

      if (toolResult.structuredContent !== undefined) {
        return parseRawDbPayload(toolResult.structuredContent, limite);
      }

      const jsonText = extractTextFromContent(toolResult.content);
      if (jsonText === null) {
        throw new DatabaseMcpError('base-datos-mcp devolvio una respuesta vacia.');
      }

      let parsed: unknown;
      try {
        parsed = JSON.parse(jsonText);
      } catch (err) {
        throw new DatabaseMcpError('base-datos-mcp devolvio texto que no es JSON valido.', err);
      }

      return parseRawDbPayload(parsed, limite);
    } catch (err) {
      if (err instanceof DatabaseMcpError) {
        throw err;
      }
      throw new DatabaseMcpError(
        `Fallo la comunicacion con base-datos-mcp: ${err instanceof Error ? err.message : String(err)}`,
        err,
      );
    } finally {
      clearTimeout(timer);
      try {
        await client.close();
      } catch {
        // Ignorar errores de cierre para no enmascarar el resultado principal.
      }
    }
  }

  public async queryObjects(
    sql: string,
    limite: number,
    caller?: AuthClaims,
  ): Promise<DbQueryObjectsResult> {
    const result = await this.consultar(sql, limite, caller);
    const rows: Record<string, unknown>[] = result.filas.map((fila) => {
      const rowObject: Record<string, unknown> = {};
      for (let i = 0; i < result.columnas.length; i += 1) {
        const colName = result.columnas[i];
        if (colName !== undefined) {
          rowObject[colName] = fila[i] ?? null;
        }
      }
      return rowObject;
    });

    return {
      rows,
      truncado: result.truncado,
      numFilas: result.numFilas,
      limiteAplicado: result.limiteAplicado,
    };
  }
}
