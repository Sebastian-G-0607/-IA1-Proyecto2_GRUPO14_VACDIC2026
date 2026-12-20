-- =============================================================================
-- Base de datos de Citas - Complemento de seguridad, exclusión GiST y RLS
-- Complementa los scripts oficiales (01_esquema.sql y 02_datos_ejemplo.sql)
-- sobre la base `citas` y el esquema `agenda`.
-- Zona horaria de referencia: America/Guatemala
-- =============================================================================

SET client_encoding = 'UTF8';
SET TIME ZONE 'America/Guatemala';

DO $$
BEGIN
  EXECUTE format(
    'ALTER DATABASE %I SET timezone TO %L',
    current_database(),
    'America/Guatemala'
  );
END
$$;

CREATE EXTENSION IF NOT EXISTS btree_gist SCHEMA public;

-- -----------------------------------------------------------------------------
-- 1. Restricciones complementarias y exclusión GiST en agenda.cita
-- -----------------------------------------------------------------------------

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_cita_ids_positivos'
      AND conrelid = 'agenda.cita'::regclass
  ) THEN
    ALTER TABLE agenda.cita
      ADD CONSTRAINT chk_cita_ids_positivos
      CHECK (cliente_id > 0 AND sucursal_id > 0);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_cita_cancelada_sin_asistencia'
      AND conrelid = 'agenda.cita'::regclass
  ) THEN
    ALTER TABLE agenda.cita
      ADD CONSTRAINT chk_cita_cancelada_sin_asistencia
      CHECK (estado <> 'cancelada' OR asistio IS NULL);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_cita_google_event_no_vacio'
      AND conrelid = 'agenda.cita'::regclass
  ) THEN
    ALTER TABLE agenda.cita
      ADD CONSTRAINT chk_cita_google_event_no_vacio
      CHECK (google_event_id IS NULL OR length(btrim(google_event_id)) > 0);
  END IF;

  -- Impide traslapes de citas activas en la misma sucursal; usa rango semiabierto [)
  -- para permitir citas consecutivas y excluye citas canceladas para liberar el horario.
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'excl_cita_sin_traslape_sucursal'
      AND conrelid = 'agenda.cita'::regclass
  ) THEN
    ALTER TABLE agenda.cita
      ADD CONSTRAINT excl_cita_sin_traslape_sucursal
      EXCLUDE USING gist (
        sucursal_id WITH =,
        tstzrange(inicio, fin, '[)') WITH &&
      ) WHERE (estado = 'activa');
  END IF;
END
$$;

-- -----------------------------------------------------------------------------
-- 2. Índices complementarios
-- -----------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_horario_atencion_sucursal_dia
  ON agenda.horario_atencion (sucursal_id, dia_semana, hora_inicio);

CREATE INDEX IF NOT EXISTS idx_cita_sucursal_inicio
  ON agenda.cita (sucursal_id, inicio);

CREATE INDEX IF NOT EXISTS idx_cita_servicio_id
  ON agenda.cita (servicio_id);

-- -----------------------------------------------------------------------------
-- 3. Funciones de contexto de sesión para RLS y disponibilidad controlada
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION agenda.app_rol_actual()
RETURNS TEXT
LANGUAGE plpgsql
STABLE
SET search_path = ''
AS $$
DECLARE
  v_rol TEXT;
BEGIN
  v_rol := NULLIF(lower(btrim(current_setting('app.rol', true))), '');
  IF v_rol IN ('cliente', 'farmaceutico', 'gerente') THEN
    RETURN v_rol;
  END IF;
  RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION agenda.app_cliente_id_actual()
RETURNS INTEGER
LANGUAGE plpgsql
STABLE
SET search_path = ''
AS $$
DECLARE
  v_raw TEXT;
  v_id INTEGER;
BEGIN
  v_raw := NULLIF(btrim(current_setting('app.cliente_id', true)), '');
  IF v_raw IS NULL OR v_raw !~ '^[1-9][0-9]{0,9}$' THEN
    RETURN NULL;
  END IF;
  v_id := v_raw::INTEGER;
  RETURN v_id;
EXCEPTION
  WHEN numeric_value_out_of_range OR invalid_text_representation THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION agenda.app_sucursal_id_actual()
RETURNS INTEGER
LANGUAGE plpgsql
STABLE
SET search_path = ''
AS $$
DECLARE
  v_raw TEXT;
  v_id INTEGER;
BEGIN
  v_raw := NULLIF(btrim(current_setting('app.sucursal_id', true)), '');
  IF v_raw IS NULL OR v_raw !~ '^[1-9][0-9]{0,9}$' THEN
    RETURN NULL;
  END IF;
  v_id := v_raw::INTEGER;
  RETURN v_id;
