-- =============================================================================
-- Pruebas de permisos mínimos, exclusión de traslapes y RLS sobre esquema agenda
-- DEBE ejecutarse conectado como el usuario de aplicación: robotin_citas
-- =============================================================================

\set ON_ERROR_STOP on
SET client_encoding = 'UTF8';

-- -----------------------------------------------------------------------------
-- 1. Verificación de identidad de conexión y permisos de catálogo / DELETE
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

  -- Lectura permitida en catálogos oficiales
  SELECT count(*) INTO v_count FROM agenda.servicio;
  IF v_count <> 4 THEN
    RAISE EXCEPTION 'FALLO: robotin_citas esperaba 4 servicios en agenda.servicio, vio %', v_count;
  END IF;

  SELECT count(*) INTO v_count FROM agenda.horario_atencion;
  IF v_count <> 84 THEN
    RAISE EXCEPTION 'FALLO: robotin_citas esperaba 84 horarios en agenda.horario_atencion, vio %', v_count;
  END IF;

  -- Escritura prohibida en agenda.servicio y agenda.horario_atencion
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.servicio (servicio_id, nombre, duracion_min, plazo_cancelacion_horas)
    VALUES ('no_permitido', 'No permitido', 15, 1);
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: robotin_citas pudo insertar en agenda.servicio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    DELETE FROM agenda.horario_atencion;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: robotin_citas pudo eliminar en agenda.horario_atencion';
  END IF;

  -- Eliminación física prohibida en agenda.cita
  PERFORM set_config('app.rol', 'farmaceutico', true);
  PERFORM set_config('app.sucursal_id', '1', true);

  v_fallo := FALSE;
  BEGIN
    DELETE FROM agenda.cita WHERE cita_id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: robotin_citas pudo ejecutar DELETE en agenda.cita';
  END IF;

  RAISE NOTICE '[OK] Identidad robotin_citas, permisos mínimos y bloqueo de DELETE verificados';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 2. Denegación segura sin contexto de sesión o con variables inválidas
-- -----------------------------------------------------------------------------
BEGIN;
DO $$
DECLARE
  v_count INTEGER;
  v_updated INTEGER;
  v_fallo BOOLEAN;
