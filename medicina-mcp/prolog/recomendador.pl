:- encoding(utf8).
% recomendador.pl - Seguridad farmacológica, interacciones y alternativas en Prolog

alergia_coincide(AlergiaNorm, MedId, PA, Clase) :-
    (   AlergiaNorm == MedId
    ;   AlergiaNorm == PA
    ;   AlergiaNorm == Clase
    ;   familia_alergia(Familia, Miembros),
        member(AlergiaNorm, Miembros),
        (   member(MedId, Miembros)
        ;   member(PA, Miembros)
        ;   member(Clase, Miembros)
        ;   AlergiaNorm == Familia,
            (Clase == Familia ; member(PA, Miembros))
        )
    ),
    !.

% Resolver cualquier medicamento actual (nombre comercial, PA o clase) a pares comparables
terminos_farmaco(TermRaw, MedIdOut, PAOut, ClaseOut) :-
    (   resolver_medicamento_id(TermRaw, MId),
        medicamento(MId, _, PA, Clase, _, _, _, _, _)
    ->  MedIdOut = MId, PAOut = PA, ClaseOut = Clase
    ;   MedIdOut = TermRaw, PAOut = TermRaw, ClaseOut = TermRaw
    ).

par_interactua(TermA, TermB, Gravedad, Explicacion) :-
    terminos_farmaco(TermA, IdA, PAA, ClaseA),
    terminos_farmaco(TermB, IdB, PAB, ClaseB),
    member(KA, [IdA, PAA, ClaseA]),
    member(KB, [IdB, PAB, ClaseB]),
    (   interaccion_farmaco(KA, KB, Gravedad, Explicacion)
    ;   interaccion_farmaco(KB, KA, Gravedad, Explicacion)
    ),
    !.

verificar_pares_interaccion([], []).
verificar_pares_interaccion([_], []) :- !.
verificar_pares_interaccion([A|Resto], Interacciones) :-
    findall(interaccion(A, B, Grav, Exp),
            (   member(B, Resto),
                par_interactua(A, B, Grav, Exp)
            ),
            InterA),
    verificar_pares_interaccion(Resto, InterResto),
    append(InterA, InterResto, Interacciones).

% --- Reglas determinísticas de descarte ---

motivo_descarte_med(MedId, DiagId, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Tipo, Motivo) :-
    medicamento(MedId, Nombre, PA, Clase, _, _, _, Restricciones, _),
    (   member(Alergia, Alergias),
        alergia_coincide(Alergia, MedId, PA, Clase),
        Tipo = alergia,
        format(atom(Motivo), '~w descartado por alergia declarada (~w / clase ~w).', [Nombre, Alergia, Clase])
    ;   contraindicacion_diag(MedId, DiagId),
        Tipo = contraindicacion,
        format(atom(Motivo), '~w está contraindicado en ~w.', [Nombre, DiagId])
    ;   Embarazo == true,
        member(embarazo_prohibido, Restricciones),
        Tipo = contraindicacion,
        format(atom(Motivo), '~w está contraindicado durante el embarazo.', [Nombre])
    ;   member(edad_min(MinEdad), Restricciones),
        Edad < MinEdad,
        Tipo = edad,
        format(atom(Motivo), '~w requiere edad mínima de ~w años (paciente: ~w años).', [Nombre, MinEdad, Edad])
    ;   member(edad_max(MaxEdad), Restricciones),
        Edad > MaxEdad,
        Tipo = edad,
        format(atom(Motivo), '~w está restringido a pacientes hasta ~w años (paciente: ~w años).', [Nombre, MaxEdad, Edad])
    ;   member(peso_min(MinPeso), Restricciones),
        PesoKg < MinPeso,
        Tipo = edad,
        format(atom(Motivo), '~w requiere peso mínimo de ~w kg (paciente: ~w kg).', [Nombre, MinPeso, PesoKg])
    ;   member(MedAct, MedsActuales),
        par_interactua(MedId, MedAct, Grav, Exp),
        Tipo = interaccion,
        format(atom(Motivo), 'Interacción (~w) entre ~w y ~w: ~w', [Grav, Nombre, MedAct, Exp])
    ),
    !.

medicamento_es_seguro(MedId, DiagId, Edad, PesoKg, Embarazo, Alergias, MedsActuales) :-
    medicamento(MedId, _, _, _, _, _, Indicaciones, _, _),
    (   DiagId == cualquiera
    ->  true
    ;   member(DiagId, Indicaciones)
    ),
    \+ motivo_descarte_med(MedId, DiagId, Edad, PesoKg, Embarazo, Alergias, MedsActuales, _, _).

