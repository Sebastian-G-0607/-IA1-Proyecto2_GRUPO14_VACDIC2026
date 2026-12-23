import type {
  AssociationRule,
  CampaignProductItem,
  CampaignProposal,
  ProductCatalogItem,
  SegmentProfile,
} from './types.js';
import { roundTo } from './utils.js';

const RX_CLINICAL_NOTE = 'Medicamento sujeto a prescripcion: excluido de descuento promocional';
const MAX_CAMPAIGN_PRODUCTS = 4;

interface ArchetypeCandidate {
  arquetipo: string;
  score: number;
}

export function inferSegmentNameAndArchetype(
  centroideZScore: Readonly<Record<string, number>>,
  categoriaPreferida: string | null,
): { arquetipo: string; nombre: string } {
  const recencia = centroideZScore['recencia_dias'] ?? 0;
  const frecuencia = centroideZScore['frecuencia_compras'] ?? 0;
  const monto = centroideZScore['monto_total'] ?? 0;
  const ticket = centroideZScore['ticket_promedio'] ?? 0;
  const promociones = centroideZScore['uso_promociones_pct'] ?? 0;
  const diversidad = centroideZScore['diversidad_categorias'] ?? 0;
  const concentracion = centroideZScore['concentracion_sucursal_pct'] ?? 0;

  const candidates: ArchetypeCandidate[] = [];

  if (recencia >= 0.5) {
    const dormancyBonus = frecuencia < 0 ? Math.min(0.4, -frecuencia * 0.3) : 0;
    candidates.push({
      arquetipo: 'En enfriamiento',
      score: recencia + dormancyBonus,
    });
  }

  if (monto >= 0.55 || ticket >= 0.6) {
    const valueScore = Math.max(monto, ticket) + (monto >= 0.5 && ticket >= 0.5 ? 0.25 : 0);
    candidates.push({
      arquetipo: 'Alto valor',
      score: valueScore,
    });
  }

  if (frecuencia >= 0.4 && recencia <= 0.1) {
    const loyaltyScore = (frecuencia + Math.max(0, -recencia)) * 0.7;
    candidates.push({
      arquetipo: 'Fieles recurrentes',
      score: loyaltyScore,
    });
  }

  if (promociones >= 0.55) {
    candidates.push({
      arquetipo: 'Sensibles a promociones',
      score: promociones,
    });
  }

  if (diversidad >= 0.55) {
    candidates.push({
      arquetipo: 'Exploradores multicategoria',
      score: diversidad,
    });
  }

  if (candidates.length === 0 && concentracion >= 0.75) {
    candidates.push({
      arquetipo: 'Habituales de sucursal',
      score: concentracion,
    });
  }

  let arquetipo = 'Compradores regulares';
  if (candidates.length > 0) {
    candidates.sort((a, b) => b.score - a.score);
    const best = candidates[0];
    if (best) {
      arquetipo = best.arquetipo;
    }
  }

  const cleanCategory = categoriaPreferida?.trim() ?? '';
  const nombre = cleanCategory.length > 0 ? `${arquetipo} · ${cleanCategory}` : arquetipo;

  return { arquetipo, nombre };
}

function deriveObjective(segment: SegmentProfile, requestedObjetivo?: string): string {
  const custom = requestedObjetivo?.trim();
  if (custom && custom.length > 0) {
    return custom;
  }

  switch (segment.arquetipo) {
    case 'En enfriamiento':
      return 'Reactivacion y retencion de clientes con recencia elevada';
    case 'Alto valor':
      return 'Fidelizacion prioritaria y retencion de clientes de alto valor';
    case 'Fieles recurrentes':
      return 'Venta cruzada y consolidacion de recurrencia';
    case 'Sensibles a promociones':
      return 'Incremento de volumen y ticket mediante ofertas protegidas por margen';
    case 'Exploradores multicategoria':
      return 'Profundizacion de canasta y recompra multicategoria';
    case 'Habituales de sucursal':
      return 'Consolidacion de compra en sucursal habitual y ampliacion de canasta';
    default:
      return 'Incremento de frecuencia de compra y ampliacion de canasta';
  }
}

