:- encoding(utf8).
% enfermedades.pl - Base de conocimiento clínica (12 enfermedades de farmacia + signos de alarma)

:- discontiguous enfermedad_kb/5.
:- discontiguous criterio_sintoma/3.
:- discontiguous criterio_minimo/2.
:- discontiguous criterio_exclusion/3.
:- discontiguous enfermedad_alias/2.
:- discontiguous sintoma_alias/2.

% --- Enfermedades comunes ---

enfermedad_kb(gripe, 'Gripe', comun, moderada, none).
criterio_sintoma(gripe, fiebre, 35).
criterio_sintoma(gripe, dolor_de_cuerpo, 35).
criterio_sintoma(gripe, congestion, 15).
criterio_sintoma(gripe, tos, 15).
criterio_minimo(gripe, [fiebre]).
enfermedad_alias(influenza, gripe).
enfermedad_alias(resfriado, gripe).
enfermedad_alias(cuadro_gripal, gripe).

enfermedad_kb(dolor_de_cabeza, 'Dolor de cabeza', comun, leve, none).
criterio_sintoma(dolor_de_cabeza, dolor_de_cabeza, 65).
criterio_sintoma(dolor_de_cabeza, sensibilidad_a_la_luz, 35).
criterio_minimo(dolor_de_cabeza, [dolor_de_cabeza]).
enfermedad_alias(cefalea, dolor_de_cabeza).
enfermedad_alias(migrana, dolor_de_cabeza).

enfermedad_kb(diarrea_aguda, 'Diarrea aguda', comun, moderada, none).
criterio_sintoma(diarrea_aguda, evacuaciones_liquidas, 65).
criterio_sintoma(diarrea_aguda, deshidratacion, 35).
criterio_minimo(diarrea_aguda, [evacuaciones_liquidas]).
enfermedad_alias(diarrea, diarrea_aguda).
enfermedad_alias(gastroenteritis, diarrea_aguda).

enfermedad_kb(gastritis, 'Gastritis', comun, leve, none).
criterio_sintoma(gastritis, ardor_de_estomago, 45).
criterio_sintoma(gastritis, acidez, 35).
criterio_sintoma(gastritis, nausea, 20).
criterio_minimo(gastritis, [ardor_de_estomago]).
enfermedad_alias(reflujo, gastritis).

enfermedad_kb(faringitis_bacteriana, 'Faringitis bacteriana', comun, moderada, none).
criterio_sintoma(faringitis_bacteriana, dolor_de_garganta_intenso, 40).
criterio_sintoma(faringitis_bacteriana, fiebre, 25).
criterio_sintoma(faringitis_bacteriana, placas_blancas, 35).
criterio_minimo(faringitis_bacteriana, [dolor_de_garganta_intenso]).
criterio_exclusion(faringitis_bacteriana, sin_placas_ni_fiebre,
                   'Ausencia de placas amigdalinas y fiebre reduce sospecha bacteriana.').
enfermedad_alias(faringitis, faringitis_bacteriana).
enfermedad_alias(amigdalitis, faringitis_bacteriana).

enfermedad_kb(alergia_estacional, 'Alergia estacional', comun, leve, none).
criterio_sintoma(alergia_estacional, estornudos, 35).
criterio_sintoma(alergia_estacional, picazon_de_ojos, 35).
criterio_sintoma(alergia_estacional, congestion, 30).
criterio_exclusion(alergia_estacional, fiebre,
                   'La presencia de fiebre orienta fuera de una rinitis alérgica simple.').
enfermedad_alias(rinitis_alergica, alergia_estacional).
enfermedad_alias(alergia, alergia_estacional).

enfermedad_kb(diabetes_tipo_2, 'Diabetes tipo 2', comun, grave, medico).
criterio_sintoma(diabetes_tipo_2, sed, 30).
criterio_sintoma(diabetes_tipo_2, orina_frecuente, 30).
criterio_sintoma(diabetes_tipo_2, glucosa_alta, 40).
criterio_minimo(diabetes_tipo_2, [glucosa_alta]).
enfermedad_alias(diabetes, diabetes_tipo_2).

% --- Enfermedades ficticias (universo Marvel) ---

enfermedad_kb(fiebre_gamma, 'Fiebre gamma', ficticia, grave, medico).
criterio_sintoma(fiebre_gamma, piel_verdosa, 40).
criterio_sintoma(fiebre_gamma, irritabilidad, 30).
criterio_sintoma(fiebre_gamma, fuerza_descontrolada, 30).
criterio_minimo(fiebre_gamma, [piel_verdosa]).

enfermedad_kb(simbiosis_parasitaria, 'Simbiosis parasitaria', ficticia, grave, medico).
criterio_sintoma(simbiosis_parasitaria, manchas_negras_en_la_piel, 40).
criterio_sintoma(simbiosis_parasitaria, voz_doble, 30).
criterio_sintoma(simbiosis_parasitaria, hambre_intensa, 30).
criterio_minimo(simbiosis_parasitaria, [manchas_negras_en_la_piel]).
enfermedad_alias(simbiosis, simbiosis_parasitaria).

enfermedad_kb(fatiga_de_vibranio, 'Fatiga de vibranio', ficticia, leve, none).
criterio_sintoma(fatiga_de_vibranio, cansancio_despues_de_usar_trajes_de_vibranio, 75).
criterio_sintoma(fatiga_de_vibranio, cansancio, 45).
enfermedad_alias(fatiga_vibranio, fatiga_de_vibranio).

