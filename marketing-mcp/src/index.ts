import { bootstrapMarketingRuntime, createMarketingHttpApp } from './app.js';
import { loadConfig } from './config/env.js';

async function main(): Promise<void> {
  const config = loadConfig();
  const runtime = await bootstrapMarketingRuntime(config);
  const app = createMarketingHttpApp(config, runtime);

  const churnMeta = runtime.services.churnModel.getMetadataOrNull();
  const rulesMeta = runtime.services.associationRules.getMetadataOrNull();

  const churnStatus = churnMeta
    ? `cargado (v${churnMeta.version}, corte ${churnMeta.fecha_corte})`
    : 'modo degradado (sin artefactos)';
  const rulesStatus = rulesMeta
    ? `cargado (v${rulesMeta.version}, corte ${rulesMeta.fecha_corte}, ${rulesMeta.total_reglas} reglas)`
    : 'modo degradado (sin artefactos)';

  const server = app.listen(config.port, config.host, () => {
    console.info(
      `marketing-mcp escuchando en http://${config.host}:${config.port}${config.mcpPath} | abandono: ${churnStatus} | reglas: ${rulesStatus}`,
    );
  });

  let shuttingDown = false;
  const shutdown = (signal: NodeJS.Signals): void => {
    if (shuttingDown) {
      return;
    }
    shuttingDown = true;
    runtime.unsubscribeDbChanges();
    server.close((err) => {
      if (err) {
        console.error(`Error al cerrar marketing-mcp tras ${signal}: ${err.message}`);
        process.exit(1);
      }
      process.exit(0);
    });
  };

  process.on('SIGINT', () => shutdown('SIGINT'));
  process.on('SIGTERM', () => shutdown('SIGTERM'));
}

main().catch((err: unknown) => {
  const detail = err instanceof Error ? err.message : String(err);
  console.error(`Error fatal al iniciar marketing-mcp: ${detail}`);
  process.exit(1);
});
