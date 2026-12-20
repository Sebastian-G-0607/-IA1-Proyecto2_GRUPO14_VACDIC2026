-- =============================================================================
-- Pruebas de estructura oficial (esquema agenda), usuario y restricciones
-- Se ejecutan con el usuario administrador/propietario del esquema.
-- =============================================================================

\set ON_ERROR_STOP on
SET client_encoding = 'UTF8';
SET TIME ZONE 'America/Guatemala';

DO $$
DECLARE
  v_count INTEGER;
  v_role RECORD;
  v_rls RECORD;
  v_tz TEXT;
  v_fallo BOOLEAN;
BEGIN
  -- 1. Verificar tablas oficiales en esquema agenda
  SELECT count(*) INTO v_count
  FROM information_schema.tables
  WHERE table_schema = 'agenda'
    AND table_name IN ('servicio', 'horario_atencion', 'cita');
  IF v_count <> 3 THEN
    RAISE EXCEPTION 'FALLO: se esperaban 3 tablas en agenda, encontradas: %', v_count;
  END IF;

  -- 2. Verificar catálogo oficial cargado (4 servicios, 84 horarios)
  SELECT count(*) INTO v_count FROM agenda.servicio;
  IF v_count <> 4 THEN
    RAISE EXCEPTION 'FALLO: se esperaban 4 servicios oficiales, encontrados: %', v_count;
  END IF;

  SELECT count(*) INTO v_count FROM agenda.horario_atencion;
  IF v_count <> 84 THEN
    RAISE EXCEPTION 'FALLO: se esperaban 84 horarios oficiales, encontrados: %', v_count;
  END IF;

  -- 3. Verificar extensión btree_gist
  SELECT count(*) INTO v_count FROM pg_extension WHERE extname = 'btree_gist';
  IF v_count <> 1 THEN
    RAISE EXCEPTION 'FALLO: la extensión btree_gist no está instalada';
  END IF;

  -- 4. Verificar zona horaria de referencia
  SELECT current_setting('TimeZone') INTO v_tz;
  IF v_tz <> 'America/Guatemala' THEN
    RAISE EXCEPTION 'FALLO: zona horaria esperada America/Guatemala, actual: %', v_tz;
  END IF;

  -- 5. Verificar atributos del usuario robotin_citas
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

  -- 6. Verificar que robotin_citas no sea propietario de ninguna tabla de agenda
  SELECT count(*) INTO v_count
  FROM pg_tables
  WHERE schemaname = 'agenda'
    AND tablename IN ('servicio', 'horario_atencion', 'cita')
    AND tableowner = 'robotin_citas';
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: robotin_citas no debe ser propietario de las tablas';
  END IF;

  -- 7. Verificar RLS habilitado y forzado en agenda.cita
  SELECT relrowsecurity, relforcerowsecurity
  INTO v_rls
  FROM pg_class
  WHERE oid = 'agenda.cita'::regclass;

  IF NOT (v_rls.relrowsecurity AND v_rls.relforcerowsecurity) THEN
    RAISE EXCEPTION 'FALLO: RLS debe estar habilitado y forzado en agenda.cita';
  END IF;

  RAISE NOTICE '[OK] Esquema agenda, catálogo oficial, btree_gist, zona horaria, usuario y RLS verificados';

  -- 8. Restricciones de integridad en agenda.servicio
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.servicio (servicio_id, nombre, duracion_min, plazo_cancelacion_horas)
    VALUES ('invalido_dur', 'Duración inválida', 2, 1);
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió duracion_min fuera de 5..240';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.servicio (servicio_id, nombre, duracion_min, plazo_cancelacion_horas)
    VALUES ('invalido_plazo', 'Plazo negativo', 15, -1);
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió plazo_cancelacion_horas negativo';
  END IF;

  -- 9. Restricciones de integridad en agenda.horario_atencion
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.horario_atencion (
      servicio_id, sucursal_id, sucursal_nombre, dia_semana, hora_inicio, hora_fin, calendario_google
    )
    VALUES ('presion', 1, 'Zona 1', 8, TIME '08:00', TIME '12:00', 'cal@group.calendar.google.com');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió dia_semana fuera de 1..7';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.horario_atencion (
      servicio_id, sucursal_id, sucursal_nombre, dia_semana, hora_inicio, hora_fin, calendario_google
    )
    VALUES ('presion', 1, 'Zona 1', 7, TIME '14:00', TIME '13:00', 'cal@group.calendar.google.com');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió horario con hora_fin <= hora_inicio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.horario_atencion (
      servicio_id, sucursal_id, sucursal_nombre, dia_semana, hora_inicio, hora_fin, calendario_google
    )
    VALUES ('no_existe', 1, 'Zona 1', 7, TIME '08:00', TIME '12:00', 'cal@group.calendar.google.com');
  EXCEPTION WHEN foreign_key_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió horario_atencion con servicio_id inexistente';
  END IF;

  -- 10. Restricciones de integridad en agenda.cita
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 15:00:00-06', '2026-12-21 15:00:00-06', 'cliente');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita con fin <= inicio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, estado, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 15:00:00-06', '2026-12-21 15:10:00-06', 'completada', 'cliente');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió estado fuera de (activa, cancelada)';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (
      cliente_id, sucursal_id, servicio_id, inicio, fin, estado, asistio, creada_por
    )
    VALUES (101, 1, 'presion', '2026-12-21 15:00:00-06', '2026-12-21 15:10:00-06', 'cancelada', TRUE, 'cliente');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita cancelada con asistio = TRUE';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 15:00:00-06', '2026-12-21 15:10:00-06', 'gerente');
  EXCEPTION WHEN check_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió creada_por = gerente';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'servicio_inexistente', '2026-12-21 15:00:00-06', '2026-12-21 15:10:00-06', 'cliente');
  EXCEPTION WHEN foreign_key_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita con servicio_id inexistente';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (
      cliente_id, sucursal_id, servicio_id, inicio, fin, google_event_id, creada_por
    )
    VALUES (101, 1, 'presion', '2026-12-21 15:00:00-06', '2026-12-21 15:10:00-06', 'evt_prueba_001', 'cliente');
  EXCEPTION WHEN unique_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió google_event_id duplicado';
  END IF;

  RAISE NOTICE '[OK] Todas las restricciones de integridad en agenda.servicio, agenda.horario_atencion y agenda.cita funcionaron correctamente';
END
$$;
