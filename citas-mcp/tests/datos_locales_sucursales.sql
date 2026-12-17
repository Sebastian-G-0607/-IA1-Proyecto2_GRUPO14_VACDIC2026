-- Datos ficticios iniciales para despliegue local (separados del esquema principal)
-- Idempotente: conserva datos existentes sin truncar ni sobrescribir registros previos.
SET TIME ZONE 'America/Guatemala';

INSERT INTO public.servicio (nombre, descripcion, duracion_minutos) VALUES
  ('Toma de presión arterial', 'Medición ambulatoria de presión arterial en farmacia', 15),
  ('Aplicación de inyección', 'Administración intramuscular o subcutánea con orden médica', 20),
  ('Consulta farmacéutica', 'Orientación sobre dosificación e interacciones medicamentosas', 30)
ON CONFLICT (nombre) DO NOTHING;

-- Horarios de lunes a sábado (08:00 a 17:00) para Sucursal 1 y Sucursal 2
INSERT INTO public.horario_atencion (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
SELECT s.id, suc.sucursal_id, d.dia, TIME '08:00', TIME '17:00'
FROM public.servicio s
CROSS JOIN (VALUES (1::BIGINT), (2::BIGINT)) AS suc(sucursal_id)
CROSS JOIN generate_series(1, 6) AS d(dia)
WHERE s.nombre IN (
  'Toma de presión arterial',
  'Aplicación de inyección',
  'Consulta farmacéutica'
)
ON CONFLICT (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin) DO NOTHING;
