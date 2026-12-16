:- encoding(utf8).
% catalogo.pl - Catálogo farmacéutico (19 productos oficiales + interacciones + alergias)

:- discontiguous medicamento/9.
:- discontiguous contraindicacion_diag/2.
:- discontiguous medicamento_alias/2.
:- discontiguous interaccion_farmaco/4.
:- discontiguous familia_alergia/2.

% 1. Aspirina (AINE marca Bayer)
medicamento(aspirina, 'Aspirina', acido_acetilsalicilico, aine,
            'tabletas 500 mg x 20', false,
            [dolor_de_cabeza],
            [embarazo_prohibido, edad_min(18), peso_min(45)],
            '500 mg cada 8 horas vía oral con alimentos (máximo 4 g/día)').
contraindicacion_diag(aspirina, gastritis).
contraindicacion_diag(aspirina, diarrea_aguda).

% 2. Ácido acetilsalicílico (AINE genérico Genfar - equivalente a Aspirina)
medicamento(acido_acetilsalicilico, 'Ácido acetilsalicílico', acido_acetilsalicilico, aine,
            'tabletas 500 mg x 20', false,
            [dolor_de_cabeza],
            [embarazo_prohibido, edad_min(18), peso_min(45)],
            '500 mg cada 8 horas vía oral con alimentos (máximo 4 g/día)').
contraindicacion_diag(acido_acetilsalicilico, gastritis).
contraindicacion_diag(acido_acetilsalicilico, diarrea_aguda).

% 3. Acetaminofén (Analgésico/antipirético seguro en embarazo y gastritis)
medicamento(acetaminofen, 'Acetaminofén', paracetamol, analgesico_antipiretico,
            'tabletas 500 mg x 24', false,
            [gripe, dolor_de_cabeza],
            [edad_min(12), peso_min(35)],
            '500 mg cada 6-8 horas vía oral (máximo 3 g/día)').
medicamento_alias(paracetamol, acetaminofen).

% 4. Ibuprofeno (AINE)
medicamento(ibuprofeno, 'Ibuprofeno', ibuprofeno, aine,
            'tabletas 400 mg x 20', false,
            [dolor_de_cabeza],
            [embarazo_prohibido, edad_min(12), peso_min(30)],
            '400 mg cada 8 horas vía oral con alimentos (máximo 1200 mg/día)').
contraindicacion_diag(ibuprofeno, gastritis).
contraindicacion_diag(ibuprofeno, diarrea_aguda).

% 5. Antigripal (Paracetamol + Fenilefrina)
medicamento(antigripal, 'Antigripal', paracetamol_fenilefrina, antigripal_combinado,
            'sobres x 10', false,
            [gripe],
            [embarazo_prohibido, edad_min(12), peso_min(35)],
            '1 sobre disuelto en agua caliente cada 8 horas').
medicamento_alias(paracetamol_fenilefrina, antigripal).

% 6. Jarabe para la tos (Dextrometorfano)
medicamento(jarabe_para_la_tos, 'Jarabe para la tos', dextrometorfano, antitusivo,
            'frasco 120 ml', false,
            [gripe],
            [embarazo_prohibido, edad_min(6), peso_min(20)],
            '10 ml cada 6-8 horas vía oral').
medicamento_alias(dextrometorfano, jarabe_para_la_tos).

% 7. Pañuelos desechables (Cuidado personal)
medicamento(panuelos_desechables, 'Pañuelos desechables', no_aplica, cuidado_personal,
            'caja x 100', false,
            [],
            [],
            'Uso externo según necesidad').

% 8. Vitamina C (Ácido ascórbico)
medicamento(vitamina_c, 'Vitamina C', acido_ascorbico, vitamina,
            'tabletas efervescentes x 10', false,
            [fatiga_de_vibranio],
            [edad_min(6)],
            '1 tableta efervescente disuelta en agua una vez al día').
medicamento_alias(acido_ascorbico, vitamina_c).

% 9. Suero oral
medicamento(suero_oral, 'Suero oral', sales_de_rehidratacion, rehidratante,
            'sobre 1 L', false,
            [diarrea_aguda],
            [],
            'Disolver 1 sobre en 1 L de agua segura; tomar tras cada evacuación líquida').
medicamento_alias(sales_de_rehidratacion, suero_oral).

% 10. Omeprazol (IBP)
medicamento(omeprazol, 'Omeprazol', omeprazol, ibp,
            'cápsulas 20 mg x 14', false,
            [gastritis],
            [edad_min(12), peso_min(30)],
            '20 mg una vez al día 30 minutos antes del desayuno').

% 11. Amoxicilina (Penicilina / betalactamico - requiere receta)
medicamento(amoxicilina, 'Amoxicilina', amoxicilina, penicilina,
            'cápsulas 500 mg x 21', true,
            [faringitis_bacteriana],
            [edad_min(12), peso_min(35)],
            '500 mg cada 8 horas por 7-10 días (venta bajo receta médica vigente)').

% 12. Loratadina (Antihistaminico)
medicamento(loratadina, 'Loratadina', loratadina, antihistaminico,
            'tabletas 10 mg x 10', false,
            [alergia_estacional],
            [edad_min(6), peso_min(20)],
            '10 mg una vez al día vía oral').

% 13. Metformina (Biguanida - requiere receta)
medicamento(metformina, 'Metformina', metformina, biguanida,
            'tabletas 850 mg x 30', true,
            [diabetes_tipo_2],
            [embarazo_prohibido, edad_min(18), peso_min(45)],
            '850 mg cada 12 horas con alimentos (venta bajo receta médica vigente)').

