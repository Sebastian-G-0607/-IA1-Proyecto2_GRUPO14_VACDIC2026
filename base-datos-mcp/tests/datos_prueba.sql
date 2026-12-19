-- Datos ficticios y mínimos para probar vistas, permisos y el servidor.
-- Usan las columnas reales del esquema "farmacia" del tutor.
SET search_path = farmacia, public;

INSERT INTO laboratorio (nombre, tipo) VALUES
  ('Laboratorio Uno', 'marca'),
  ('Laboratorio Dos', 'generico');

INSERT INTO sucursal (nombre, region, fecha_apertura, estado) VALUES
  ('Sucursal Centro', 'Región A', DATE '2020-01-15', 'abierta'),
  ('Sucursal Norte', 'Región B', DATE '2021-06-01', 'abierta');

INSERT INTO producto (nombre, principio_activo, laboratorio_id, presentacion, categoria, precio_venta, costo, requiere_receta) VALUES
  ('Paracetamol 500 mg', 'paracetamol', 1, 'Caja de 10 tabletas', 'Analgésico', 12.50, 5.00, false),
  ('Ibuprofeno 400 mg', 'ibuprofeno', 2, 'Caja de 10 tabletas', 'Antiinflamatorio', 18.00, 8.00, false),
  ('Amoxicilina 500 mg', 'amoxicilina', 2, 'Caja de 12 cápsulas', 'Antibiótico', 35.00, 18.00, true),
  ('Jarabe para la tos', 'dextrometorfano', 1, 'Frasco 120 ml', 'Respiratorio', 28.00, 14.00, false);

INSERT INTO inventario (producto_id, sucursal_id, fecha, existencias) VALUES
  (1, 1, DATE '2026-12-01', 0), (1, 1, DATE '2026-12-10', 20), (1, 2, DATE '2026-12-10', 0),
  (2, 1, DATE '2026-12-10', 5), (2, 2, DATE '2026-12-01', 10), (2, 2, DATE '2026-12-10', 0),
  (3, 1, DATE '2026-12-10', 3), (3, 2, DATE '2026-12-10', 1), (4, 1, DATE '2026-12-10', 0);

INSERT INTO cliente (nombre, correo, afiliado_lealtad, fecha_registro) VALUES
  ('Cliente de Prueba Uno', 'cliente1@example.invalid', true, DATE '2026-01-10'),
  ('Cliente de Prueba Dos', 'cliente2@example.invalid', false, DATE '2026-02-10');

INSERT INTO venta (fecha, sucursal_id, cliente_id, total) VALUES
  (TIMESTAMP '2026-12-05 10:00:00', 1, 1, 30.50),
  (TIMESTAMP '2026-12-06 11:30:00', 2, 2, 18.00),
  (TIMESTAMP '2026-12-07 12:15:00', 1, NULL, 35.00);

INSERT INTO detalle_venta (venta_id, producto_id, cantidad, precio_unitario, descuento) VALUES
  (1, 1, 1, 12.50, 0), (1, 2, 1, 18.00, 0), (2, 2, 1, 18.00, 0), (3, 3, 1, 35.00, 0);

INSERT INTO evento_sucursal (sucursal_id, tipo, fecha_inicio, fecha_fin) VALUES
  (2, 'remodelacion', DATE '2026-11-01', DATE '2026-11-15');

INSERT INTO abastecimiento (laboratorio_id, producto_id, sucursal_id, fecha_pedido, fecha_entrega, cantidad_pedida, cantidad_entregada, estado) VALUES
  (1, 1, 1, DATE '2026-11-20', DATE '2026-11-22', 50, 50, 'entregado');

INSERT INTO promocion (nombre, producto_id, categoria, sucursal_id, fecha_inicio, fecha_fin, descuento_pct) VALUES
  ('Promo paracetamol', 1, 'Analgésico', 1, DATE '2026-12-01', DATE '2026-12-15', 10.00);

INSERT INTO reporte_epidemiologico (region, semana_inicio, casos_ira) VALUES
  ('Región A', DATE '2026-12-01', 120), ('Región B', DATE '2026-12-01', 80);

INSERT INTO enfermedad (nombre, origen, sintomas, gravedad) VALUES
  ('Gripe de prueba', 'comun', 'fiebre, tos, dolor de cuerpo', 'leve'),
  ('Alergia de prueba', 'comun', 'estornudos, picazón', 'leve');

INSERT INTO producto_enfermedad (producto_id, enfermedad_id) VALUES (1, 1), (4, 1), (2, 2);