BEGIN
  SELECT count(*) INTO v_count FROM agenda.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron % citas sin variables de sesión', v_count;
  END IF;

  SELECT count(*) INTO v_count
  FROM agenda.obtener_bloques_ocupados_sucursal(
    1,
    '2026-12-21 08:00:00-06'::TIMESTAMPTZ,
    '2026-12-21 18:00:00-06'::TIMESTAMPTZ
  );
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: obtener_bloques_ocupados_sucursal devolvió filas sin contexto';
  END IF;

  UPDATE agenda.cita SET estado = 'cancelada';
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: se actualizaron % citas sin variables de sesión', v_updated;
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 16:00:00-06', '2026-12-21 16:10:00-06', 'cliente');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió INSERT sin variables de sesión';
  END IF;

  PERFORM set_config('app.rol', 'administrador', true);
  SELECT count(*) INTO v_count FROM agenda.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.rol inválido';
  END IF;

  PERFORM set_config('app.rol', 'cliente', true);
  PERFORM set_config('app.cliente_id', 'abc', true);
  SELECT count(*) INTO v_count FROM agenda.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.cliente_id no numérico';
  END IF;

  PERFORM set_config('app.rol', 'farmaceutico', true);
  PERFORM set_config('app.sucursal_id', '-2', true);
  SELECT count(*) INTO v_count FROM agenda.cita;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: se expusieron citas con app.sucursal_id negativo';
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
  SELECT count(*) INTO v_count FROM agenda.cita;
  IF v_count <> 2 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 debía ver 2 citas, vio %', v_count;
  END IF;

  -- No puede insertar cita a nombre de otro cliente
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (102, 1, 'presion', '2026-12-21 11:00:00-06', '2026-12-21 11:10:00-06', 'cliente');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo insertar cita a nombre de 102';
  END IF;

  -- No puede insertar con creada_por = farmaceutico ni con asistio = TRUE
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 11:00:00-06', '2026-12-21 11:10:00-06', 'farmaceutico');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo insertar cita con creada_por=farmaceutico';
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, asistio, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 11:00:00-06', '2026-12-21 11:10:00-06', TRUE, 'cliente');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo insertar cita con asistio=TRUE';
  END IF;

  -- Cita consecutiva sin traslape en sucursal 1 (09:30-10:00 tras 09:00-09:30) debe permitirse
  INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
  VALUES (101, 1, 'asesoria', '2026-12-21 09:30:00-06', '2026-12-21 10:00:00-06', 'cliente');

  -- Cita traslapada en misma sucursal (09:15-09:45) debe rechazarse (23P01)
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'asesoria', '2026-12-21 09:15:00-06', '2026-12-21 09:45:00-06', 'cliente');
  EXCEPTION WHEN exclusion_violation THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: se permitió cita traslapada en la misma sucursal';
  END IF;

  -- Cita simultánea en otra sucursal (sucursal 3, 09:00-09:20) debe permitirse
  INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
  VALUES (101, 3, 'vacunacion', '2026-12-21 09:00:00-06', '2026-12-21 09:20:00-06', 'cliente');

  -- No puede cancelar cita ajena (cita 2 pertenece a 102)
  UPDATE agenda.cita SET estado = 'cancelada' WHERE cita_id = 2;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 modificó una cita ajena';
  END IF;

  -- No puede alterar horario, identidad, asistio, creada_por ni google_event_id existente
  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita
    SET inicio = '2026-12-21 12:00:00-06', fin = '2026-12-21 12:30:00-06'
    WHERE cita_id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo alterar el horario';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET asistio = TRUE WHERE cita_id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar asistio';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET google_event_id = 'evt_sobrescrito' WHERE cita_id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo sobrescribir google_event_id existente';
  END IF;

  -- Cancelación legítima de su propia cita (cita 1)
  UPDATE agenda.cita SET estado = 'cancelada' WHERE cita_id = 1;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: cliente 101 no pudo cancelar su propia cita';
  END IF;

  -- Verificar obtener_bloques_ocupados_sucursal (excluye cita 1 cancelada; quedan 2 activas en suc 1)
  SELECT count(*) INTO v_count
  FROM agenda.obtener_bloques_ocupados_sucursal(
    1,
    '2026-12-21 08:00:00-06'::TIMESTAMPTZ,
    '2026-12-21 12:00:00-06'::TIMESTAMPTZ
  );
  IF v_count <> 2 THEN
    RAISE EXCEPTION 'FALLO: obtener_bloques_ocupados_sucursal esperaba 2 bloques activos, obtuvo %', v_count;
  END IF;

  -- No puede reactivar cita ya cancelada
  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET estado = 'activa' WHERE cita_id = 1;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo reactivar una cita cancelada';
  END IF;

  RAISE NOTICE '[OK] Políticas de cliente, exclusión GiST y protección de campos verificadas';
END
$$;
COMMIT;

-- -----------------------------------------------------------------------------
-- 4. Liberación tras cancelación y asociación controlada de google_event_id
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
  INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
  VALUES (102, 1, 'asesoria', '2026-12-21 09:00:00-06', '2026-12-21 09:30:00-06', 'cliente')
  RETURNING cita_id INTO v_id;

  -- En la misma transacción de creación sí se permite asociar google_event_id una sola vez
  UPDATE agenda.cita SET google_event_id = 'evt_creacion_102' WHERE cita_id = v_id;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: cliente 102 no pudo asociar google_event_id durante la creación';
  END IF;

  -- No puede volver a sobrescribirlo ni siquiera dentro de la misma transacción
  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET google_event_id = 'evt_alterado_102' WHERE cita_id = v_id;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 102 pudo sobrescribir google_event_id';
  END IF;

  RAISE NOTICE '[OK] Liberación de horario y asociación controlada de google_event_id verificadas (cita_id=%)', v_id;
END
$$;
COMMIT;

-- En una transacción posterior el cliente NO puede asignar google_event_id sobre una cita previa con NULL
BEGIN;
SET LOCAL app.rol = 'cliente';
SET LOCAL app.cliente_id = '101';

DO $$
DECLARE
  v_id_sin_evento BIGINT;
  v_fallo BOOLEAN;