interface CandidateSeed {
  item: ProductCatalogItem;
  origen: 'segmento' | 'regla_asociacion';
}

function computeUnitMarginPct(item: ProductCatalogItem): number {
  if (item.precioVenta <= 0) {
    return 0;
  }
  return ((item.precioVenta - item.costo) / item.precioVenta) * 100;
}

function selectCandidateProducts(
  segment: SegmentProfile,
  catalog: readonly ProductCatalogItem[],
  associationRules?: readonly AssociationRule[],
): CandidateSeed[] {
  const inStockCatalog = new Map<number, ProductCatalogItem>();
  for (const item of catalog) {
    if (item.existenciasAbiertas > 0) {
      inStockCatalog.set(item.productoId, item);
    }
  }

  const segmentMatches: CandidateSeed[] = [];
  const segmentProductIds = new Set<number>();
  for (const topProd of segment.topProductos) {
    segmentProductIds.add(topProd.productoId);
    const catalogItem = inStockCatalog.get(topProd.productoId);
    if (catalogItem && !segmentMatches.some((c) => c.item.productoId === catalogItem.productoId)) {
      segmentMatches.push({ item: catalogItem, origen: 'segmento' });
    }
  }

  const ruleConsequents: Array<{
    item: ProductCatalogItem;
    lift: number;
    confidence: number;
    support: number;
  }> = [];

  if (associationRules && associationRules.length > 0 && segmentProductIds.size > 0) {
    const bestRuleByProduct = new Map<
      number,
      { item: ProductCatalogItem; lift: number; confidence: number; support: number }
    >();

    for (const rule of associationRules) {
      const matchesSegment = rule.antecedents.some((ant) => segmentProductIds.has(ant.producto_id));
      if (!matchesSegment) {
        continue;
      }

      for (const cons of rule.consequents) {
        if (segmentProductIds.has(cons.producto_id)) {
          continue;
        }
        const catalogItem = inStockCatalog.get(cons.producto_id);
        if (!catalogItem) {
          continue;
        }

        const existing = bestRuleByProduct.get(cons.producto_id);
        const isBetter =
          !existing ||
          rule.lift > existing.lift ||
          (rule.lift === existing.lift && rule.confidence > existing.confidence) ||
          (rule.lift === existing.lift &&
            rule.confidence === existing.confidence &&
            rule.support > existing.support);

        if (isBetter) {
          bestRuleByProduct.set(cons.producto_id, {
            item: catalogItem,
            lift: rule.lift,
            confidence: rule.confidence,
            support: rule.support,
          });
        }
      }
    }

    ruleConsequents.push(
      ...[...bestRuleByProduct.values()].sort(
        (a, b) => b.lift - a.lift || b.confidence - a.confidence || b.support - a.support,
      ),
    );
  }

  const selected: CandidateSeed[] = [];
  const selectedIds = new Set<number>();

  const pushUnique = (seed: CandidateSeed): void => {
    if (selected.length >= MAX_CAMPAIGN_PRODUCTS || selectedIds.has(seed.item.productoId)) {
      return;
    }
    selectedIds.add(seed.item.productoId);
    selected.push(seed);
  };

  const initialSegmentQuota = ruleConsequents.length > 0 ? 2 : MAX_CAMPAIGN_PRODUCTS;
  for (const seed of segmentMatches.slice(0, initialSegmentQuota)) {
    pushUnique(seed);
  }

  for (const entry of ruleConsequents.slice(0, 2)) {
    pushUnique({ item: entry.item, origen: 'regla_asociacion' });
  }

  for (const seed of segmentMatches.slice(initialSegmentQuota)) {
    pushUnique(seed);
  }

  for (const entry of ruleConsequents.slice(2)) {
    pushUnique({ item: entry.item, origen: 'regla_asociacion' });
  }

  if (selected.length === 0 && inStockCatalog.size > 0) {
    const fallbackOtc = [...inStockCatalog.values()]
      .filter((item) => !item.requiereReceta)
      .sort(
        (a, b) =>
          b.existenciasAbiertas - a.existenciasAbiertas ||
          computeUnitMarginPct(b) - computeUnitMarginPct(a) ||
          a.productoId - b.productoId,
      );

    const fallbackPool =
      fallbackOtc.length > 0
        ? fallbackOtc
        : [...inStockCatalog.values()].sort(
            (a, b) => b.existenciasAbiertas - a.existenciasAbiertas || a.productoId - b.productoId,
          );

    for (const item of fallbackPool.slice(0, MAX_CAMPAIGN_PRODUCTS)) {
      pushUnique({ item, origen: 'segmento' });
    }
  }

  return selected;
}