EXCEPTION
  WHEN numeric_value_out_of_range OR invalid_text_representation THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION agenda.obtener_bloques_ocupados_sucursal(
  p_sucursal_id INTEGER,
  p_inicio TIMESTAMPTZ,
  p_fin TIMESTAMPTZ
)
RETURNS TABLE (
  inicio TIMESTAMPTZ,
  fin TIMESTAMPTZ
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
  IF agenda.app_rol_actual() IS NULL THEN
    RETURN;
  END IF;

  IF p_sucursal_id IS NULL
     OR p_sucursal_id <= 0
     OR p_inicio IS NULL
     OR p_fin IS NULL
     OR p_fin <= p_inicio THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT c.inicio, c.fin
  FROM agenda.cita c
  WHERE c.sucursal_id = p_sucursal_id
    AND c.estado = 'activa'
    AND pg_catalog.tstzrange(c.inicio, c.fin, '[)')
        && pg_catalog.tstzrange(p_inicio, p_fin, '[)')
  ORDER BY c.inicio;
END;
$$;

-- -----------------------------------------------------------------------------
-- 4. Trigger de control de actualizaciones y transiciones de estado en cita
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION agenda.validar_actualizacion_cita()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
  v_rol TEXT;
BEGIN
  IF NEW.cita_id IS DISTINCT FROM OLD.cita_id
     OR NEW.creada_en IS DISTINCT FROM OLD.creada_en
     OR NEW.creada_por IS DISTINCT FROM OLD.creada_por THEN
    RAISE EXCEPTION 'No se permite modificar los metadatos inmutables de la cita'
      USING ERRCODE = '42501';
  END IF;

  IF current_user = 'robotin_citas' THEN
    v_rol := agenda.app_rol_actual();

    IF v_rol IS NULL OR v_rol = 'gerente' THEN
      RAISE EXCEPTION 'El rol actual no tiene permisos para modificar citas'
        USING ERRCODE = '42501';
    END IF;

    IF OLD.estado <> 'activa' THEN
      RAISE EXCEPTION 'No se puede modificar una cita en estado %', OLD.estado
        USING ERRCODE = '42501';
    END IF;

    IF OLD.asistio IS NOT NULL THEN
      RAISE EXCEPTION 'No se puede modificar una cita cuya asistencia ya fue registrada'
        USING ERRCODE = '42501';
    END IF;

    IF v_rol = 'cliente' THEN
      IF NEW.cliente_id IS DISTINCT FROM OLD.cliente_id
         OR NEW.sucursal_id IS DISTINCT FROM OLD.sucursal_id
         OR NEW.servicio_id IS DISTINCT FROM OLD.servicio_id
         OR NEW.inicio IS DISTINCT FROM OLD.inicio
         OR NEW.fin IS DISTINCT FROM OLD.fin
         OR NEW.asistio IS DISTINCT FROM OLD.asistio THEN
        RAISE EXCEPTION 'Un cliente solo puede cancelar su cita sin modificar otros campos'
          USING ERRCODE = '42501';
      END IF;

      -- Permite asociar google_event_id una única vez dentro de la misma
      -- transacción de creación de la cita, sin alterar ningún otro campo.
      IF NEW.estado = 'activa'
         AND OLD.google_event_id IS NULL
         AND NEW.google_event_id IS NOT NULL
         AND pg_catalog.age(OLD.xmin) = 0 THEN
        RETURN NEW;
      END IF;

      IF NEW.google_event_id IS DISTINCT FROM OLD.google_event_id THEN
        RAISE EXCEPTION 'Un cliente no puede modificar el identificador de Google Calendar'
          USING ERRCODE = '42501';
      END IF;

      IF NEW.estado <> 'cancelada' THEN
        RAISE EXCEPTION 'Transición de estado no permitida para el rol cliente'
          USING ERRCODE = '42501';
      END IF;
    ELSIF v_rol = 'farmaceutico' THEN
      IF NEW.cliente_id IS DISTINCT FROM OLD.cliente_id
         OR NEW.sucursal_id IS DISTINCT FROM OLD.sucursal_id THEN
        RAISE EXCEPTION 'No se permite cambiar el cliente ni la sucursal de una cita existente'
          USING ERRCODE = '42501';
      END IF;

      IF NEW.estado = 'cancelada' AND NEW.asistio IS NOT NULL THEN
        RAISE EXCEPTION 'Una cita cancelada no puede registrar asistencia'
          USING ERRCODE = '42501';
      END IF;

      IF (NEW.estado = 'cancelada' OR NEW.asistio IS DISTINCT FROM OLD.asistio)
         AND (
           NEW.servicio_id IS DISTINCT FROM OLD.servicio_id
           OR NEW.inicio IS DISTINCT FROM OLD.inicio
           OR NEW.fin IS DISTINCT FROM OLD.fin
         ) THEN
        RAISE EXCEPTION 'No se puede alterar servicio ni horario al cancelar o registrar asistencia'
          USING ERRCODE = '42501';
      END IF;
    END IF;
  END IF;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validar_actualizacion_cita ON agenda.cita;
CREATE TRIGGER trg_validar_actualizacion_cita
  BEFORE UPDATE ON agenda.cita
  FOR EACH ROW
  EXECUTE FUNCTION agenda.validar_actualizacion_cita();

-- -----------------------------------------------------------------------------
-- 5. Usuario dedicado y permisos mínimos
-- -----------------------------------------------------------------------------

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'robotin_citas') THEN
    CREATE ROLE robotin_citas
      LOGIN
      NOSUPERUSER
      NOCREATEDB
      NOCREATEROLE
      NOINHERIT
      NOREPLICATION
      NOBYPASSRLS;
  ELSE
    ALTER ROLE robotin_citas
      LOGIN
      NOSUPERUSER
      NOCREATEDB
      NOCREATEROLE
      NOINHERIT
      NOREPLICATION
      NOBYPASSRLS;
  END IF;