BEGIN
  SELECT cita_id INTO v_id_sin_evento
  FROM agenda.cita
  WHERE cliente_id = 101 AND estado = 'activa' AND google_event_id IS NULL
  LIMIT 1;

  IF v_id_sin_evento IS NULL THEN
    RAISE EXCEPTION 'FALLO: se esperaba una cita previa de cliente 101 sin google_event_id';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET google_event_id = 'evt_tardio_no_autorizado' WHERE cita_id = v_id_sin_evento;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: cliente 101 pudo modificar google_event_id en una transacción posterior';
  END IF;

  RAISE NOTICE '[OK] Bloqueo de modificación tardía de google_event_id verificado';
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
  SELECT count(*) INTO v_count FROM agenda.cita WHERE sucursal_id <> 1;
  IF v_count <> 0 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 vio citas de otra sucursal';
  END IF;

  -- Puede insertar citas para clientes dentro de su sucursal
  INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
  VALUES (104, 1, 'presion', '2026-12-21 14:00:00-06', '2026-12-21 14:10:00-06', 'farmaceutico')
  RETURNING cita_id INTO v_nueva_id;

  INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
  VALUES (105, 1, 'glucosa', '2026-12-21 14:15:00-06', '2026-12-21 14:30:00-06', 'farmaceutico')
  RETURNING cita_id INTO v_cancel_id;

  -- No puede insertar en otra sucursal
  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (104, 2, 'presion', '2026-12-21 14:00:00-06', '2026-12-21 14:10:00-06', 'farmaceutico');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 pudo insertar en sucursal 2';
  END IF;

  -- Registrar asistencia (asistio=TRUE y asistio=FALSE manteniendo estado='activa') y cancelar
  UPDATE agenda.cita SET asistio = TRUE WHERE cita_id = 2;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico no pudo registrar asistio=TRUE en cita 2';
  END IF;

  UPDATE agenda.cita SET asistio = FALSE WHERE cita_id = v_nueva_id;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico no pudo registrar asistio=FALSE';
  END IF;

  UPDATE agenda.cita SET estado = 'cancelada' WHERE cita_id = v_cancel_id;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 1 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico no pudo cancelar cita de su sucursal';
  END IF;

  -- No puede modificar cita de otra sucursal (cita 4 está en sucursal 2)
  UPDATE agenda.cita SET estado = 'cancelada' WHERE cita_id = 4;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: farmacéutico de sucursal 1 modificó cita de sucursal 2';
  END IF;

  -- No puede cambiar sucursal ni cliente de una cita activa
  SELECT cita_id INTO v_activa_id
  FROM agenda.cita
  WHERE sucursal_id = 1 AND estado = 'activa' AND asistio IS NULL
  LIMIT 1;

  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET sucursal_id = 2 WHERE cita_id = v_activa_id;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico pudo cambiar la sucursal de una cita';
  END IF;

  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET cliente_id = 999 WHERE cita_id = v_activa_id;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico pudo cambiar el cliente de una cita';
  END IF;

  -- No puede modificar una cita cuya asistencia ya fue registrada (cita 2)
  v_fallo := FALSE;
  BEGIN
    UPDATE agenda.cita SET estado = 'cancelada', asistio = NULL WHERE cita_id = 2;
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: farmacéutico pudo cancelar una cita que ya tenía asistencia registrada';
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
  SELECT count(DISTINCT sucursal_id) INTO v_sucursales FROM agenda.cita;
  IF v_sucursales <> 3 THEN
    RAISE EXCEPTION 'FALLO: gerente debía ver citas de 3 sucursales, vio %', v_sucursales;
  END IF;

  SELECT estado INTO v_estado_cita4 FROM agenda.cita WHERE cita_id = 4;
  IF v_estado_cita4 <> 'activa' THEN
    RAISE EXCEPTION 'FALLO: cita 4 debía seguir activa, estado actual: %', v_estado_cita4;
  END IF;

  v_fallo := FALSE;
  BEGIN
    INSERT INTO agenda.cita (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por)
    VALUES (101, 1, 'presion', '2026-12-21 15:00:00-06', '2026-12-21 15:10:00-06', 'cliente');
  EXCEPTION WHEN insufficient_privilege THEN
    v_fallo := TRUE;
  END;
  IF NOT v_fallo THEN
    RAISE EXCEPTION 'FALLO: gerente pudo insertar una cita';
  END IF;

  UPDATE agenda.cita SET estado = 'cancelada' WHERE cita_id = 4;
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  IF v_updated <> 0 THEN
    RAISE EXCEPTION 'FALLO: gerente pudo actualizar % citas', v_updated;
  END IF;

  v_fallo := FALSE;
  BEGIN
    DELETE FROM agenda.cita WHERE cita_id = 4;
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