recomendar_para_diagnostico(DiagRaw, Edad, PesoKg, Embarazo, Alergias, MedsActuales, SintomasOpt, Salida) :-
    validar_paciente(Edad, PesoKg, Status, ErrMsg),
    (   Status == error
    ->  Salida = error(ErrMsg)
    ;   normalizar_lista_sintomas(SintomasOpt, SintomasNorm),
        detectar_alarmas(SintomasNorm, Alarmas),
        (   Alarmas \= []
        ->  destino_alarma_mas_urgente(Alarmas, Dest),
            Alarmas = [alarma(_, _, MotivoAlarma)|_],
            Salida = alarma_referencia(Dest, MotivoAlarma, Alarmas)
        ;   (   normalizar_diagnostico(DiagRaw, DiagId)
            ->  enfermedad_kb(DiagId, NombreDiag, _, Gravedad, RefDefault),
                findall(med(MedId, Nombre, PA, Clase, Pres, Receta, Dosis),
                        (   medicamento(MedId, Nombre, PA, Clase, Pres, Receta, Indicaciones, _, Dosis),
                            member(DiagId, Indicaciones),
                            \+ motivo_descarte_med(MedId, DiagId, Edad, PesoKg, Embarazo, Alergias, MedsActuales, _, _)
                        ),
                        Seguros),
                findall(desc(MedId, Nombre, Tipo, Motivo),
                        (   medicamento(MedId, Nombre, _, _, _, _, Indicaciones, _, _),
                            member(DiagId, Indicaciones),
                            motivo_descarte_med(MedId, DiagId, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Tipo, Motivo)
                        ),
                        Descartados),
                decidir_referencia_tratamiento(NombreDiag, Gravedad, RefDefault, Seguros, ReqRef, NivelRef, MotivoRef),
                Salida = ok(DiagId, NombreDiag, Seguros, Descartados, ReqRef, NivelRef, MotivoRef)
            ;   Salida = not_found(DiagRaw)
            )
        )
    ).

decidir_referencia_tratamiento(NombreDiag, _, _, [], true, medico, Motivo) :-
    !,
    format(atom(Motivo), 'No quedaron medicamentos seguros disponibles para ~w; referir a evaluación médica.', [NombreDiag]).
decidir_referencia_tratamiento(NombreDiag, grave, RefDefault, _, true, RefDefault, Motivo) :-
    !,
    format(atom(Motivo), '~w es una condición grave que requiere evaluación médica y receta vigente.', [NombreDiag]).
decidir_referencia_tratamiento(_, _, _, _, false, none, 'Medicamentos compatibles sin contraindicaciones registradas.').

% --- Alternativas equivalentes seguras ---

alternativas_para_medicamento(MedRaw, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Salida) :-
    validar_paciente(Edad, PesoKg, Status, ErrMsg),
    (   Status == error
    ->  Salida = error(ErrMsg)
    ;   (   resolver_medicamento_id(MedRaw, MedId)
        ->  medicamento(MedId, NombreOrig, PAOrig, ClaseOrig, _, _, IndOrig, _, _),
            findall(alt(Prioridad, TipoEquiv, AltId, AltNombre, AltPA, AltPres, AltReceta, AltDosis),
                    (   medicamento(AltId, AltNombre, AltPA, AltClase, AltPres, AltReceta, AltInd, _, AltDosis),
                        AltId \= MedId,
                        clasificar_equivalencia(PAOrig, ClaseOrig, IndOrig, AltPA, AltClase, AltInd, Prioridad, TipoEquiv),
                        \+ motivo_descarte_med(AltId, ninguna, Edad, PesoKg, Embarazo, Alergias, MedsActuales, _, _),
                        \+ (member(Diag, IndOrig), member(Diag, AltInd), motivo_descarte_med(AltId, Diag, Edad, PesoKg, Embarazo, Alergias, MedsActuales, _, _))
                    ),
                    AltsBrutas),
            sort(AltsBrutas, AltsOrdenadas),
            Salida = ok(MedId, NombreOrig, PAOrig, AltsOrdenadas)
        ;   Salida = not_found(MedRaw)
        )
    ).

clasificar_equivalencia(PA, _, _, PA, _, _, 1, mismo_principio_activo) :- !.
clasificar_equivalencia(_, Clase, _, _, Clase, _, 2, misma_clase_terapeutica) :-
    Clase \= cuidado_personal,
    !.
clasificar_equivalencia(_, _, IndOrig, _, _, AltInd, 3, misma_indicacion_clinica) :-
    member(Diag, IndOrig),
    member(Diag, AltInd),
    !.
