-- === CONSULTA 1 - RANGO EFECTIVO DE FECHAS ===
-- trae la fecha inicial y la fecha de corte efectivas de las ventas para todo el pipeline
SELECT
    GREATEST(MIN(fecha)::date, COALESCE(CAST(:fi AS date), MIN(fecha)::date)) AS f_ini,
    LEAST(MAX(fecha)::date, COALESCE(CAST(:fc AS date), MAX(fecha)::date)) AS f_fin
FROM farmacia.venta;

-- === CONSULTA 2 - BROTES DE GRIPE POR REGION ===
WITH ventas_sem AS (
    SELECT
        v.sucursal_id,
        date_trunc('week', v.fecha)::date AS semana_inicio,
        COALESCE(SUM(dv.cantidad) FILTER (
            WHERE translate(lower(p.categoria), 'áéíóú', 'aeiou') IN ('antigripal', 'analgesico')
        ), 0)::int AS unidades_gripe,
        COALESCE(SUM(dv.cantidad * dv.precio_unitario * (1 - dv.descuento / 100.0)) FILTER (
            WHERE translate(lower(p.categoria), 'áéíóú', 'aeiou') IN ('antigripal', 'analgesico')
        ), 0)::float AS monto_gripe
    FROM farmacia.venta v
    JOIN farmacia.detalle_venta dv ON dv.venta_id = v.venta_id
    JOIN farmacia.producto p ON p.producto_id = dv.producto_id
    WHERE v.fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2
)
-- trae las unidades y monto semanal de antigripales y analgésicos por sucursal junto con los casos de ira de su región
SELECT
    s.sucursal_id, s.nombre AS sucursal, s.region,
    re.semana_inicio, re.casos_ira,
    COALESCE(vs.unidades_gripe, 0) AS unidades_gripe,
    COALESCE(vs.monto_gripe, 0.0) AS monto_gripe
FROM farmacia.sucursal s
JOIN farmacia.reporte_epidemiologico re ON re.region = s.region
LEFT JOIN ventas_sem vs ON vs.sucursal_id = s.sucursal_id AND vs.semana_inicio = re.semana_inicio
WHERE re.semana_inicio BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
ORDER BY s.sucursal_id, re.semana_inicio;

-- === CONSULTA 3 - DESABASTO DE LABORATORIO Y SUSTITUCION POR GENERICO ===
WITH semanas AS (
    SELECT DISTINCT date_trunc('week', fecha)::date AS semana_inicio
    FROM farmacia.venta
    WHERE fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
),
pares AS (
    SELECT
        pm.producto_id AS id_marca, pm.nombre AS prod_marca, lm.nombre AS lab_marca,
        pg.producto_id AS id_gen, pg.nombre AS prod_gen, pm.principio_activo
    FROM farmacia.producto pm
    JOIN farmacia.laboratorio lm ON lm.laboratorio_id = pm.laboratorio_id AND lm.tipo = 'marca'
    JOIN farmacia.producto pg ON translate(lower(trim(pg.principio_activo)), 'áéíóú', 'aeiou')
                              = translate(lower(trim(pm.principio_activo)), 'áéíóú', 'aeiou')
    JOIN farmacia.laboratorio lg ON lg.laboratorio_id = pg.laboratorio_id AND lg.tipo = 'generico'
    WHERE lower(trim(pm.principio_activo)) NOT IN ('no aplica', 'n/a', '')
),
ventas_p AS (
    SELECT dv.producto_id, date_trunc('week', v.fecha)::date AS semana_inicio,
           SUM(dv.cantidad)::int AS uds,
           SUM(dv.cantidad * dv.precio_unitario * (1 - dv.descuento / 100.0))::float AS monto
    FROM farmacia.venta v
    JOIN farmacia.detalle_venta dv ON dv.venta_id = v.venta_id
    WHERE v.fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2
),
inv_p AS (
    SELECT producto_id, date_trunc('week', fecha)::date AS semana_inicio,
           SUM(existencias)::int AS stock_total
    FROM farmacia.inventario
    WHERE fecha BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2
),
abast_p AS (
    SELECT producto_id, date_trunc('week', fecha_pedido)::date AS semana_inicio,
           COUNT(*) FILTER (WHERE estado IN ('no_surtido', 'parcial'))::int AS pedidos_fallidos
    FROM farmacia.abastecimiento
    WHERE fecha_pedido BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2
)
-- trae las ventas semanales de cada producto de marca frente a su genérico del mismo principio activo junto con el inventario y pedidos fallidos de la marca
SELECT
    p.id_marca, p.prod_marca, p.lab_marca, p.id_gen, p.prod_gen, p.principio_activo,
    s.semana_inicio,
    COALESCE(vm.uds, 0) AS uds_marca, COALESCE(vm.monto, 0.0) AS monto_marca,
    COALESCE(vg.uds, 0) AS uds_gen,   COALESCE(vg.monto, 0.0) AS monto_gen,
    im.stock_total AS stock_marca,
    COALESCE(am.pedidos_fallidos, 0) AS pedidos_fallidos
