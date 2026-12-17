-- Datos ficticios 
SET TIME ZONE 'America/Guatemala';

TRUNCATE TABLE public.cita, public.horario_atencion, public.servicio
  RESTART IDENTITY CASCADE;

INSERT INTO public.servicio (nombre, descripcion, duracion_minutos) VALUES
  ('Toma de presión arterial', 'Medición ambulatoria de presión arterial en farmacia', 15),
  ('Aplicación de inyección', 'Administración intramuscular o subcutánea con orden médica', 20),
  ('Consulta farmacéutica', 'Orientación sobre dosificación e interacciones medicamentosas', 30);

-- Horarios ficticios para sucursales 1 y 2
INSERT INTO public.horario_atencion (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
SELECT s.id, suc.sucursal_id, d.dia, TIME '08:00', TIME '17:00'
FROM public.servicio s
CROSS JOIN (VALUES (1::BIGINT), (2::BIGINT)) AS suc(sucursal_id)
CROSS JOIN generate_series(1, 5) AS d(dia);

-- Citas iniciales ficticias para pruebas de exclusion y RLS
INSERT INTO public.cita (
  cliente_id,
  servicio_id,
  sucursal_id,
  fecha_inicio,
  fecha_fin,
  estado,
  asistencia,
  google_calendar_event_id
) VALUES
  (101, 3, 1, '2026-12-21 09:00:00-06', '2026-12-21 09:30:00-06', 'programada', NULL, 'evt_prueba_001'),
  (102, 3, 1, '2026-12-21 10:00:00-06', '2026-12-21 10:30:00-06', 'programada', NULL, 'evt_prueba_002'),
  (101, 1, 2, '2026-12-21 09:00:00-06', '2026-12-21 09:15:00-06', 'programada', NULL, 'evt_prueba_003'),
  (103, 2, 2, '2026-12-21 10:00:00-06', '2026-12-21 10:20:00-06', 'programada', NULL, 'evt_prueba_004');
