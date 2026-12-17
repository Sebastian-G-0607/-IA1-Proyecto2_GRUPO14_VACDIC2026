-- =============================================================================
-- Base de datos de Citas - Proyecto Robotín
-- Esquema independiente de la base de datos principal de la farmacia.
-- Zona horaria de referencia: America/Guatemala
-- =============================================================================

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

CREATE EXTENSION IF NOT EXISTS btree_gist;

-- -----------------------------------------------------------------------------
-- 1. Tablas
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.servicio (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  nombre TEXT NOT NULL UNIQUE,
  descripcion TEXT,
  duracion_minutos INTEGER NOT NULL,
  creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT chk_servicio_nombre_no_vacio CHECK (length(btrim(nombre)) > 0),
  CONSTRAINT chk_servicio_duracion_positiva CHECK (duracion_minutos > 0 AND duracion_minutos <= 1440)
);

CREATE TABLE IF NOT EXISTS public.horario_atencion (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  servicio_id BIGINT NOT NULL REFERENCES public.servicio(id) ON DELETE RESTRICT,
  sucursal_id BIGINT NOT NULL,
  -- Convención ISO-8601 (compatible con EXTRACT(ISODOW)): 1 = lunes .. 7 = domingo
  dia_semana SMALLINT NOT NULL,
  hora_inicio TIME NOT NULL,
  hora_fin TIME NOT NULL,
  creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT chk_horario_sucursal_positiva CHECK (sucursal_id > 0),
  CONSTRAINT chk_horario_dia_semana CHECK (dia_semana BETWEEN 1 AND 7),
  CONSTRAINT chk_horario_rango_valido CHECK (hora_fin > hora_inicio),
  CONSTRAINT uq_horario_atencion_bloque UNIQUE (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
);

CREATE TABLE IF NOT EXISTS public.cita (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  -- Referencias externas a la base de datos de la farmacia (sin FK entre bases)
  cliente_id BIGINT NOT NULL,
  servicio_id BIGINT NOT NULL REFERENCES public.servicio(id) ON DELETE RESTRICT,
  sucursal_id BIGINT NOT NULL,
  fecha_inicio TIMESTAMPTZ NOT NULL,
  fecha_fin TIMESTAMPTZ NOT NULL,
  estado TEXT NOT NULL DEFAULT 'programada',
  asistencia BOOLEAN,
  google_calendar_event_id TEXT UNIQUE,
  creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
  actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT chk_cita_cliente_positivo CHECK (cliente_id > 0),
  CONSTRAINT chk_cita_sucursal_positiva CHECK (sucursal_id > 0),
  CONSTRAINT chk_cita_rango_valido CHECK (fecha_fin > fecha_inicio),
  CONSTRAINT chk_cita_estado_valido CHECK (
    estado IN ('programada', 'completada', 'cancelada', 'no_asistio')
  ),
  CONSTRAINT chk_cita_estado_asistencia CHECK (
    (estado = 'programada' AND asistencia IS NULL)
    OR (estado = 'cancelada' AND asistencia IS NULL)
    OR (estado = 'completada' AND asistencia IS TRUE)
    OR (estado = 'no_asistio' AND asistencia IS FALSE)
  ),
  CONSTRAINT chk_cita_google_event_no_vacio CHECK (
    google_calendar_event_id IS NULL OR length(btrim(google_calendar_event_id)) > 0
  ),
  -- Impide traslapes de citas activas en la misma sucursal; usa rango semiabierto [)
  -- para permitir citas consecutivas y excluye citas canceladas para liberar el horario.
  CONSTRAINT excl_cita_sin_traslape_sucursal EXCLUDE USING gist (
    sucursal_id WITH =,
    tstzrange(fecha_inicio, fecha_fin, '[)') WITH &&
  ) WHERE (estado <> 'cancelada')
);

-- -----------------------------------------------------------------------------
-- 2. Índices
-- -----------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_horario_atencion_servicio_id
  ON public.horario_atencion (servicio_id);

CREATE INDEX IF NOT EXISTS idx_horario_atencion_sucursal_dia
  ON public.horario_atencion (sucursal_id, dia_semana, hora_inicio);

CREATE INDEX IF NOT EXISTS idx_cita_cliente_fecha
  ON public.cita (cliente_id, fecha_inicio DESC);

CREATE INDEX IF NOT EXISTS idx_cita_sucursal_fecha
  ON public.cita (sucursal_id, fecha_inicio);

CREATE INDEX IF NOT EXISTS idx_cita_servicio_id
  ON public.cita (servicio_id);

-- -----------------------------------------------------------------------------
-- 3. Funciones de contexto de sesión para RLS
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.app_rol_actual()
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

CREATE OR REPLACE FUNCTION public.app_cliente_id_actual()
RETURNS BIGINT
LANGUAGE plpgsql
STABLE
SET search_path = ''
AS $$
DECLARE
  v_raw TEXT;
  v_id BIGINT;
BEGIN
  v_raw := NULLIF(btrim(current_setting('app.cliente_id', true)), '');
  IF v_raw IS NULL OR v_raw !~ '^[1-9][0-9]{0,18}$' THEN
    RETURN NULL;
  END IF;
  v_id := v_raw::BIGINT;
  RETURN v_id;
EXCEPTION
  WHEN numeric_value_out_of_range OR invalid_text_representation THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.app_sucursal_id_actual()
RETURNS BIGINT
LANGUAGE plpgsql
STABLE
SET search_path = ''
AS $$
DECLARE
  v_raw TEXT;
  v_id BIGINT;
BEGIN
  v_raw := NULLIF(btrim(current_setting('app.sucursal_id', true)), '');
  IF v_raw IS NULL OR v_raw !~ '^[1-9][0-9]{0,18}$' THEN
    RETURN NULL;
  END IF;
  v_id := v_raw::BIGINT;
  RETURN v_id;
EXCEPTION
  WHEN numeric_value_out_of_range OR invalid_text_representation THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.obtener_bloques_ocupados_sucursal(
  p_sucursal_id BIGINT,
  p_inicio TIMESTAMPTZ,
  p_fin TIMESTAMPTZ
)
RETURNS TABLE (
  fecha_inicio TIMESTAMPTZ,
  fecha_fin TIMESTAMPTZ
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
  IF public.app_rol_actual() IS NULL THEN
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
  SELECT c.fecha_inicio, c.fecha_fin
  FROM public.cita c
  WHERE c.sucursal_id = p_sucursal_id
    AND c.estado <> 'cancelada'
    AND pg_catalog.tstzrange(c.fecha_inicio, c.fecha_fin, '[)')
        && pg_catalog.tstzrange(p_inicio, p_fin, '[)')
  ORDER BY c.fecha_inicio;
END;
$$;

-- -----------------------------------------------------------------------------
-- 4. Trigger de control de actualizaciones y transiciones de estado en cita
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.validar_actualizacion_cita()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
  v_rol TEXT;
BEGIN
  IF NEW.id IS DISTINCT FROM OLD.id
     OR NEW.creado_en IS DISTINCT FROM OLD.creado_en THEN
    RAISE EXCEPTION 'No se permite modificar los metadatos inmutables de la cita'
      USING ERRCODE = '42501';
  END IF;

  IF current_user = 'robotin_citas' THEN
    v_rol := public.app_rol_actual();

    IF v_rol IS NULL OR v_rol = 'gerente' THEN
      RAISE EXCEPTION 'El rol actual no tiene permisos para modificar citas'
        USING ERRCODE = '42501';
    END IF;

    IF OLD.estado <> 'programada' THEN
      RAISE EXCEPTION 'No se puede modificar una cita en estado %', OLD.estado
        USING ERRCODE = '42501';
    END IF;

    IF v_rol = 'cliente' THEN
      IF NEW.cliente_id IS DISTINCT FROM OLD.cliente_id
         OR NEW.servicio_id IS DISTINCT FROM OLD.servicio_id
         OR NEW.sucursal_id IS DISTINCT FROM OLD.sucursal_id
         OR NEW.fecha_inicio IS DISTINCT FROM OLD.fecha_inicio
         OR NEW.fecha_fin IS DISTINCT FROM OLD.fecha_fin
         OR NEW.asistencia IS DISTINCT FROM OLD.asistencia THEN
        RAISE EXCEPTION 'Un cliente solo puede cancelar su cita sin modificar otros campos'
          USING ERRCODE = '42501';
      END IF;

      -- Permite asociar google_calendar_event_id únicamente una vez, durante la misma
      -- transacción de creación de la cita, sin alterar ningún otro campo.
      IF NEW.estado = 'programada'
         AND OLD.google_calendar_event_id IS NULL
         AND NEW.google_calendar_event_id IS NOT NULL
         AND pg_catalog.age(OLD.xmin) = 0 THEN
        NEW.actualizado_en := now();
        RETURN NEW;
      END IF;

      IF NEW.google_calendar_event_id IS DISTINCT FROM OLD.google_calendar_event_id THEN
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

      IF NEW.estado IN ('cancelada', 'completada', 'no_asistio')
         AND (
           NEW.servicio_id IS DISTINCT FROM OLD.servicio_id
           OR NEW.fecha_inicio IS DISTINCT FROM OLD.fecha_inicio
           OR NEW.fecha_fin IS DISTINCT FROM OLD.fecha_fin
         ) THEN
        RAISE EXCEPTION 'No se puede alterar servicio ni horario al cerrar o cancelar una cita'
          USING ERRCODE = '42501';
      END IF;
    END IF;
  END IF;

  NEW.actualizado_en := now();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validar_actualizacion_cita ON public.cita;
CREATE TRIGGER trg_validar_actualizacion_cita
  BEFORE UPDATE ON public.cita
  FOR EACH ROW
  EXECUTE FUNCTION public.validar_actualizacion_cita();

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

REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON TABLE public.servicio, public.horario_atencion, public.cita FROM PUBLIC;
REVOKE ALL ON SEQUENCE public.servicio_id_seq, public.horario_atencion_id_seq, public.cita_id_seq FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_rol_actual() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_cliente_id_actual() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_sucursal_id_actual() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.obtener_bloques_ocupados_sucursal(BIGINT, TIMESTAMPTZ, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.validar_actualizacion_cita() FROM PUBLIC;

GRANT USAGE ON SCHEMA public TO robotin_citas;
GRANT SELECT ON TABLE public.servicio, public.horario_atencion TO robotin_citas;
GRANT SELECT, INSERT, UPDATE ON TABLE public.cita TO robotin_citas;
GRANT USAGE, SELECT ON SEQUENCE public.cita_id_seq TO robotin_citas;

GRANT EXECUTE ON FUNCTION public.app_rol_actual() TO robotin_citas;
GRANT EXECUTE ON FUNCTION public.app_cliente_id_actual() TO robotin_citas;
GRANT EXECUTE ON FUNCTION public.app_sucursal_id_actual() TO robotin_citas;
GRANT EXECUTE ON FUNCTION public.obtener_bloques_ocupados_sucursal(BIGINT, TIMESTAMPTZ, TIMESTAMPTZ) TO robotin_citas;

-- -----------------------------------------------------------------------------
-- 6. Seguridad a nivel de filas (RLS) en cita
-- -----------------------------------------------------------------------------

ALTER TABLE public.cita ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cita FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS cita_select_cliente ON public.cita;
CREATE POLICY cita_select_cliente ON public.cita
  FOR SELECT
  TO robotin_citas
  USING (
    (SELECT public.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT public.app_cliente_id_actual())
  );

DROP POLICY IF EXISTS cita_select_farmaceutico ON public.cita;
CREATE POLICY cita_select_farmaceutico ON public.cita
  FOR SELECT
  TO robotin_citas
  USING (
    (SELECT public.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT public.app_sucursal_id_actual())
  );

DROP POLICY IF EXISTS cita_select_gerente ON public.cita;
CREATE POLICY cita_select_gerente ON public.cita
  FOR SELECT
  TO robotin_citas
  USING (
    (SELECT public.app_rol_actual()) = 'gerente'
  );

DROP POLICY IF EXISTS cita_insert_cliente ON public.cita;
CREATE POLICY cita_insert_cliente ON public.cita
  FOR INSERT
  TO robotin_citas
  WITH CHECK (
    (SELECT public.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT public.app_cliente_id_actual())
    AND estado = 'programada'
    AND asistencia IS NULL
  );

DROP POLICY IF EXISTS cita_insert_farmaceutico ON public.cita;
CREATE POLICY cita_insert_farmaceutico ON public.cita
  FOR INSERT
  TO robotin_citas
  WITH CHECK (
    (SELECT public.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT public.app_sucursal_id_actual())
    AND estado = 'programada'
    AND asistencia IS NULL
  );

DROP POLICY IF EXISTS cita_update_cliente ON public.cita;
CREATE POLICY cita_update_cliente ON public.cita
  FOR UPDATE
  TO robotin_citas
  USING (
    (SELECT public.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT public.app_cliente_id_actual())
  )
  WITH CHECK (
    (SELECT public.app_rol_actual()) = 'cliente'
    AND cliente_id = (SELECT public.app_cliente_id_actual())
    AND asistencia IS NULL
    AND (
      estado = 'cancelada'
      OR (estado = 'programada' AND google_calendar_event_id IS NOT NULL)
    )
  );

DROP POLICY IF EXISTS cita_update_farmaceutico ON public.cita;
CREATE POLICY cita_update_farmaceutico ON public.cita
  FOR UPDATE
  TO robotin_citas
  USING (
    (SELECT public.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT public.app_sucursal_id_actual())
  )
  WITH CHECK (
    (SELECT public.app_rol_actual()) = 'farmaceutico'
    AND sucursal_id = (SELECT public.app_sucursal_id_actual())
  );