FROM pares p
CROSS JOIN semanas s
LEFT JOIN ventas_p vm ON vm.producto_id = p.id_marca AND vm.semana_inicio = s.semana_inicio
LEFT JOIN ventas_p vg ON vg.producto_id = p.id_gen   AND vg.semana_inicio = s.semana_inicio
LEFT JOIN inv_p im    ON im.producto_id = p.id_marca AND im.semana_inicio = s.semana_inicio
LEFT JOIN abast_p am  ON am.producto_id = p.id_marca AND am.semana_inicio = s.semana_inicio
ORDER BY p.id_marca, s.semana_inicio;

-- === CONSULTA 4 - PROMOCIONES ===
WITH semanas AS (
    SELECT DISTINCT date_trunc('week', fecha)::date AS semana_inicio
    FROM farmacia.venta
    WHERE fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
),
promos AS (
    SELECT
        pr.promocion_id, pr.nombre AS promocion, pr.producto_id,
        COALESCE(p.nombre, pr.categoria) AS objetivo,
        translate(lower(trim(COALESCE(p.categoria, pr.categoria, ''))), 'áéíóú', 'aeiou') AS cat_norm,
        pr.sucursal_id, pr.fecha_inicio, pr.fecha_fin, pr.descuento_pct::float AS descuento_pct
    FROM farmacia.promocion pr
    LEFT JOIN farmacia.producto p ON p.producto_id = pr.producto_id
),
ventas_sem AS (
    SELECT
        date_trunc('week', v.fecha)::date AS semana_inicio, v.sucursal_id, dv.producto_id,
        translate(lower(trim(p.categoria)), 'áéíóú', 'aeiou') AS cat_norm,
        SUM(dv.cantidad)::int AS unidades,
        SUM(dv.cantidad * dv.precio_unitario * (1 - dv.descuento / 100.0))::float AS monto_neto
    FROM farmacia.venta v
    JOIN farmacia.detalle_venta dv ON dv.venta_id = v.venta_id
    JOIN farmacia.producto p ON p.producto_id = dv.producto_id
    WHERE v.fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2, 3, 4
)
-- trae las unidades y monto neto semanal del producto o categoría en promoción indicando en qué semanas estuvo activa
SELECT
    pr.promocion_id, pr.promocion, pr.objetivo, pr.fecha_inicio, pr.fecha_fin, pr.descuento_pct,
    s.semana_inicio,
    (s.semana_inicio <= pr.fecha_fin AND (s.semana_inicio + 6) >= pr.fecha_inicio) AS en_promo,
    COALESCE(SUM(vs.unidades), 0)::int AS unidades,
    COALESCE(SUM(vs.monto_neto), 0.0)::float AS monto_neto
