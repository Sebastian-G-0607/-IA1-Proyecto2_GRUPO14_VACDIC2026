:- encoding(utf8).
% inferencia.pl - Validación de paciente, detección de alarmas y motor diagnóstico

validar_paciente(Edad, PesoKg, ok, '') :-
    number(Edad),
    number(PesoKg),
    Edad >= 0,
    Edad =< 130,
    PesoKg > 0,
    PesoKg =< 400,
    !.
validar_paciente(Edad, _, error, 'La edad debe estar entre 0 y 130 años.') :-
    (\+ number(Edad) ; Edad < 0 ; Edad > 130),
    !.
validar_paciente(_, PesoKg, error, 'El peso debe ser mayor a 0 kg y menor o igual a 400 kg.') :-
    (\+ number(PesoKg) ; PesoKg =< 0 ; PesoKg > 400),
    !.

normalizar_sintoma(Entrada, Canonico) :-
    (   sintoma_alias(Entrada, Canonico)
    ->  true
    ;   Canonico = Entrada
    ).

normalizar_lista_sintomas([], []).
normalizar_lista_sintomas([H|T], [NH|NT]) :-
    normalizar_sintoma(H, NH),
    normalizar_lista_sintomas(T, NT).

normalizar_diagnostico(Entrada, EnfId) :-
    (   enfermedad_kb(Entrada, _, _, _, _)
    ->  EnfId = Entrada
    ;   enfermedad_alias(Entrada, EnfId)
    ).

resolver_medicamento_id(Entrada, MedId) :-
    (   medicamento(Entrada, _, _, _, _, _, _, _, _)
    ->  MedId = Entrada
    ;   medicamento_alias(Entrada, MedId)
    ).

miembro_exacto(X, [X|_]) :- !.
miembro_exacto(X, [_|T]) :-
    miembro_exacto(X, T).

sumar_pesos([], 0).
sumar_pesos([P|R], Total) :-
    sumar_pesos(R, Sub),
    Total is P + Sub.

% --- Detección de signos de alarma ---

detectar_alarmas([], []) :- !.
detectar_alarmas(SintomasNorm, Alarmas) :-
    findall(alarma(Sint, Destino, Motivo),
            (   member(Sint, SintomasNorm),
                signo_alarma(Sint, Destino, Motivo)
            ),
            AlarmasBrutas),
    sort(AlarmasBrutas, Alarmas).

destino_alarma_mas_urgente(Alarmas, emergencias) :-
    member(alarma(_, emergencias, _), Alarmas),
    !.
destino_alarma_mas_urgente(Alarmas, medico) :-
    member(alarma(_, medico, _), Alarmas),
    !.
destino_alarma_mas_urgente([], none).

% --- Evaluación de compatibilidad y puntaje por enfermedad ---

cumple_minimo_enf(EnfId, SintomasNorm) :-
    criterio_minimo(EnfId, Requeridos),
    !,
    forall(member(S, Requeridos), miembro_exacto(S, SintomasNorm)).
cumple_minimo_enf(_, _).

enfermedad_excluida(EnfId, SintomasNorm, Motivo) :-
    criterio_exclusion(EnfId, SintExc, Motivo),
    miembro_exacto(SintExc, SintomasNorm).

clasificar_probabilidad(0, descartada) :- !.
clasificar_probabilidad(Score, alta) :- Score >= 70, !.
clasificar_probabilidad(Score, media) :- Score >= 40, !.
clasificar_probabilidad(_, baja).

evaluar_enfermedad(EnfId, SintomasNorm, Resultado) :-
    enfermedad_kb(EnfId, Nombre, Origen, Gravedad, RefDefault),
    findall(S-P,
            (   criterio_sintoma(EnfId, S, P),
                miembro_exacto(S, SintomasNorm)
            ),
            Coincidencias),
    Coincidencias \= [],
    findall(S, member(S-_, Coincidencias), CriteriosCumplidos),
    findall(P, member(_-P, Coincidencias), Pesos),
    (   enfermedad_excluida(EnfId, SintomasNorm, MotivoExc)
    ->  Score = 0,
        Nivel = descartada,
        Justificacion = [MotivoExc]
    ;   sumar_pesos(Pesos, Raw),
        (   cumple_minimo_enf(EnfId, SintomasNorm)
        ->  BonoMin = 10,
            MsgMin = 'Cumple criterio mínimo clínico'
        ;   BonoMin = 0,
            MsgMin = 'Coincidencia parcial sin criterio mínimo completo'
        ),
        Total is Raw + BonoMin,
        (Total > 100 -> Score = 100 ; Score = Total),
        clasificar_probabilidad(Score, Nivel),
        findall(J,
                (   member(Crit-Pts, Coincidencias),
                    format(atom(J), 'Síntoma ~w aporta +~w pts a ~w', [Crit, Pts, Nombre])
                ),
                JustSint),
        append(JustSint, [MsgMin], Justificacion)
    ),
    Score > 0,
    Resultado = diag(Score, EnfId, Nombre, Origen, Gravedad, RefDefault, Nivel, CriteriosCumplidos, Justificacion).

diagnosticar_sintomas(SintomasRaw, Edad, PesoKg, _Embarazo, _Alergias, _MedsActuales, Salida) :-
    validar_paciente(Edad, PesoKg, Status, ErrMsg),
    (   Status == error
    ->  Salida = error(ErrMsg)
    ;   SintomasRaw == []
    ->  Salida = error('Debe proporcionar al menos un síntoma para realizar el diagnóstico.')
    ;   normalizar_lista_sintomas(SintomasRaw, SintomasNorm),
        detectar_alarmas(SintomasNorm, Alarmas),
        findall(D, evaluar_enfermedad(_, SintomasNorm, D), DiagsBrutos),
        sort(1, @>=, DiagsBrutos, Diagnosticos),
        decidir_referencia_diagnostico(Alarmas, Diagnosticos, ReqRef, NivelRef, MotivoRef),
        Salida = ok(Diagnosticos, Alarmas, ReqRef, NivelRef, MotivoRef)
    ).

decidir_referencia_diagnostico(Alarmas, _, true, Nivel, Motivo) :-
    Alarmas \= [],
    !,
    destino_alarma_mas_urgente(Alarmas, Nivel),
    Alarmas = [alarma(_, _, Motivo)|_].
decidir_referencia_diagnostico([], [diag(_, _, Nombre, _, grave, RefDefault, _, _, _)|_], true, RefDefault, Motivo) :-
    !,
    format(atom(Motivo), '~w es una condición grave que requiere evaluación médica y receta vigente.', [Nombre]).
decidir_referencia_diagnostico([], [], true, medico,
                               'Los síntomas proporcionados no coinciden claramente con los cuadros de la base de conocimiento; referir a valoración médica.') :- !.
decidir_referencia_diagnostico([], _, false, none, 'Cuadro compatible manejable bajo orientación farmacéutica responsable.').
