import type {
  AtRiskCustomersOutput,
  CampaignProposal,
  ChurnPredictionOutput,
  CustomerSegmentResult,
  EvaluateKResult,
  RelatedProductsOutput,
  SegmentationState,
  SegmentProfile,
} from '../domain/types.js';

export function mapEvaluateKOutput(result: EvaluateKResult): Record<string, unknown> {
  return {
    k_min: result.kMin,
    k_max_solicitado: result.kMaxSolicitado,
    k_max_efectivo: result.kMaxEfectivo,
    total_clientes_activos: result.totalClientesActivos,
    fecha_corte_datos: result.fechaCorteDatos,
    variables: result.variables,
    filas: result.filas.map((row) => ({
      k: row.k,
      inercia: row.inercia,
      silueta: row.silueta,
      tamano_minimo: row.tamanoMinimo,
      tamano_maximo: row.tamanoMaximo,
      score_codo_norm: row.scoreCodoNorm,
      score_silueta_norm: row.scoreSiluetaNorm,
      score_combinado: row.scoreCombinado,
      degenerado: row.degenerado,
    })),
    k_codo: result.kCodo,
    k_max_silueta: result.kMaxSilueta,
    k_sugerido: result.kSugerido,
    justificacion: result.justificacion,
  };
}

export function mapSegmentationOutput(state: SegmentationState): Record<string, unknown> {
  return {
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
      centroide_original: seg.centroideOriginal,
      centroide_zscore: seg.centroideZScore,
      distancia_media_centroide: seg.distanciaMediaCentroide,
    })),
  };
}

export function mapSegmentProfileOutput(profile: SegmentProfile): Record<string, unknown> {
  return {
    segmento_id: profile.segmentoId,
    nombre: profile.nombre,
    arquetipo: profile.arquetipo,
    tamano: profile.tamano,
    porcentaje_clientes: profile.porcentajeClientes,
    recencia_promedio: profile.recenciaPromedio,
    frecuencia_promedio: profile.frecuenciaPromedio,
    monto_promedio: profile.montoPromedio,
    ticket_promedio: profile.ticketPromedio,
    uso_promociones_promedio: profile.usoPromocionesPromedio,
    diversidad_categorias_promedio: profile.diversidadCategoriasPromedio,
    concentracion_sucursal_promedio: profile.concentracionSucursalPromedio,
    porcentaje_afiliados_lealtad: profile.porcentajeAfiliadosLealtad,
    porcentaje_correo_disponible: profile.porcentajeCorreoDisponible,
    distancia_media_centroide: profile.distanciaMediaCentroide,
    centroide_original: profile.centroideOriginal,
    centroide_zscore: profile.centroideZScore,
    categorias_principales: profile.categoriasPrincipales,
    sucursales_principales: profile.sucursalesPrincipales,
    regiones_principales: profile.regionesPrincipales,
    top_productos: profile.topProductos.map((p) => ({
      producto_id: p.productoId,
      nombre: p.nombre,
      presentacion: p.presentacion,
      categoria: p.categoria,
      unidades: p.unidades,
      gasto: p.gasto,
    })),
  };
}

export function mapCustomerSegmentOutput(result: CustomerSegmentResult): Record<string, unknown> {
  const out: Record<string, unknown> = {
    status: result.status,
    cliente_id: result.clienteId,
    segmentacion_id: result.segmentacionId,
    mensaje: result.mensaje,
  };
  if (result.nombre !== null) {
    out.nombre = result.nombre;
  }
  if (result.segmentoId !== null) {
    out.segmento_id = result.segmentoId;
  }
  if (result.segmentoNombre !== null) {
    out.segmento_nombre = result.segmentoNombre;
  }
  if (result.distanciaCentroide !== null) {
    out.distancia_centroide = result.distanciaCentroide;
  }
  if (result.distanciaMediaCluster !== null) {
    out.distancia_media_cluster = result.distanciaMediaCluster;
  }
  return out;
}

export function mapChurnPredictionOutput(result: ChurnPredictionOutput): Record<string, unknown> {
  const out: Record<string, unknown> = {
    status: result.status,
    cliente_id: result.clienteId,
    umbral: result.umbral,
    horizonte_dias: result.horizonteDias,
    top_variables: result.topVariables.map((item) => ({
      variable: item.variable,
      valor_cliente: item.valorCliente,
      media_entrenamiento: item.mediaEntrenamiento,
      delta_probabilidad: item.deltaProbabilidad,
      impacto_absoluto: item.impactoAbsoluto,
      direccion: item.direccion,
    })),
    modelo_version: result.modeloVersion,
    fecha_corte: result.fechaCorte,
    mensaje: result.mensaje,
  };
  if (result.nombre !== null) {
    out.nombre = result.nombre;
  }
  if (result.probabilidad !== null) {
    out.probabilidad = result.probabilidad;
  }
  if (result.superaUmbral !== null) {
    out.supera_umbral = result.superaUmbral;
  }
  return out;
}

