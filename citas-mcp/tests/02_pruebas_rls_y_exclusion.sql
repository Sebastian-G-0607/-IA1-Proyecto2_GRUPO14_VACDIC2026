-- =============================================================================
-- Pruebas de permisos minimos, exclusion de traslapes y RLS
-- Ejecutarse conectado como el usuario de aplicacion: robotin_citas
-- =============================================================================

\set ON_ERROR_STOP on

-- -----------------------------------------------------------------------------
-- 1. Verificacion de identidad de conexion y permisos de catalogo / DELETE
-- -----------------------------------------------------------------------------
BEGIN;
DO $$
DECLARE
  v_count INTEGER;
  v_fallo BOOLEAN;
BEGIN
  IF current_user <> 'robotin_citas' THEN
    RAISE EXCEPTION 'FALLO: estas pruebas deben ejecutarse como robotin_citas, usuario actual: %', current_user;
  END IF;

  IF current_setting('TimeZone') <> 'America/Guatemala' THEN
    RAISE EXCEPTION 'FALLO: zona horaria inesperada para robotin_citas: %', current_setting('TimeZone');
  END IF;

  -- Lectura permitida en catálogos
  SELECT count(*) INTO v_count FROM public.servicio;
  IF v_count <> 3 THEN
    RAISE EXCEPTION 'FALLO: robotin_citas no pudo leer public.servicio (filas: %)', v_count;
  END IF;

  SELECT count(*) INTO v_count FROM public.horario_atencion;
  IF v_count = 0 THEN
    RAISE EXCEPTION 'FALLO: robotin_citas no pudo leer public.horario_atencion';
  END IF;

  -- Escritura prohibida en servicio y horario_atencion
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.servicio (nombre, descripcion, duracion_minutos)
    VALUES ('No permitido', 'Prueba', 10);
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: robotin_citas pudo insertar en public.servicio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    DELETE FROM public.horario_atencion;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: robotin_citas pudo eliminar en public.horario_atencion';
  END IF;

  -- Eliminación física prohibida en cita
  PERFORM set_config('app.rol', 'farmaceutico', true);
  PERFORM set_config('app.sucursal_id', '1', true);

  v_fallo := FALSE;
  BEGIN
    DELETE FROM public.cita WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: robotin_citas pudo ejecutar DELETE en public.cita';
  END IF;

  RAISE NOTICE '[OK] Identidad robotin_citas, permisos mínimos y bloqueo de DELETE verificados';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 2. Denegacion segura sin contexto de sesion o con variables invalidas
-- -----------------------------------------------------------------------------
BEGIN;
DO $$
DECLARE
  v_count INTEGER;
  v_updated INTEGER;
  v_fallo BOOLEAN;
BEGIN
  -- Sin ninguna variable de sesión
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron % citas sin variables de sesión', v_count;
  END IF;

  SELECT count(*) INTO v_count
  FROM public.obtener_bloques_ocupados_sucursal(
    1,
    '2026-12-21 08:00:00-06'::TIMESTAMPTZ,
    '2026-12-21 18:00:00-06'::TIMESTAMPTZ
  );
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: obtener_bloques_ocupados_sucursal devolvió filas sin contexto';
  END IF;

  UPDATE public.cita SET estado = 'cancelada';
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: se actualizaron % citas sin variables de sesión', v_updated;
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (101, 1, 1, '2026-12-21 16:00:00-06', '2026-12-21 16:15:00-06');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió INSERT sin variables de sesión';
  END IF;

  -- Rol desconocido
  PERFORM set_config('app.rol', 'administrador', true);
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.rol inválido';
  END IF;

  -- Cliente sin app.cliente_id
  PERFORM set_config('app.rol', 'cliente', true);
  PERFORM set_config('app.cliente_id', '', true);
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas a cliente sin app.cliente_id';
  END IF;

  -- Cliente con app.cliente_id no numérico
  PERFORM set_config('app.cliente_id', 'abc', true);
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.cliente_id no numérico';
  END IF;

  -- Cliente con app.cliente_id negativo
  PERFORM set_config('app.cliente_id', '-101', true);
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.cliente_id negativo';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (101, 1, 1, '2026-12-21 16:00:00-06', '2026-12-21 16:15:00-06');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió INSERT con app.cliente_id inválido';
  END IF;

  -- Farmacéutico con app.sucursal_id inválido
  PERFORM set_config('app.rol', 'farmaceutico', true);
  PERFORM set_config('app.sucursal_id', 'suc-x', true);
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.sucursal_id inválido';
  END IF;

  RAISE NOTICE '[OK] Denegación segura ante contexto ausente o inválido verificada';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 3. Rol cliente: aislamiento, inserción, exclusión de traslapes y cancelación
