-- =============================================================================
-- Pruebas de estructura, configuracion de usuario y restricciones de integridad
-- Se ejecutan con el usuario administrador/propietario del esquema.
-- =============================================================================

\set ON_ERROR_STOP on
SET TIME ZONE 'America/Guatemala';

DO $$
DECLARE
  v_count INTEGER;
  v_role RECORD;
  v_rls RECORD;
  v_tz TEXT;
  v_fallo BOOLEAN;
BEGIN
  -- 1. Verificar tablas requeridas
  SELECT count(*) INTO v_count
  FROM information_schema.tables
  WHERE table_schema = 'public'
    AND table_name IN ('servicio', 'horario_atencion', 'cita');
  IF v_count <> 3 THEN
    RAISE EXCEPTION 'FALLO: se esperaban 3 tablas en public, encontradas: %', v_count;
  END IF;

  -- 2. Verificar extensión btree_gist
  SELECT count(*) INTO v_count
  FROM pg_extension
  WHERE extname = 'btree_gist';
  IF v_count <> 1 THEN
    RAISE EXCEPTION 'FALLO: la extensión btree_gist no está instalada';
  END IF;

  -- 3. Verificar zona horaria de referencia
  SELECT current_setting('TimeZone') INTO v_tz;
  IF v_tz <> 'America/Guatemala' THEN
    RAISE EXCEPTION 'FALLO: zona horaria esperada America/Guatemala, actual: %', v_tz;
  END IF;

  -- 4. Verificar atributos del usuario robotin_citas
  SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolcanlogin
  INTO v_role
  FROM pg_roles
  WHERE rolname = 'robotin_citas';

  IF NOT FOUND THEN
    RAISE EXCEPTION 'FALLO: el usuario robotin_citas no existe';
  END IF;

  IF v_role.rolsuper OR v_role.rolbypassrls OR v_role.rolcreatedb
     OR v_role.rolcreaterole OR NOT v_role.rolcanlogin THEN
    RAISE EXCEPTION 'FALLO: atributos de robotin_citas inválidos: %', v_role;
  END IF;

  -- 5. Verificar que robotin_citas no sea propietario de ninguna tabla
  SELECT count(*) INTO v_count
  FROM pg_tables
  WHERE schemaname = 'public'
    AND tablename IN ('servicio', 'horario_atencion', 'cita')
    AND tableowner = 'robotin_citas';
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: robotin_citas no debe ser propietario de las tablas';
  END IF;

  -- 6. Verificar RLS habilitado y forzado en cita
  SELECT relrowsecurity, relforcerowsecurity
  INTO v_rls
  FROM pg_class
  WHERE oid = 'public.cita'::regclass;

  IF NOT (v_rls.relrowsecurity AND v_rls.relforcerowsecurity) THEN
    RAISE EXCEPTION 'FALLO: RLS debe estar habilitado y forzado en public.cita';
  END IF;

  RAISE NOTICE '[OK] Tablas, extensión btree_gist, zona horaria, usuario y RLS verificados';

  -- 7. Restricciones de integridad en servicio
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.servicio (nombre, descripcion, duracion_minutos)
    VALUES ('Servicio inválido', 'Duración cero', 0);
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió servicio con duracion_minutos = 0';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.servicio (nombre, descripcion, duracion_minutos)
    VALUES ('   ', 'Nombre vacío', 15);
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió servicio con nombre en blanco';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.servicio (nombre, descripcion, duracion_minutos)
    VALUES ('Consulta farmacéutica', 'Duplicado', 30);
  EXCEPTION WHEN unique_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió nombre de servicio duplicado';
  END IF;

  -- 8. Restricciones de integridad en horario_atencion
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.horario_atencion (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
    VALUES (1, 1, 8, TIME '08:00', TIME '12:00');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió dia_semana fuera de 1..7';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.horario_atencion (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
    VALUES (1, 1, 6, TIME '14:00', TIME '13:00');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió horario con hora_fin <= hora_inicio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.horario_atencion (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
    VALUES (9999, 1, 6, TIME '08:00', TIME '12:00');
  EXCEPTION WHEN foreign_key_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió horario_atencion con servicio_id inexistente';
  END IF;

  -- 9. Restricciones de integridad en cita
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (101, 1, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:00:00-06');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita con fecha_fin <= fecha_inicio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin, estado)
    VALUES (101, 1, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:15:00-06', 'invalido');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita con estado inválido';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin, estado, asistencia)
    VALUES (101, 1, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:15:00-06', 'completada', FALSE);
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita completada con asistencia = FALSE';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin, estado, asistencia)
    VALUES (101, 1, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:15:00-06', 'cancelada', TRUE);
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita cancelada con asistencia = TRUE';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (101, 9999, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:15:00-06');
  EXCEPTION WHEN foreign_key_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita con servicio_id inexistente';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (
      cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin, google_calendar_event_id
    )
    VALUES (101, 1, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:15:00-06', 'evt_prueba_001');
  EXCEPTION WHEN unique_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió google_calendar_event_id duplicado';
  END IF;

  RAISE NOTICE '[OK] Todas las restricciones de integridad de servicio, horario_atencion y cita funcionaron correctamente';
END
$$;