FROM promos pr
CROSS JOIN semanas s
LEFT JOIN ventas_sem vs
       ON vs.semana_inicio = s.semana_inicio
      AND (pr.sucursal_id IS NULL OR vs.sucursal_id = pr.sucursal_id)
      AND ((pr.producto_id IS NOT NULL AND vs.producto_id = pr.producto_id)
           OR (pr.producto_id IS NULL AND vs.cat_norm = pr.cat_norm))
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8
ORDER BY pr.promocion_id, s.semana_inicio;

-- === CONSULTA 5 - CAMBIO EN UNA SUCURSAL ===
WITH semanas AS (
    SELECT DISTINCT date_trunc('week', fecha)::date AS semana_inicio
    FROM farmacia.venta
    WHERE fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
),
ventas_suc AS (
    SELECT
        v.sucursal_id,
        date_trunc('week', v.fecha)::date AS semana_inicio,
        SUM(dv.cantidad)::int AS unidades,
        SUM(dv.cantidad * dv.precio_unitario * (1 - dv.descuento / 100.0))::float AS monto
    FROM farmacia.venta v
    JOIN farmacia.detalle_venta dv ON dv.venta_id = v.venta_id
    WHERE v.fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2
)
-- trae las unidades y monto total vendido por semana en cada sucursal cruzado con los eventos registrados de la sucursal
SELECT
    s.sucursal_id, s.nombre AS sucursal, s.region, sem.semana_inicio,
    COALESCE(vs.unidades, 0) AS unidades,
    COALESCE(vs.monto, 0.0) AS monto,
    ev.tipo AS tipo_evento, ev.descripcion AS descripcion_evento
FROM farmacia.sucursal s
CROSS JOIN semanas sem
LEFT JOIN ventas_suc vs ON vs.sucursal_id = s.sucursal_id AND vs.semana_inicio = sem.semana_inicio
LEFT JOIN farmacia.evento_sucursal ev
       ON ev.sucursal_id = s.sucursal_id
      AND ev.fecha_inicio <= (sem.semana_inicio + 6)
      AND COALESCE(ev.fecha_fin, CAST(:fc AS date)) >= sem.semana_inicio
ORDER BY s.sucursal_id, sem.semana_inicio;

-- === CONSULTA 6 - PANEL SEMANAL PARA ENTRENAR MODELOS ===
WITH limites AS (
    SELECT CAST(:fi AS date) AS min_f, CAST(:fc AS date) AS max_f
),
semanas AS (
    SELECT gs::date AS semana_inicio
    FROM limites lf,
    LATERAL generate_series(
        date_trunc('week', lf.min_f)::date,
        date_trunc('week', lf.max_f)::date,
        interval '1 week'
    ) AS gs
    WHERE gs::date >= lf.min_f AND (gs::date + 6) <= lf.max_f
),
ventas_sem AS (
    SELECT v.sucursal_id, dv.producto_id, date_trunc('week', v.fecha)::date AS semana_inicio,
           SUM(dv.cantidad)::int AS unidades
    FROM farmacia.venta v
    JOIN farmacia.detalle_venta dv ON dv.venta_id = v.venta_id
    WHERE v.fecha::date BETWEEN CAST(:fi AS date) AND CAST(:fc AS date)
    GROUP BY 1, 2, 3
),
inv_sem AS (
    SELECT sucursal_id, producto_id, date_trunc('week', fecha)::date AS semana_inicio,
           MIN(existencias)::int AS existencias_foto
    FROM farmacia.inventario
    WHERE fecha <= CAST(:fc AS date)
    GROUP BY 1, 2, 3
)
-- trae el panel semanal por producto y sucursal con ventas, casos de ira, inventario, descuento promocional y estado de apertura para entrenar los modelos
SELECT
    sem.semana_inicio,
    s.sucursal_id, s.nombre AS sucursal, s.region, s.estado AS estado_sucursal,
    p.producto_id, p.nombre AS producto, p.categoria, p.principio_activo,
    l.tipo AS tipo_lab, p.precio_venta::float AS precio_venta, p.costo::float AS costo, p.requiere_receta,
    COALESCE(vs.unidades, 0) AS unidades,
    COALESCE(re.casos_ira, 0) AS casos_ira,
    ins.existencias_foto,
    COALESCE((
        SELECT MAX(pr.descuento_pct)::float
        FROM farmacia.promocion pr
        WHERE pr.fecha_inicio <= (sem.semana_inicio + 6)
          AND pr.fecha_fin >= sem.semana_inicio
          AND (pr.sucursal_id IS NULL OR pr.sucursal_id = s.sucursal_id)
          AND (pr.producto_id = p.producto_id OR (
              pr.producto_id IS NULL
              AND translate(lower(trim(pr.categoria)), 'áéíóú', 'aeiou')
                  = translate(lower(trim(p.categoria)), 'áéíóú', 'aeiou')
          ))
    ), 0.0) AS descuento_promo,
    CASE WHEN EXISTS (
        SELECT 1 FROM farmacia.evento_sucursal es
        WHERE es.sucursal_id = s.sucursal_id
          AND es.tipo IN ('cierre_temporal', 'remodelacion')
          AND es.fecha_inicio <= (sem.semana_inicio + 6)
          AND COALESCE(es.fecha_fin, CAST(:fc AS date)) >= sem.semana_inicio
    ) THEN 0.0 ELSE 1.0 END AS sucursal_abierta
