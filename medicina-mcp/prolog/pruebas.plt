:- encoding(utf8).
:- consult('main.pl').

:- begin_tests(medicina_kb).

test(diagnostico_gripe_basico) :-
    api_diagnosticar([fiebre, dolor_de_cuerpo], 30, 65, false, [penicilina], [],
                     ok(Diags, [], false, none, _)),
    Diags = [diag(Score, gripe, 'Gripe', comun, moderada, _, alta, _, _)|_],
    Score >= 70.

test(signo_alarma_bloquea_recomendacion) :-
    api_diagnosticar([fiebre, dificultad_para_respirar], 40, 75, false, [], [],
                     ok(_, Alarmas, true, emergencias, _)),
    Alarmas \= [],
    api_recomendar(gripe, 40, 75, false, [], [], [dificultad_para_respirar],
                   alarma_referencia(emergencias, _, _)).

test(alergia_penicilina_descarta_amoxicilina) :-
    api_recomendar(faringitis_bacteriana, 30, 68, false, [penicilina], [], [],
                   ok(faringitis_bacteriana, _, [], Descartados, true, medico, _)),
    memberchk(desc(amoxicilina, _, alergia, _), Descartados).

test(embarazo_descarta_aines_y_conserva_acetaminofen) :-
    api_recomendar(dolor_de_cabeza, 28, 62, true, [], [], [],
                   ok(dolor_de_cabeza, _, Seguros, Descartados, false, none, _)),
    memberchk(med(acetaminofen, _, paracetamol, _, _, false, _), Seguros),
    memberchk(desc(ibuprofeno, _, contraindicacion, _), Descartados),
    memberchk(desc(aspirina, _, contraindicacion, _), Descartados),
    memberchk(desc(acido_acetilsalicilico, _, contraindicacion, _), Descartados).

test(edad_fuera_de_rango_rechazada) :-
    api_diagnosticar([fiebre], -5, 60, false, [], [], error(_)),
    api_recomendar(gripe, 150, 60, false, [], [], [], error(_)),
    api_recomendar(gripe, 30, 0, false, [], [], [], error(_)).

test(verificar_interacciones_pares) :-
    api_verificar_interacciones([ibuprofeno, warfarina, paracetamol], Interacciones),
    memberchk(interaccion(ibuprofeno, warfarina, grave, _), Interacciones).

test(alternativa_mismo_principio_y_terapeutica) :-
    api_alternativas(aspirina, 30, 70, false, [], [], ok(aspirina, _, _, Alts)),
    memberchk(alt(1, mismo_principio_activo, acido_acetilsalicilico, _, _, _, _, _), Alts),
    memberchk(alt(3, misma_indicacion_clinica, acetaminofen, _, _, _, _, _), Alts).

:- end_tests(medicina_kb).
