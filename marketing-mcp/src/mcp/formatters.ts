import type {
  AtRiskCustomersOutput,
  CampaignProposal,
  ChurnPredictionOutput,
  RelatedProductsOutput,
  SegmentationState,
  SegmentProfile,
} from '../domain/types.js';

const TOP_CHURN_FEATURES_DISPLAY = 5;

export function formatSegmentationMarkdown(state: SegmentationState): string {
  const lines = [
    `### Segmentacion activa (${state.segmentacionId})`,
    '',
    `- **k:** ${state.k} | **Silueta:** ${state.silueta.toFixed(4)} | **Inercia (WCSS):** ${state.inercia.toFixed(2)}`,
    `- **Clientes activos:** ${state.totalClientesActivos} (sin compras: ${state.totalClientesSinCompras})`,
    `- **Fecha de corte de datos:** ${state.fechaCorteDatos}`,
    `- **Variables (${state.variables.length}):** ${state.variables.join(', ')}`,
    '',
    '| ID | Segmento | Clientes | % | Monto prom. | Frecuencia prom. | Recencia prom. |',
    '| ---: | :--- | ---: | ---: | ---: | ---: | ---: |',
  ];

  for (const seg of state.segmentos) {
    lines.push(
      `| ${seg.segmentoId} | ${seg.nombre} | ${seg.tamano} | ${seg.porcentajeClientes.toFixed(1)}% | ${seg.montoPromedio.toFixed(2)} | ${seg.frecuenciaPromedio.toFixed(2)} | ${seg.recenciaPromedio.toFixed(1)} d |`,
    );
  }

  return lines.join('\n');
}

export function formatSegmentProfileMarkdown(profile: SegmentProfile): string {
  const categorias =
    profile.categoriasPrincipales.length > 0
      ? profile.categoriasPrincipales
          .map((c) => `${c.categoria} (${(c.participacion * 100).toFixed(1)}%)`)
          .join(', ')
      : 'Sin datos';
  const sucursales =
    profile.sucursalesPrincipales.length > 0
      ? profile.sucursalesPrincipales
          .map((s) => `${s.sucursal} (${(s.participacion * 100).toFixed(1)}%)`)
          .join(', ')
      : 'Sin datos';

  return [
    `### Segmento ${profile.segmentoId}: ${profile.nombre}`,
    '',
    `- **Arquetipo:** ${profile.arquetipo}`,
    `- **Tamano:** ${profile.tamano} clientes (${profile.porcentajeClientes.toFixed(1)}% de activos)`,
    `- **RFM promedio:** recencia ${profile.recenciaPromedio.toFixed(1)} dias | frecuencia ${profile.frecuenciaPromedio.toFixed(2)} compras | monto acumulado ${profile.montoPromedio.toFixed(2)} | ticket ${profile.ticketPromedio.toFixed(2)}`,
    `- **Uso de promociones:** ${(profile.usoPromocionesPromedio * 100).toFixed(1)}% | **Diversidad de categorias:** ${profile.diversidadCategoriasPromedio.toFixed(2)}`,
    `- **Afiliados lealtad:** ${profile.porcentajeAfiliadosLealtad.toFixed(1)}% | **Correo disponible:** ${profile.porcentajeCorreoDisponible.toFixed(1)}%`,
    `- **Categorias principales:** ${categorias}`,
    `- **Sucursales principales:** ${sucursales}`,
  ].join('\n');
}

export function formatChurnPredictionMarkdown(result: ChurnPredictionOutput): string {
  const lines = [
    `### Riesgo de abandono — Cliente ${result.clienteId}${result.nombre ? ` (${result.nombre})` : ''}`,
    '',
    `- **Modelo:** v${result.modeloVersion} | **Fecha de corte:** ${result.fechaCorte} | **Horizonte:** ${result.horizonteDias} dias`,
    `- **Resultado:** ${result.mensaje}`,
  ];

  if (result.status === 'ok' && result.topVariables.length > 0) {
    lines.push(
      '',
      '| Variable | Valor cliente | Media entrenam. | Delta prob. | Direccion |',
      '| :--- | ---: | ---: | ---: | :--- |',
    );
    for (const item of result.topVariables.slice(0, TOP_CHURN_FEATURES_DISPLAY)) {
      lines.push(
        `| ${item.variable} | ${item.valorCliente.toFixed(2)} | ${item.mediaEntrenamiento.toFixed(2)} | ${item.deltaProbabilidad.toFixed(4)} | ${item.direccion} |`,
      );
    }
  }

  return lines.join('\n');
}

