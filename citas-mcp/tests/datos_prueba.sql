-- Citas ficticias exclusivas para pruebas (conserva los 4 servicios y 84 horarios oficiales)
SET client_encoding = 'UTF8';
SET TIME ZONE 'America/Guatemala';

TRUNCATE TABLE agenda.cita RESTART IDENTITY;

INSERT INTO agenda.cita (
  cliente_id,
  sucursal_id,
  servicio_id,
  inicio,
  fin,
  estado,
  asistio,
  google_event_id,
  creada_por
) VALUES
  (101, 1, 'asesoria',   '2026-12-21 09:00:00-06', '2026-12-21 09:30:00-06', 'activa', NULL, 'evt_prueba_001', 'cliente'),
  (102, 1, 'asesoria',   '2026-12-21 10:00:00-06', '2026-12-21 10:30:00-06', 'activa', NULL, 'evt_prueba_002', 'cliente'),
  (101, 2, 'presion',    '2026-12-21 09:00:00-06', '2026-12-21 09:10:00-06', 'activa', NULL, 'evt_prueba_003', 'cliente'),
  (103, 2, 'glucosa',    '2026-12-21 10:00:00-06', '2026-12-21 10:15:00-06', 'activa', NULL, 'evt_prueba_004', 'farmaceutico');