function computeSafeOtcDiscountPct(otcItems: readonly ProductCatalogItem[]): number {
  const profitableOtc = otcItems.filter((item) => item.precioVenta > 0 && item.costo < item.precioVenta);
  if (profitableOtc.length === 0) {
    return 0;
  }

  const minOtcMargenPct = Math.min(...profitableOtc.map((item) => computeUnitMarginPct(item)));
  if (minOtcMargenPct <= 0) {
    return 0;
  }

  let discount = Math.round(Math.min(25, Math.max(5, 0.35 * minOtcMargenPct)));
  while (
    discount > 0 &&
    profitableOtc.some((item) => item.precioVenta * (1 - discount / 100) <= item.costo + 1e-9)
  ) {
    discount -= 1;
  }

  return discount;
}

function selectChannel(segment: SegmentProfile): { canal: string; justificacionCanal: string } {
  const correoPct = roundTo(segment.porcentajeCorreoDisponible, 1);
  const lealtadPct = roundTo(segment.porcentajeAfiliadosLealtad, 1);
  const topBranch = segment.sucursalesPrincipales[0]?.sucursal ?? null;
  const topBranchShare = segment.sucursalesPrincipales[0]
    ? roundTo(segment.sucursalesPrincipales[0].participacion * 100, 1)
    : null;

  const branchSummary =
    topBranch !== null && topBranchShare !== null
      ? `sucursal principal "${topBranch}" (${topBranchShare}% de participacion)`
      : 'sucursales activas';

  if (correoPct >= 60 && lealtadPct >= 60) {
    return {
      canal: 'Correo electronico y programa de lealtad',
      justificacionCanal: `El ${correoPct}% de los clientes tiene correo registrado y el ${lealtadPct}% pertenece al programa de lealtad, permitiendo activacion digital directa con respaldo en ${branchSummary}.`,
    };
  }

  if (correoPct >= 60) {
    return {
      canal: 'Correo electronico',
      justificacionCanal: `El ${correoPct}% del segmento cuenta con correo disponible (lealtad: ${lealtadPct}%), lo que hace viable una comunicacion directa personalizada.`,
    };
  }

  if (lealtadPct >= 60) {
    const canal = topBranch
      ? `Programa de lealtad y punto de venta (${topBranch})`
      : 'Programa de lealtad';
    return {
      canal,
      justificacionCanal: `La cobertura de correo es limitada (${correoPct}%), pero el ${lealtadPct}% esta afiliado al programa de lealtad con concentracion en ${branchSummary}.`,
    };
  }

  const canal = topBranch
    ? `Punto de venta en sucursal habitual (${topBranch})`
    : 'Punto de venta en sucursales activas';
  return {
    canal,
    justificacionCanal: `Baja cobertura digital (correo: ${correoPct}%, lealtad: ${lealtadPct}%), por lo que la ejecucion en caja y mostrador en ${branchSummary} maximiza el alcance real.`,
  };
}