enfermedad_kb(mareo_multiversal, 'Mareo multiversal', ficticia, leve, none).
criterio_sintoma(mareo_multiversal, vertigo, 45).
criterio_sintoma(mareo_multiversal, nausea, 25).
criterio_sintoma(mareo_multiversal, saltar_entre_universos, 30).
enfermedad_alias(vertigo_multiversal, mareo_multiversal).

enfermedad_kb(fiebre_de_doom, 'Fiebre de Doom', ficticia, grave, medico).
criterio_sintoma(fiebre_de_doom, piel_metalica, 40).
criterio_sintoma(fiebre_de_doom, delirios_de_grandeza, 30).
criterio_sintoma(fiebre_de_doom, deseo_de_gobernar_el_mundo, 30).
criterio_minimo(fiebre_de_doom, [piel_metalica]).

% --- Sinónimos y alias de síntomas ---

sintoma_alias(mialgias, dolor_de_cuerpo).
sintoma_alias(dolor_muscular, dolor_de_cuerpo).
sintoma_alias(cuerpo_cortado, dolor_de_cuerpo).
sintoma_alias(malestar_general, dolor_de_cuerpo).
sintoma_alias(congestion_nasal, congestion).
sintoma_alias(nariz_tapada, congestion).
sintoma_alias(tos_seca, tos).
sintoma_alias(tos_con_flema, tos).
sintoma_alias(cefalea, dolor_de_cabeza).
sintoma_alias(fotofobia, sensibilidad_a_la_luz).
sintoma_alias(diarrea, evacuaciones_liquidas).
sintoma_alias(dolor_garganta, dolor_de_garganta_intenso).
sintoma_alias(dolor_de_garganta, dolor_de_garganta_intenso).
sintoma_alias(odinofagia, dolor_de_garganta_intenso).
sintoma_alias(exudado_amigdalino, placas_blancas).
sintoma_alias(ardor_estomacal, ardor_de_estomago).
sintoma_alias(epigastralgia, ardor_de_estomago).
sintoma_alias(nauseas, nausea).
sintoma_alias(ojos_llorosos, picazon_de_ojos).
sintoma_alias(prurito_ocular, picazon_de_ojos).
sintoma_alias(polidipsia, sed).
sintoma_alias(mucha_sed, sed).
sintoma_alias(poliuria, orina_frecuente).
sintoma_alias(hiperglucemia, glucosa_alta).
sintoma_alias(mareo, vertigo).
sintoma_alias(cansancio_por_traje_de_vibranio, cansancio_despues_de_usar_trajes_de_vibranio).
sintoma_alias(fatiga, cansancio).

% --- Signos de alarma (prioridad de referencia antes de recomendar) ---

signo_alarma(dificultad_para_respirar, emergencias,
             'Dificultad para respirar es un signo de alarma crítico; acudir a emergencias de inmediato.').
signo_alarma(dolor_en_el_pecho, emergencias,
             'Dolor en el pecho puede indicar urgencia cardiovascular o pulmonar; acudir a emergencias de inmediato.').
signo_alarma(fiebre_mayor_39_mas_3_dias, medico,
             'Fiebre mayor de 39 °C o persistente por más de tres días requiere evaluación médica presencial.').
signo_alarma(convulsiones, emergencias,
             'Las convulsiones constituyen una emergencia neurológica; trasladar a emergencias.').
signo_alarma(perdida_de_conciencia, emergencias,
             'Pérdida de conciencia o síncope requiere atención médica en emergencias.').
signo_alarma(sangrado_activo, emergencias,
             'Sangrado activo o hemorragia requiere valoración inmediata en emergencias.').
signo_alarma(deshidratacion_severa, emergencias,
             'Deshidratación severa requiere hidratación intravenosa y atención en emergencias.').
signo_alarma(anafilaxia, emergencias,
             'Reacción alérgica grave con edema o dificultad respiratoria requiere emergencias de inmediato.').
signo_alarma(dolor_abdominal_intenso, medico,
             'Dolor abdominal intenso o continuo requiere valoración médica presencial antes de medicar.').

sintoma_alias(disnea, dificultad_para_respirar).
sintoma_alias(falta_de_aire, dificultad_para_respirar).
sintoma_alias(ahogo, dificultad_para_respirar).
sintoma_alias(dolor_toracico, dolor_en_el_pecho).
sintoma_alias(opresion_en_el_pecho, dolor_en_el_pecho).
sintoma_alias(fiebre_mayor_39, fiebre_mayor_39_mas_3_dias).
sintoma_alias(fiebre_mayor_de_39, fiebre_mayor_39_mas_3_dias).
sintoma_alias(fiebre_alta_mas_de_3_dias, fiebre_mayor_39_mas_3_dias).
sintoma_alias(fiebre_prolongada, fiebre_mayor_39_mas_3_dias).
sintoma_alias(desmayo, perdida_de_conciencia).
sintoma_alias(sincope, perdida_de_conciencia).
sintoma_alias(hemorragia, sangrado_activo).
sintoma_alias(vomito_con_sangre, sangrado_activo).
sintoma_alias(hinchazon_de_garganta, anafilaxia).
sintoma_alias(edema_de_labios, anafilaxia).
sintoma_alias(dolor_abdominal_alarma, dolor_abdominal_intenso).