export function mapAtRiskCustomersOutput(result: AtRiskCustomersOutput): Record<string, unknown> {
  const out: Record<string, unknown> = {
    total_evaluados: result.totalEvaluados,
    total_sobre_umbral: result.totalSobreUmbral,
    umbral: result.umbral,
    horizonte_dias: result.horizonteDias,
    segmentacion_activa: result.segmentacionActiva,
    clientes: result.clientes.map((entry) => {
      const mapped: Record<string, unknown> = {
        cliente_id: entry.clienteId,
        nombre: entry.nombre,
        probabilidad: entry.probabilidad,
        supera_umbral: entry.superaUmbral,
        segmento_nombre: entry.segmentoNombre,
        recencia_dias: entry.recenciaDias,
        frecuencia_compras: entry.frecuenciaCompras,
        monto_total: entry.montoTotal,
      };
      if (entry.segmentoId !== null) {
        mapped.segmento_id = entry.segmentoId;
      }
      return mapped;
    }),
    modelo_version: result.modeloVersion,
    fecha_corte: result.fechaCorte,
  };
  if (result.segmentoFiltrado !== null) {
    out.segmento_filtrado = result.segmentoFiltrado;
  }
  return out;
}

export function mapRelatedProductsOutput(result: RelatedProductsOutput): Record<string, unknown> {
  const out: Record<string, unknown> = {
    producto_consultado: result.productoConsultado,
    rol_consultante: result.rolConsultante,
    recomendaciones: result.recomendaciones.map((item) => {
      const mapped: Record<string, unknown> = {
        producto_id: item.productoId,
        nombre: item.nombre,
        presentacion: item.presentacion,
        support: item.support,
        confidence: item.confidence,
        lift: item.lift,
        nivel_regla: item.nivelRegla,
        antecedentes_regla: item.antecedentesRegla,
      };
      if (item.categoria !== null) {
        mapped.categoria = item.categoria;
      }
      if (item.precioVenta !== null) {
        mapped.precio_venta = item.precioVenta;
      }
      if (item.requiereReceta !== null) {
        mapped.requiere_receta = item.requiereReceta;
      }
      if (item.existenciasAbiertas !== null) {
        mapped.existencias_abiertas = item.existenciasAbiertas;
      }
      if (item.disponible !== null) {
        mapped.disponible = item.disponible;
      }
      return mapped;
    }),
    excluidos_por_politica_cliente: result.excluidosPorPoliticaCliente,
    modelo_version: result.modeloVersion,
    fecha_corte: result.fechaCorte,
  };
  if (result.productoResuelto !== null) {
    out.producto_resuelto = {
      producto_id: result.productoResuelto.producto_id,
      nombre: result.productoResuelto.nombre,
      presentacion: result.productoResuelto.presentacion,
    };
  }
  if (result.advertencia !== null) {
    out.advertencia = result.advertencia;
  }
  return out;
}

export function mapCampaignProposalBody(proposal: CampaignProposal): Record<string, unknown> {
  const out: Record<string, unknown> = {
    objetivo: proposal.objetivo,
    canal: proposal.canal,
    justificacion_canal: proposal.justificacionCanal,
    descuento_pct: proposal.descuentoPct,
    estrategia_descuento: proposal.estrategiaDescuento,
    solo_adherencia_sin_descuento: proposal.soloAdherenciaSinDescuento,
    productos: proposal.productos.map((prod) => {
      const mapped: Record<string, unknown> = {
        producto_id: prod.productoId,
        nombre: prod.nombre,
        presentacion: prod.presentacion,
        categoria: prod.categoria,
        precio_venta: prod.precioVenta,
        costo: prod.costo,
        margen_pct: prod.margenPct,
        requiere_receta: prod.requiereReceta,
        existencias_abiertas: prod.existenciasAbiertas,
        descuento_sugerido_pct: prod.descuentoSugeridoPct,
        origen: prod.origen,
      };
      if (prod.notaClinica !== null) {
        mapped.nota_clinica = prod.notaClinica;
      }
      return mapped;
    }),
    mensaje: proposal.mensaje,
    metrica_exito: proposal.metricaExito,
    justificacion_perfil: proposal.justificacionPerfil,
  };
  if (proposal.modeloReglasVersion !== null) {
    out.modelo_reglas_version = proposal.modeloReglasVersion;
  }
  if (proposal.modeloReglasFechaCorte !== null) {
    out.modelo_reglas_fecha_corte = proposal.modeloReglasFechaCorte;
  }
  return out;
}

export function mapCampaignProposalOutput(proposal: CampaignProposal): Record<string, unknown> {
  return {
    segmento_id: proposal.segmentoId,
    segmento_nombre: proposal.segmentoNombre,
    ...mapCampaignProposalBody(proposal),
  };
}
