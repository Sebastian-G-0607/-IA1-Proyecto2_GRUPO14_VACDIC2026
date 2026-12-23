import type { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { ErrorCode, McpError } from '@modelcontextprotocol/sdk/types.js';
import { z } from 'zod';
import type { AuthClaims } from '../auth/types.js';

export function registerMarketingPrompts(server: McpServer, claims: AuthClaims): void {
  if (claims.role !== 'gerente') {
    return;
  }

  server.registerPrompt(
    'plan_de_campanas',
    {
      title: 'Plan de campanas del mes',
      description:
        'Encadena evaluar_k, segmentar_clientes, describir_segmento y proponer_campana para estructurar el plan comercial mensual.',
      argsSchema: {
        mes: z
          .string()
          .trim()
          .min(1, 'El argumento "mes" es obligatorio y no puede estar vacio.'),
      },
    },
    async ({ mes }) => {
      return {
        description: `Flujo de trabajo para elaborar el plan de campanas comerciales de ${mes}.`,
        messages: [
          {
            role: 'user',
            content: {
              type: 'text',
              text: [
                `Elabora el plan de campanas comerciales de la farmacia para el mes de ${mes} siguiendo estrictamente esta secuencia de herramientas:`,
                '1. Ejecuta `evaluar_k` para determinar el numero optimo de segmentos `k` con el metodo del codo y el coeficiente de silueta.',
                '2. Ejecuta `segmentar_clientes` usando el `k` justificado (sin asumir ningun valor fijo previo).',
                '3. Para cada segmento de `1` a `k`, ejecuta `describir_segmento` para obtener su perfil RFM, categorias, sucursales y productos principales.',
                '4. Para cada segmento de `1` a `k`, ejecuta `proponer_campana` para obtener la oferta concreta con productos en stock, canal, descuento protegido por margen (0% en medicamentos con receta), mensaje y metrica de exito.',
                `5. Integra todos los resultados en un plan ejecutivo claro para ${mes}, justificando el k elegido y resumiendo el calendario, canal y KPI de cada segmento.`,
              ].join('\n'),
            },
          },
        ],
      };
    },
  );

  server.registerPrompt(
    'explicar_segmentacion',
    {
      title: 'Explicar segmentacion a gerencia',
      description:
        'Consulta la segmentacion activa y redacta una explicacion ejecutiva sin jerga estadistica sobre el k elegido y cada segmento.',
      argsSchema: {},
    },
    async () => {
      return {
        description: 'Explicacion ejecutiva de la segmentacion actual para gerencia.',
        messages: [
          {
            role: 'user',
            content: {
              type: 'text',
              text: [
                'Consulta el recurso `marketing://segmentacion/actual` (y si no hay una segmentacion activa, indica los pasos previos con `evaluar_k` y `segmentar_clientes`).',
                'Redacta una explicacion ejecutiva dirigida a gerencia, evitando jerga estadistica innecesaria, que cubra:',
                '1. Por que se eligio ese numero de grupos `k` en terminos de claridad comercial y separacion de comportamientos.',
                '2. Que distingue a cada segmento en habitos de compra, frecuencia, gasto, uso de promociones y categorias preferidas.',
                '3. Que prioridades comerciales practicas sugiere esta segmentacion para el negocio.',
              ].join('\n'),
            },
          },
        ],
      };
    },
  );

  server.registerPrompt(
    'plan_de_retencion',
    {
      title: 'Plan de retencion de clientes en riesgo',
      description:
        'Encadena clientes_en_riesgo, describir_segmento y proponer_campana para disenar una campana de retencion global o enfocada en un segmento.',
      argsSchema: {
        segmento_id: z.string().optional(),
      },
    },
    async ({ segmento_id }) => {
      const trimmed = segmento_id?.trim() ?? '';

      if (trimmed.length > 0 && !/^[1-9]\d*$/.test(trimmed)) {
        throw new McpError(
          ErrorCode.InvalidParams,
          `El argumento "segmento_id" debe ser un entero positivo (recibido: "${segmento_id ?? ''}").`,
        );
      }

      if (trimmed.length > 0) {
        const parsedId = Number(trimmed);
        return {
          description: `Plan de retencion enfocado en el segmento ${parsedId}.`,
          messages: [
            {
              role: 'user',
              content: {
                type: 'text',
                text: [
                  `Elabora un plan de retencion enfocado exclusivamente en el segmento ${parsedId} siguiendo esta secuencia:`,
                  `1. Ejecuta \`clientes_en_riesgo\` con \`segmento_id: ${parsedId}\` para identificar los clientes de ese segmento por encima del umbral de abandono (incluye version y fecha de corte del modelo).`,
                  `2. Ejecuta \`describir_segmento\` con \`segmento_id: ${parsedId}\` para contextualizar su perfil comercial y canales de contacto.`,
                  `3. Ejecuta \`proponer_campana\` con \`segmento_id: ${parsedId}\` y \`objetivo: "retencion"\` para generar acciones concretas respetando margen y exclusion de descuentos en medicamentos con receta.`,
                  '4. Presenta un plan accionable priorizando los clientes de mayor riesgo, el canal de contacto y los indicadores de seguimiento.',
                ].join('\n'),
              },
            },
          ],
        };
      }

      return {
        description: 'Plan de retencion global priorizando los segmentos con mayor riesgo de abandono.',
        messages: [
          {
            role: 'user',
            content: {
              type: 'text',
              text: [
                'Elabora un plan global de retencion de clientes en riesgo de abandono siguiendo esta secuencia:',
                '1. Ejecuta `clientes_en_riesgo` sin filtro de segmento para identificar los clientes con mayor probabilidad de abandono por encima del umbral (reporta version y fecha de corte del modelo).',
                '2. Identifica los segmentos con mayor concentracion de clientes en riesgo y ejecuta `describir_segmento` para cada uno.',
                '3. Ejecuta `proponer_campana` con `objetivo: "retencion"` para los segmentos prioritarios, respetando la proteccion de margen y 0% de descuento en medicamentos con receta.',
                '4. Presenta un plan priorizado de retencion con acciones concretas, canales recomendados y metricas de exito.',
              ].join('\n'),
            },
          },
        ],
      };
    },
  );
}