-- -----------------------------------------------------------------------------
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '101';

DO $$
DECLARE
  v_count INTEGER;
  v_updated INTEGER;
  v_fallo BOOLEAN;
BEGIN
  -- Solo consulta sus propias citas (citas 1 y 3)
  SELECT count(*) INTO v_count FROM public.cita;
  IF v_count <> 2 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 debía ver 2 citas, vio %', v_count;
  END IF;

  SELECT count(*) INTO v_count FROM public.cita WHERE cliente_id <> 101;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 vio citas de otro cliente';
  END IF;

  -- No puede insertar cita a nombre de otro cliente
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (102, 1, 1, '2026-12-21 11:00:00-06', '2026-12-21 11:15:00-06');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo insertar cita a nombre del cliente 102';
  END IF;

  -- No puede insertar cita ya completada o con asistencia
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (
      cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin, estado, asistencia
    )
    VALUES (101, 1, 1, '2026-12-21 11:00:00-06', '2026-12-21 11:15:00-06', 'completada', TRUE);
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo insertar cita en estado completada';
  END IF;

  -- Cita consecutiva sin traslape en sucursal 1 (09:30-10:00 tras 09:00-09:30) debe permitirse
  INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
  VALUES (101, 3, 1, '2026-12-21 09:30:00-06', '2026-12-21 10:00:00-06');

  -- Cita traslapada en misma sucursal (09:15-09:45) debe rechazarse (23P01)
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (101, 3, 1, '2026-12-21 09:15:00-06', '2026-12-21 09:45:00-06');
  EXCEPTION WHEN exclusion_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita traslapada en la misma sucursal';
  END IF;

  -- Cita simultánea en otra sucursal (sucursal 3, 09:00-09:30) debe permitirse
  INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
  VALUES (101, 3, 3, '2026-12-21 09:00:00-06', '2026-12-21 09:30:00-06');

  -- No puede cancelar cita de otro cliente (cita 2 pertenece a cliente 102)
  UPDATE public.cita SET estado = 'cancelada' WHERE id = 2;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar cita de otro cliente';
  END IF;

  -- No puede modificar campos no autorizados de su propia cita (horario, identidad, sucursal, servicio, asistencia, evento)
  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita
    SET fecha_inicio = '2026-12-21 12:00:00-06',
        fecha_fin = '2026-12-21 12:30:00-06'
    WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar el horario de su cita';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita
    SET estado = 'cancelada',
        fecha_inicio = '2026-12-21 12:00:00-06',
        fecha_fin = '2026-12-21 12:30:00-06'
    WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo alterar horario al cancelar su cita';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET cliente_id = 102, estado = 'cancelada' WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar cliente_id';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET sucursal_id = 2, estado = 'cancelada' WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar sucursal_id';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET servicio_id = 2, estado = 'cancelada' WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar servicio_id';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET estado = 'completada', asistencia = TRUE WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo registrar asistencia en su cita';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita
    SET google_calendar_event_id = 'evt_alterado', estado = 'cancelada'
    WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar google_calendar_event_id al cancelar';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita
    SET google_calendar_event_id = 'evt_sobrescrito'
    WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo sobrescribir google_calendar_event_id existente';
  END IF;

  -- Cancelación legítima de su propia cita (cita 1)
  UPDATE public.cita SET estado = 'cancelada' WHERE id = 1;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 no pudo cancelar su propia cita';
  END IF;

  -- Verificar que obtener_bloques_ocupados_sucursal devuelve bloques ocupados de otros clientes
  -- y excluye la cita 1 recién cancelada (en sucursal 1 quedan activas 09:30-10:00 y 10:00-10:30)
  SELECT count(*) INTO v_count
  FROM public.obtener_bloques_ocupados_sucursal(
    1,
    '2026-12-21 08:00:00-06'::TIMESTAMPTZ,
    '2026-12-21 12:00:00-06'::TIMESTAMPTZ
  );
  IF v_count <> 2 THEN
    RAISE EXCEPTION 'FALLO: obtener_bloques_ocupados_sucursal esperaba 2 bloques activos en sucursal 1, obtuvo %', v_count;
  END IF;

  -- No puede reactivar una cita ya cancelada
  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET estado = 'programada' WHERE id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo reactivar una cita cancelada';
  END IF;

  RAISE NOTICE '[OK] Políticas de cliente, exclusión de traslapes y protección de campos verificadas';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 4. Liberación del horario tras cancelación y asociación controlada de Google Calendar
