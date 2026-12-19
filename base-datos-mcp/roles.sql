-- 1. Usuarios de conexión ------------------------------------------------------
DO $$
DECLARE
  v_rol text;
BEGIN
  FOREACH v_rol IN ARRAY ARRAY[
    'robotin_auth', 'robotin_cliente', 'robotin_farmaceutico', 'robotin_gerente'
  ]
  LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_rol) THEN
      EXECUTE format(
        'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS', v_rol);
    ELSE
      EXECUTE format(
        'ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS', v_rol);
    END IF;
  END LOOP;
END
$$;

-- 2. Vistas de negocio ---------------------------------------------------------
SET search_path = farmacia, public;

-- Auxiliar: última foto de inventario por producto y sucursal. No se concede a
-- cliente ni farmacéutico; solo la usan las vistas de abajo.
CREATE OR REPLACE VIEW vista_inventario_actual AS
SELECT DISTINCT ON (i.producto_id, i.sucursal_id)
  i.producto_id, i.sucursal_id, i.fecha, i.existencias
FROM inventario i
ORDER BY i.producto_id, i.sucursal_id, i.fecha DESC;
COMMENT ON VIEW vista_inventario_actual IS
  'Inventario más reciente por producto y sucursal (vista auxiliar de permisos).';

-- Cliente: sin costo, laboratorio, principio activo ni existencias exactas.
CREATE OR REPLACE VIEW vista_catalogo_publico AS
SELECT
  p.nombre AS producto,
  p.presentacion,
  p.precio_venta,
  COALESCE(bool_or(ia.existencias > 0), false) AS disponible
FROM producto p
LEFT JOIN vista_inventario_actual ia ON ia.producto_id = p.producto_id
GROUP BY p.producto_id, p.nombre, p.presentacion, p.precio_venta;
COMMENT ON VIEW vista_catalogo_publico IS
  'Catálogo público: producto, presentación, precio de venta y disponibilidad (si/no).';

-- Farmacéutico: catálogo completo, sin costo.
CREATE OR REPLACE VIEW vista_catalogo_farmaceutico AS
SELECT
  p.producto_id, p.nombre, p.principio_activo, l.nombre AS laboratorio,
  l.tipo AS tipo_laboratorio, p.presentacion, p.categoria, p.precio_venta,
  p.requiere_receta
FROM producto p
JOIN laboratorio l ON l.laboratorio_id = p.laboratorio_id;
COMMENT ON VIEW vista_catalogo_farmaceutico IS
  'Catálogo completo visible para farmacéuticos (sin costo).';

CREATE OR REPLACE VIEW vista_inventario_sucursal AS
SELECT
  ia.producto_id, p.nombre AS producto, p.principio_activo, p.presentacion,
  p.requiere_receta, p.precio_venta, ia.sucursal_id, s.nombre AS sucursal,
  s.region, ia.existencias, ia.fecha
FROM vista_inventario_actual ia
JOIN producto p ON p.producto_id = ia.producto_id
JOIN sucursal s ON s.sucursal_id = ia.sucursal_id;
COMMENT ON VIEW vista_inventario_sucursal IS
  'Existencias actuales por producto y sucursal (sin costo).';

CREATE OR REPLACE VIEW vista_sucursal AS
SELECT s.sucursal_id, s.nombre, s.region, s.fecha_apertura, s.estado
FROM sucursal s;
COMMENT ON VIEW vista_sucursal IS 'Sucursales de la cadena.';

-- Conocimiento clínico que usa Medicina (no contiene datos de personas).
CREATE OR REPLACE VIEW vista_enfermedad AS
SELECT e.enfermedad_id, e.nombre, e.origen, e.sintomas, e.gravedad
FROM enfermedad e;
COMMENT ON VIEW vista_enfermedad IS 'Enfermedades con síntomas y gravedad.';

CREATE OR REPLACE VIEW vista_producto_enfermedad AS
SELECT pe.producto_id, p.nombre AS producto, pe.enfermedad_id, e.nombre AS enfermedad
FROM producto_enfermedad pe
JOIN producto p ON p.producto_id = pe.producto_id
JOIN enfermedad e ON e.enfermedad_id = pe.enfermedad_id;
COMMENT ON VIEW vista_producto_enfermedad IS 'Productos indicados para cada enfermedad.';

-- 3. Permisos ------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA farmacia FROM
  robotin_auth, robotin_cliente, robotin_farmaceutico, robotin_gerente;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA farmacia FROM
  robotin_auth, robotin_cliente, robotin_farmaceutico, robotin_gerente;
REVOKE ALL ON SCHEMA farmacia FROM
  robotin_auth, robotin_cliente, robotin_farmaceutico, robotin_gerente;
REVOKE ALL ON SCHEMA public FROM
  robotin_auth, robotin_cliente, robotin_farmaceutico, robotin_gerente;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- Conectar y ver el esquema de la farmacia; nadie puede crear objetos.
DO $$
DECLARE
  v_rol text;
BEGIN
  FOREACH v_rol IN ARRAY ARRAY[
    'robotin_auth', 'robotin_cliente', 'robotin_farmaceutico', 'robotin_gerente'
  ]
  LOOP
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), v_rol);
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', 'farmacia', v_rol);
  END LOOP;
END
$$;

GRANT SELECT ON usuario_app TO robotin_auth;

GRANT SELECT ON vista_catalogo_publico TO robotin_cliente;

GRANT SELECT ON
  vista_catalogo_farmaceutico, vista_inventario_sucursal, vista_sucursal,
  vista_enfermedad, vista_producto_enfermedad
TO robotin_farmaceutico;

-- Gerente: todo el esquema en solo lectura, EXCEPTO las cuentas de la app
-- (el hash de contraseña nunca debe llegar al modelo de lenguaje).
GRANT SELECT ON ALL TABLES IN SCHEMA farmacia TO robotin_gerente;
REVOKE ALL ON usuario_app FROM robotin_gerente;