END
$$;

ALTER ROLE robotin_citas SET timezone TO 'America/Guatemala';
ALTER ROLE robotin_citas SET search_path TO agenda, public;

REVOKE ALL ON SCHEMA agenda FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON TABLE agenda.servicio, agenda.horario_atencion, agenda.cita FROM PUBLIC;
REVOKE ALL ON SEQUENCE agenda.cita_cita_id_seq FROM PUBLIC;
REVOKE ALL ON FUNCTION agenda.app_rol_actual() FROM PUBLIC;
REVOKE ALL ON FUNCTION agenda.app_cliente_id_actual() FROM PUBLIC;
REVOKE ALL ON FUNCTION agenda.app_sucursal_id_actual() FROM PUBLIC;
REVOKE ALL ON FUNCTION agenda.obtener_bloques_ocupados_sucursal(INTEGER, TIMESTAMPTZ, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION agenda.validar_actualizacion_cita() FROM PUBLIC;

GRANT USAGE ON SCHEMA agenda, public TO robotin_citas;
GRANT SELECT ON TABLE agenda.servicio, agenda.horario_atencion TO robotin_citas;
GRANT SELECT, INSERT, UPDATE ON TABLE agenda.cita TO robotin_citas;
GRANT USAGE, SELECT ON SEQUENCE agenda.cita_cita_id_seq TO robotin_citas;

GRANT EXECUTE ON FUNCTION agenda.app_rol_actual() TO robotin_citas;
GRANT EXECUTE ON FUNCTION agenda.app_cliente_id_actual() TO robotin_citas;
GRANT EXECUTE ON FUNCTION agenda.app_sucursal_id_actual() TO robotin_citas;
GRANT EXECUTE ON FUNCTION agenda.obtener_bloques_ocupados_sucursal(INTEGER, TIMESTAMPTZ, TIMESTAMPTZ) TO robotin_citas;

-- -----------------------------------------------------------------------------
-- 6. Seguridad a nivel de filas (RLS) en agenda.cita
-- -----------------------------------------------------------------------------

ALTER TABLE agenda.cita ENABLE ROW LEVEL SECURITY;
ALTER TABLE agenda.cita FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS cita_select_cliente ON agenda.cita;
CREATE POLICY cita_select_cliente ON agenda.cita
  FOR SELECT
  TO robotin_citas
  USING (
    (SELECT agenda.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT agenda.app_cliente_id_actual())
  );

DROP POLICY IF EXISTS cita_select_farmaceutico ON agenda.cita;
CREATE POLICY cita_select_farmaceutico ON agenda.cita
  FOR SELECT
  TO robotin_citas
  USING (
    (SELECT agenda.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT agenda.app_sucursal_id_actual())
  );

DROP POLICY IF EXISTS cita_select_gerente ON agenda.cita;
CREATE POLICY cita_select_gerente ON agenda.cita
  FOR SELECT
  TO robotin_citas
  USING (
    (SELECT agenda.app_rol_actual()) = 'gerente'
  );

DROP POLICY IF EXISTS cita_insert_cliente ON agenda.cita;
CREATE POLICY cita_insert_cliente ON agenda.cita
  FOR INSERT
  TO robotin_citas
  WITH CHECK (
    (SELECT agenda.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT agenda.app_cliente_id_actual())
    AND estado = 'activa'
    AND asistio IS NULL
    AND creada_por = 'cliente'
  );

DROP POLICY IF EXISTS cita_insert_farmaceutico ON agenda.cita;
CREATE POLICY cita_insert_farmaceutico ON agenda.cita
  FOR INSERT
  TO robotin_citas
  WITH CHECK (
    (SELECT agenda.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT agenda.app_sucursal_id_actual())
    AND estado = 'activa'
    AND asistio IS NULL
    AND creada_por = 'farmaceutico'
  );

DROP POLICY IF EXISTS cita_update_cliente ON agenda.cita;
CREATE POLICY cita_update_cliente ON agenda.cita
  FOR UPDATE
  TO robotin_citas
  USING (
    (SELECT agenda.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT agenda.app_cliente_id_actual())
  )
  WITH CHECK (
    (SELECT agenda.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT agenda.app_cliente_id_actual())
    AND asistio IS NULL
    AND (
      estado = 'cancelada'
      OR (estado = 'activa' AND google_event_id IS NOT NULL)
    )
  );

DROP POLICY IF EXISTS cita_update_farmaceutico ON agenda.cita;
CREATE POLICY cita_update_farmaceutico ON agenda.cita
  FOR UPDATE
  TO robotin_citas
  USING (
    (SELECT agenda.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT agenda.app_sucursal_id_actual())
  )
  WITH CHECK (
    (SELECT agenda.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT agenda.app_sucursal_id_actual())
  );