-- -----------------------------------------------------------------------------
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '102';

DO $$
DECLARE
  v_id BIGINT;
  v_updated INTEGER;
  v_fallo BOOLEAN;
BEGIN
  INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
  VALUES (102, 3, 1, '2026-12-21 09:00:00-06', '2026-12-21 09:30:00-06')
  RETURNING id INTO v_id;

  IF v_id IS NULL THEN
    RAISE EXCEPTION 'FALLO: no se pudo reservar el horario liberado por cancelación';
  END IF;

  -- En la misma transacción de creación, sí se permite asociar google_calendar_event_id una sola vez
  UPDATE public.cita
  SET google_calendar_event_id = 'evt_creacion_102'
  WHERE id = v_id;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: cliente 102 no pudo asociar google_calendar_event_id durante la creación';
  END IF;

  -- No puede volver a sobrescribirlo ni siquiera dentro de la misma transacción
  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita
    SET google_calendar_event_id = 'evt_creacion_102_alterado'
    WHERE id = v_id;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 102 pudo sobrescribir google_calendar_event_id recién asignado';
  END IF;

  RAISE NOTICE '[OK] Liberación de horario y asociación controlada de evento verificadas (nueva cita id=%)', v_id;
END
$$;
COMMIT;

-- Verificar que en una transacción posterior un cliente NO puede asignar google_calendar_event_id
-- incluso si la cita anterior quedó con google_calendar_event_id IS NULL
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '101';

DO $$
DECLARE
  v_id_sin_evento BIGINT;
  v_fallo BOOLEAN;
BEGIN
  SELECT id INTO v_id_sin_evento
  FROM public.cita
  WHERE cliente_id = 101 AND estado = 'programada' AND google_calendar_event_id IS NULL
  LIMIT 1;

  IF v_id_sin_evento IS NULL THEN
    RAISE EXCEPTION 'FALLO: se esperaba una cita previa de cliente 101 sin google_calendar_event_id';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita
    SET google_calendar_event_id = 'evt_tardio_no_autorizado'
    WHERE id = v_id_sin_evento;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar google_calendar_event_id en una transacción posterior';
  END IF;

  RAISE NOTICE '[OK] Bloqueo de modificación tardía de google_calendar_event_id verificado';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 5. Rol farmacéutico: restricción a su propia sucursal y gestión de asistencia
-- -----------------------------------------------------------------------------
BEGIN;
SET LOCAL app.rol = 'farmaceutico';
SET LOCAL app.sucursal_id = '1';

DO $$
DECLARE
  v_count INTEGER;
  v_updated INTEGER;
  v_nueva_id BIGINT;
  v_cancel_id BIGINT;
  v_activa_id BIGINT;
  v_fallo BOOLEAN;