FROM semanas sem
CROSS JOIN farmacia.sucursal s
CROSS JOIN farmacia.producto p
JOIN farmacia.laboratorio l ON l.laboratorio_id = p.laboratorio_id
LEFT JOIN ventas_sem vs ON vs.sucursal_id = s.sucursal_id AND vs.producto_id = p.producto_id AND vs.semana_inicio = sem.semana_inicio
LEFT JOIN inv_sem ins   ON ins.sucursal_id = s.sucursal_id AND ins.producto_id = p.producto_id AND ins.semana_inicio = sem.semana_inicio
LEFT JOIN farmacia.reporte_epidemiologico re ON re.region = s.region AND re.semana_inicio = sem.semana_inicio
ORDER BY p.producto_id, s.sucursal_id, sem.semana_inicio;

-- === CONSULTA 7 - PROMOCIONES VIGENTES O FUTURAS PARA PRONOSTICO ===
-- trae las promociones vigentes o programadas desde la fecha de corte para aplicarlas al pronóstico de 4 semanas
SELECT producto_id, categoria, sucursal_id, fecha_inicio, fecha_fin, descuento_pct::float
FROM farmacia.promocion
WHERE fecha_fin >= CAST(:fc AS date);

-- === CONSULTA 8 - EVENTOS DE CIERRE FUTUROS PARA PRONOSTICO ===
-- trae los cierres temporales o remodelaciones vigentes desde la fecha de corte para reflejar sucursales cerradas en el pronóstico
SELECT sucursal_id, fecha_inicio, fecha_fin
FROM farmacia.evento_sucursal
WHERE tipo IN ('cierre_temporal', 'remodelacion')
  AND COALESCE(fecha_fin, '2999-12-31') >= CAST(:fc AS date);

-- === CONSULTA 9 - INVENTARIO ACTUAL POR PRODUCTO Y SUCURSAL ===
-- trae las últimas existencias registradas de cada producto en cada sucursal hasta la fecha de corte para calcular las compras
SELECT DISTINCT ON (producto_id, sucursal_id)
    producto_id, sucursal_id, existencias
FROM farmacia.inventario
WHERE fecha <= CAST(:fc AS date)
ORDER BY producto_id, sucursal_id, fecha DESC;

-- === CONSULTA 10 - PEDIDOS FALLIDOS DE ABASTECIMIENTO POR PRODUCTO ===
-- trae el conteo de pedidos no surtidos o parciales por producto hasta la fecha de corte para justificar la decisión de reforzar genéricos
SELECT producto_id, COUNT(*)::int AS fallos
FROM farmacia.abastecimiento
WHERE fecha_pedido <= CAST(:fc AS date)
  AND estado IN ('no_surtido', 'parcial')
GROUP BY 1;