function selectSuccessMetric(objetivo: string, soloAdherenciaSinDescuento: boolean): string {
  const lower = objetivo.toLowerCase();
  if (soloAdherenciaSinDescuento) {
    return 'Tasa de reabastecimiento puntual en 30 dias >= 25% y adopcion de citas de seguimiento en consultorio >= 15% del segmento.';
  }
  if (lower.includes('reactiv') || lower.includes('retenc')) {
    return 'Tasa de reactivacion de clientes del segmento >= 18% en 30 dias y reduccion de recencia media >= 15% manteniendo margen bruto positivo.';
  }
  if (lower.includes('cruzada') || lower.includes('canasta')) {
    return 'Incremento de ticket promedio >= 10% y conversion en productos complementarios >= 12% dentro del segmento sin erosionar el margen minimo.';
  }
  if (lower.includes('fideliz') || lower.includes('alto valor')) {
    return 'Retencion mensual del segmento >= 85% e incremento de frecuencia de compra >= 8% preservando margen bruto sobre productos OTC.';
  }
  return 'Tasa de redencion de la oferta OTC >= 15% e incremento de frecuencia de compra >= 10% en 30 dias con margen neto positivo.';
}

export function buildCampaignProposal(params: {
  segment: SegmentProfile;
  catalog: readonly ProductCatalogItem[];
  associationRules?: readonly AssociationRule[];
  rulesMetadata?: { version: string; fechaCorte: string } | null;
  objetivo?: string;
}): CampaignProposal {
  const { segment, catalog, associationRules, rulesMetadata } = params;
  const objetivo = deriveObjective(segment, params.objetivo);
  const selectedSeeds = selectCandidateProducts(segment, catalog, associationRules);

  const otcItems = selectedSeeds
    .map((seed) => seed.item)
    .filter((item) => !item.requiereReceta);
  const rxCount = selectedSeeds.filter((seed) => seed.item.requiereReceta).length;
  const soloAdherenciaSinDescuento = otcItems.length === 0;
  const descuentoPct = soloAdherenciaSinDescuento ? 0 : computeSafeOtcDiscountPct(otcItems);

  const productos: CampaignProductItem[] = selectedSeeds.map(({ item, origen }) => {
    const rawMarginPct = computeUnitMarginPct(item);
    const margenPct = roundTo(rawMarginPct, 2);

    if (item.requiereReceta) {
      return {
        productoId: item.productoId,
        nombre: item.nombre,
        presentacion: item.presentacion,
        categoria: item.categoria,
        precioVenta: item.precioVenta,
        costo: item.costo,
        margenPct,
        requiereReceta: true,
        existenciasAbiertas: item.existenciasAbiertas,
        descuentoSugeridoPct: 0,
        origen,
        notaClinica: RX_CLINICAL_NOTE,
      };
    }

    const canDiscount =
      descuentoPct > 0 &&
      item.precioVenta > 0 &&
      item.costo < item.precioVenta &&
      item.precioVenta * (1 - descuentoPct / 100) > item.costo + 1e-9;

    return {
      productoId: item.productoId,
      nombre: item.nombre,
      presentacion: item.presentacion,
      categoria: item.categoria,
      precioVenta: item.precioVenta,
      costo: item.costo,
      margenPct,
      requiereReceta: false,
      existenciasAbiertas: item.existenciasAbiertas,
      descuentoSugeridoPct: canDiscount ? descuentoPct : 0,
      origen,
      notaClinica: null,
    };
  });

  const otcDiscountedNames = productos
    .filter((p) => !p.requiereReceta && p.descuentoSugeridoPct > 0)
    .map((p) => p.nombre);
  const rxNames = productos.filter((p) => p.requiereReceta).map((p) => p.nombre);
  const primaryCategory = segment.categoriasPrincipales[0]?.categoria ?? 'su categoria habitual';

  let estrategiaDescuento: string;
  let mensaje: string;

  if (soloAdherenciaSinDescuento) {
    estrategiaDescuento =
      'Sin descuento promocional (0%): los productos prioritarios del segmento requieren receta medica o no cuentan con oferta OTC elegible. Se aplica programa de adherencia terapeutica, recordatorio de reabastecimiento y seguimiento en consultorio.';
    const productListText =
      rxNames.length > 0
        ? `sus tratamientos habituales (${rxNames.join(', ')})`
        : `sus compras habituales en ${primaryCategory}`;
    mensaje = `Le recordamos mantener al dia ${productListText} con nuestro programa de adherencia, recordatorio oportuno de reabastecimiento y seguimiento en consultorio farmaceutico.`;
  } else if (descuentoPct === 0) {
    estrategiaDescuento =
      'Sin descuento directo (0%) para proteger el margen bruto unitario de los productos OTC seleccionados; se prioriza visibilidad en canal y beneficios no monetarios del programa de lealtad.';
    const productListText = productos.map((p) => p.nombre).join(', ');
    mensaje = `Pensado para su perfil en ${primaryCategory}: consulte la disponibilidad inmediata de ${productListText} y acumule beneficios de lealtad en su proxima visita.`;
  } else {
    const otcMinMargin = Math.min(
      ...productos
        .filter((p) => !p.requiereReceta && p.descuentoSugeridoPct > 0)
        .map((p) => p.margenPct),
    );
    const rxClause =
      rxCount > 0
        ? ` Los ${rxCount} producto(s) con receta (${rxNames.join(', ')}) permanecen estrictamente en 0% de descuento y se cubren con recordatorio de adherencia.`
        : '';
    estrategiaDescuento = `Descuento comercial de ${descuentoPct}% aplicado exclusivamente a productos de venta libre (OTC), calibrado al 35% del margen minimo OTC (${roundTo(otcMinMargin, 2)}%) y acotado a [5%, 25%] manteniendo precio neto estrictamente superior al costo.${rxClause}`;
    const rxNotice =
      rxNames.length > 0
        ? ` Ademas, ofrecemos recordatorio de reabastecimiento y acompanamiento en consultorio para ${rxNames.join(', ')} (sin descuento por ser medicamentos bajo receta).`
        : '';
    mensaje = `Para su perfil en ${primaryCategory}: aproveche ${descuentoPct}% de descuento en productos de venta libre seleccionados (${otcDiscountedNames.join(', ')}), disponibles con existencia inmediata.${rxNotice}`;
  }

  const { canal, justificacionCanal } = selectChannel(segment);
  const metricaExito = selectSuccessMetric(objetivo, soloAdherenciaSinDescuento);
  const justificacionPerfil =
    `Segmento ${segment.segmentoId} (${segment.nombre}): ${segment.tamano} clientes (${roundTo(segment.porcentajeClientes, 1)}% activos), ` +
    `recencia media de ${roundTo(segment.recenciaPromedio, 1)} dias, frecuencia de ${roundTo(segment.frecuenciaPromedio, 1)} compras, ` +
    `monto acumulado promedio de ${roundTo(segment.montoPromedio, 2)}, ticket promedio de ${roundTo(segment.ticketPromedio, 2)} ` +
    `y uso de promociones de ${roundTo(segment.usoPromocionesPromedio * 100, 1)}%.`;

  return {
    segmentoId: segment.segmentoId,
    segmentoNombre: segment.nombre,
    objetivo,
    canal,
    justificacionCanal,
    descuentoPct,
    estrategiaDescuento,
    productos,
    mensaje,
    metricaExito,
    justificacionPerfil,
    soloAdherenciaSinDescuento,
    modeloReglasVersion: rulesMetadata?.version ?? null,
    modeloReglasFechaCorte: rulesMetadata?.fechaCorte ?? null,
  };
}