% 14. Bloqueador solar
medicamento(bloqueador_solar, 'Bloqueador solar', no_aplica, cuidado_personal,
            'tubo 120 ml', false,
            [],
            [],
            'Aplicar tópicamente cada 2-4 horas sobre áreas expuestas').

% 15. Suero Antigamma (Especialidad - requiere receta y firma de farmacéutico)
medicamento(suero_antigamma, 'Suero Antigamma', gammaglobulina_estabilizada, especialidad_biologica,
            'ampolla 10 ml', true,
            [fiebre_gamma],
            [embarazo_prohibido, edad_min(18), peso_min(50)],
            '1 ampolla de 10 ml bajo receta médica y firma del farmacéutico de turno').
medicamento_alias(gammaglobulina_estabilizada, suero_antigamma).

% 16. Simbiolax (Especialidad - requiere receta y firma de farmacéutico)
medicamento(simbiolax, 'Simbiolax', resonador_sonico_oral, especialidad_sonica,
            'cápsulas x 10', true,
            [simbiosis_parasitaria],
            [embarazo_prohibido, edad_min(18), peso_min(45)],
            '1 cápsula cada 12 horas bajo receta médica y firma del farmacéutico de turno').
medicamento_alias(resonador_sonico_oral, simbiolax).

% 17. Vibranium-C (Vitamina - alternativa con ácido ascórbico)
medicamento(vibranium_c, 'Vibranium-C', acido_ascorbico_vibranio, vitamina,
            'tabletas efervescentes x 10', false,
            [fatiga_de_vibranio],
            [edad_min(12)],
            '1 tableta efervescente disuelta en agua al día').
medicamento_alias(acido_ascorbico_vibranio, vibranium_c).

% 18. Multiversina (Dimenhidrinato)
medicamento(multiversina, 'Multiversina', dimenhidrinato, antihistaminico_antiemetico,
            'tabletas 50 mg x 12', false,
            [mareo_multiversal],
            [edad_min(12), peso_min(35)],
            '50 mg cada 6-8 horas vía oral según necesidad').
medicamento_alias(dimenhidrinato, multiversina).

% 19. Latverina (Especialidad - requiere receta y firma de farmacéutico)
medicamento(latverina, 'Latverina', antidoto_de_latveria, especialidad_antidoto,
            'tabletas x 7', true,
            [fiebre_de_doom],
            [embarazo_prohibido, edad_min(18), peso_min(50)],
            '1 tableta cada 24 horas por 7 días bajo receta y firma del farmacéutico de turno').
medicamento_alias(antidoto_de_latveria, latverina).

% --- Familias de alergias ---

familia_alergia(penicilina, [penicilina, penicilinas, betalactamico, betalactamicos, amoxicilina, ampicilina]).
familia_alergia(aine, [aine, aines, antiinflamatorio, ibuprofeno, aspirina, acido_acetilsalicilico, naproxeno]).
familia_alergia(salicilatos, [salicilato, salicilatos, aspirina, acido_acetilsalicilico]).
familia_alergia(paracetamol, [paracetamol, acetaminofen, antigripal, paracetamol_fenilefrina]).
familia_alergia(sulfas, [sulfa, sulfas, sulfametoxazol]).

% --- Interacciones farmacológicas ---

interaccion_farmaco(aine, warfarina, grave,
                    'Los AINEs potencian el riesgo de hemorragia grave en pacientes anticoagulados con warfarina.').
interaccion_farmaco(aine, losartan, moderada,
                    'Los AINEs reducen el efecto antihipertensivo de losartán y aumentan el riesgo de daño renal.').
interaccion_farmaco(aine, enalapril, moderada,
                    'Los AINEs disminuyen la eficacia antihipertensiva de enalapril y elevan riesgo renal.').
interaccion_farmaco(aine, aine, moderada,
                    'Combinar dos AINEs (p. ej. ibuprofeno y aspirina) duplica el riesgo de gastritis y sangrado digestivo sin mayor beneficio analgésico.').
interaccion_farmaco(paracetamol_fenilefrina, losartan, moderada,
                    'La fenilefrina en Antigripal antagoniza el efecto antihipertensivo de losartán y puede elevar la presión arterial.').
interaccion_farmaco(paracetamol_fenilefrina, paracetamol, moderada,
                    'Duplicidad de paracetamol entre Antigripal y Acetaminofén; riesgo de superar la dosis máxima hepatotóxica.').
interaccion_farmaco(paracetamol, alcohol, grave,
                    'El consumo conjunto de paracetamol y alcohol incrementa severamente el riesgo de hepatotoxicidad.').
interaccion_farmaco(omeprazol, clopidogrel, grave,
                    'Omeprazol inhibe CYP2C19 reduciendo la activación antiagregante de clopidogrel.').
interaccion_farmaco(dextrometorfano, fluoxetina, grave,
                    'Dextrometorfano con ISRS como fluoxetina puede desencadenar síndrome serotoninérgico grave.').
interaccion_farmaco(dextrometorfano, sertralina, grave,
                    'Dextrometorfano con sertralina conlleva riesgo de síndrome serotoninérgico.').
interaccion_farmaco(metformina, alcohol, moderada,
                    'Alcohol con metformina aumenta el riesgo de acidosis láctica e hipoglucemia.').
interaccion_farmaco(amoxicilina, metotrexato, grave,
                    'Las penicilinas reducen la depuración renal de metotrexato elevando su toxicidad.').
interaccion_farmaco(dimenhidrinato, alcohol, moderada,
                    'El alcohol potencia la somnolencia y depresión del sistema nervioso central provocada por dimenhidrinato.').
interaccion_farmaco(loratadina, ketoconazol, moderada,
                    'Ketoconazol inhibe el metabolismo de loratadina elevando sus concentraciones plasmáticas.').