BEGIN
  -- Solo ve citas de sucursal 1
  SELECT count(*) INTO v_count FROM public.cita WHERE sucursal_id <> 1;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 vio citas de otra sucursal';
  END IF;

  SELECT count(*) INTO v_count FROM public.cita WHERE sucursal_id = 1;
  IF v_count <> 4 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 esperaba 4 citas, vio %', v_count;
  END IF;

  -- Puede registrar cita para cualquier cliente dentro de su sucursal
  INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
  VALUES (104, 1, 1, '2026-12-21 14:00:00-06', '2026-12-21 14:15:00-06')
  RETURNING id INTO v_nueva_id;

  INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
  VALUES (105, 1, 1, '2026-12-21 14:15:00-06', '2026-12-21 14:30:00-06')
  RETURNING id INTO v_cancel_id;

  -- No puede registrar cita en otra sucursal
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (104, 1, 2, '2026-12-21 14:00:00-06', '2026-12-21 14:15:00-06');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 pudo insertar en sucursal 2';
  END IF;

  -- Puede registrar asistencia (completada y no_asistio) y cancelar en su sucursal
  UPDATE public.cita SET estado = 'completada', asistencia = TRUE WHERE id = 2;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico no pudo registrar asistencia en cita 2';
  END IF;

  UPDATE public.cita SET estado = 'no_asistio', asistencia = FALSE WHERE id = v_nueva_id;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico no pudo registrar inasistencia';
  END IF;

  UPDATE public.cita SET estado = 'cancelada' WHERE id = v_cancel_id;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico no pudo cancelar cita de su sucursal';
  END IF;

  -- No puede modificar cita de otra sucursal (cita 4 está en sucursal 2)
  UPDATE public.cita SET estado = 'cancelada' WHERE id = 4;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 modificó cita de sucursal 2';
  END IF;

  -- No puede trasladar una cita a otra sucursal ni cambiar de cliente
  SELECT id INTO v_activa_id
  FROM public.cita
  WHERE sucursal_id = 1 AND estado = 'programada'
  LIMIT 1;

  IF v_activa_id IS NULL THEN
    RAISE EXCEPTION 'FALLO: no se encontró una cita programada en sucursal 1';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET sucursal_id = 2 WHERE id = v_activa_id;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico pudo cambiar la sucursal de una cita';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET cliente_id = 999 WHERE id = v_activa_id;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico pudo cambiar el cliente de una cita';
  END IF;

  -- No puede modificar una cita ya finalizada (cita 2 ya está completada)
  v_fallo := FALSE;
  BEGIN
    UPDATE public.cita SET estado = 'cancelada', asistencia = NULL WHERE id = 2;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico pudo modificar una cita ya completada';
  END IF;

  RAISE NOTICE '[OK] Políticas de farmacéutico, aislamiento por sucursal y asistencia verificadas';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 6. Rol gerente: lectura global exclusiva (sin escritura)
-- -----------------------------------------------------------------------------
BEGIN;
SET LOCAL app.rol = 'gerente';

DO $$
DECLARE
  v_sucursales INTEGER;
  v_estado_cita4 TEXT;
  v_updated INTEGER;
  v_fallo BOOLEAN;
BEGIN
  -- Puede consultar citas de todas las sucursales (1, 2 y 3)
  SELECT count(DISTINCT sucursal_id) INTO v_sucursales FROM public.cita;
  IF v_sucursales <> 3 THEN
    RAISE EXCEPTION 'FALLO: gerente debía ver citas de 3 sucursales, vio %', v_sucursales;
  END IF;

  -- Confirmar que cita 4 (sucursal 2) no fue alterada por el farmacéutico de sucursal 1
  SELECT estado INTO v_estado_cita4 FROM public.cita WHERE id = 4;
  IF v_estado_cita4 <> 'programada' THEN
    RAISE EXCEPTION 'FALLO: cita 4 debía seguir programada, estado actual: %', v_estado_cita4;
  END IF;

  -- No puede insertar citas
  v_fallo := FALSE;
  BEGIN
    INSERT INTO public.cita (cliente_id, servicio_id, sucursal_id, fecha_inicio, fecha_fin)
    VALUES (101, 1, 1, '2026-12-21 15:00:00-06', '2026-12-21 15:15:00-06');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: gerente pudo insertar una cita';
  END IF;

  -- No puede actualizar citas (0 filas afectadas y estado intacto)
  UPDATE public.cita SET estado = 'cancelada' WHERE id = 4;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: gerente pudo actualizar % citas', v_updated;
  END IF;

  SELECT estado INTO v_estado_cita4 FROM public.cita WHERE id = 4;
  IF v_estado_cita4 <> 'programada' THEN
    RAISE EXCEPTION 'FALLO: cita 4 cambió de estado tras intento de UPDATE por gerente';
  END IF;

  -- No puede eliminar citas
  v_fallo := FALSE;
  BEGIN
    DELETE FROM public.cita WHERE id = 4;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: gerente pudo eliminar una cita';
  END IF;

  RAISE NOTICE '[OK] Acceso global de solo lectura para gerente verificado';
END
$$;
COMMIT;