export function formatAtRiskCustomersMarkdown(result: AtRiskCustomersOutput): string {
  const lines = [
    '### Clientes en riesgo de abandono',
    '',
    `- **Modelo:** v${result.modeloVersion} | **Fecha de corte:** ${result.fechaCorte} | **Umbral:** ${(result.umbral * 100).toFixed(1)}% (horizonte ${result.horizonteDias} dias)`,
    `- **Evaluados:** ${result.totalEvaluados} | **Sobre umbral:** ${result.totalSobreUmbral} | **Mostrados:** ${result.clientes.length}`,
  ];

  if (result.segmentoFiltrado !== null) {
    lines.push(`- **Filtro aplicado:** segmento ${result.segmentoFiltrado}`);
  }

  if (result.clientes.length === 0) {
    lines.push('', 'No se encontraron clientes por encima del umbral de abandono.');
    return lines.join('\n');
  }

  lines.push(
    '',
    '| Cliente ID | Nombre | Probabilidad | Segmento | Recencia | Monto total |',
    '| ---: | :--- | ---: | :--- | ---: | ---: |',
  );
  for (const c of result.clientes) {
    lines.push(
      `| ${c.clienteId} | ${c.nombre} | ${(c.probabilidad * 100).toFixed(1)}% | ${c.segmentoNombre} | ${c.recenciaDias} d | ${c.montoTotal.toFixed(2)} |`,
    );
  }

  return lines.join('\n');
}

export function formatRelatedProductsMarkdown(result: RelatedProductsOutput): string {
  const resolvedLabel = result.productoResuelto
    ? `${result.productoResuelto.nombre} (${result.productoResuelto.presentacion})`
    : 'No encontrado en catalogo ni reglas';

  const lines = [
    `### Productos relacionados con "${result.productoConsultado}"`,
    '',
    `- **Producto resuelto:** ${resolvedLabel}`,
    `- **Modelo de reglas:** v${result.modeloVersion} | **Fecha de corte:** ${result.fechaCorte}`,
  ];

  if (result.recomendaciones.length === 0) {
    lines.push('', 'No se encontraron productos relacionados elegibles para esta consulta.');
  } else {
    lines.push(
      '',
      '| Producto | Presentacion | Support | Confidence | Lift | Receta | Disponible |',
      '| :--- | :--- | ---: | ---: | ---: | :---: | :---: |',
    );
    for (const item of result.recomendaciones) {
      const recetaStr = item.requiereReceta === null ? 'N/D' : item.requiereReceta ? 'Si' : 'No';
      const dispStr = item.disponible === null ? 'N/D' : item.disponible ? 'Si' : 'No';
      lines.push(
        `| ${item.nombre} | ${item.presentacion} | ${item.support.toFixed(4)} | ${item.confidence.toFixed(4)} | ${item.lift.toFixed(2)} | ${recetaStr} | ${dispStr} |`,
      );
    }
  }

  if (result.advertencia !== null) {
    lines.push('', `Nota: ${result.advertencia}`);
  }

  return lines.join('\n');
}

export function formatCampaignProposalMarkdown(proposal: CampaignProposal): string {
  const lines = [
    `### Propuesta de campana — Segmento ${proposal.segmentoId}: ${proposal.segmentoNombre}`,
    '',
    `- **Objetivo:** ${proposal.objetivo}`,
    `- **Canal:** ${proposal.canal} (${proposal.justificacionCanal})`,
    `- **Descuento OTC:** ${proposal.descuentoPct}% — ${proposal.estrategiaDescuento}`,
    `- **Mensaje:** ${proposal.mensaje}`,
    `- **Metrica de exito:** ${proposal.metricaExito}`,
    `- **Perfil:** ${proposal.justificacionPerfil}`,
  ];

  if (proposal.modeloReglasVersion !== null && proposal.modeloReglasFechaCorte !== null) {
    lines.push(
      `- **Modelo de reglas usado:** v${proposal.modeloReglasVersion} (fecha de corte: ${proposal.modeloReglasFechaCorte})`,
    );
  }

  if (proposal.productos.length > 0) {
    lines.push(
      '',
      '| Producto | Categoria | Precio | Margen | Receta | Descuento | Origen |',
      '| :--- | :--- | ---: | ---: | :---: | ---: | :--- |',
    );
    for (const p of proposal.productos) {
      lines.push(
        `| ${p.nombre} (${p.presentacion}) | ${p.categoria} | ${p.precioVenta.toFixed(2)} | ${p.margenPct.toFixed(1)}% | ${p.requiereReceta ? 'Si' : 'No'} | ${p.descuentoSugeridoPct}% | ${p.origen} |`,
      );
    }
  }

  return lines.join('\n');
}
