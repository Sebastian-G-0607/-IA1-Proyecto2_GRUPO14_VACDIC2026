:- encoding(utf8).
% api.pl - Fachada de consultas planas para janus_swi

api_diagnosticar(Sintomas, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Salida) :-
    diagnosticar_sintomas(Sintomas, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Salida).

api_recomendar(Diagnostico, Edad, PesoKg, Embarazo, Alergias, MedsActuales, SintomasOpt, Salida) :-
    recomendar_para_diagnostico(Diagnostico, Edad, PesoKg, Embarazo, Alergias, MedsActuales, SintomasOpt, Salida).

api_verificar_interacciones(Medicamentos, Interacciones) :-
    verificar_pares_interaccion(Medicamentos, Interacciones).

api_alternativas(Medicamento, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Salida) :-
    alternativas_para_medicamento(Medicamento, Edad, PesoKg, Embarazo, Alergias, MedsActuales, Salida).

api_resolver_medicamento(Entrada, MedId, Nombre, PA, Clase, Pres, Receta, Dosis) :-
    resolver_medicamento_id(Entrada, MedId),
    medicamento(MedId, Nombre, PA, Clase, Pres, Receta, _, _, Dosis).

api_listar_enfermedades(Lista) :-
    findall(enf(EnfId, Nombre, Origen, Gravedad, RefDefault, Sintomas, Minimos, Exclusiones),
            (   enfermedad_kb(EnfId, Nombre, Origen, Gravedad, RefDefault),
                findall(S-P, criterio_sintoma(EnfId, S, P), Sintomas),
                (criterio_minimo(EnfId, Minimos) -> true ; Minimos = []),
                findall(SE-ME, criterio_exclusion(EnfId, SE, ME), Exclusiones)
            ),
            Lista).

api_ficha_medicamento(PrincipioONombre, Lista) :-
    findall(ficha(MedId, Nombre, PA, Clase, Pres, Receta, Indicaciones, ContrasDiag, Restricciones, Dosis, Interacciones),
            (   medicamento(MedId, Nombre, PA, Clase, Pres, Receta, Indicaciones, Restricciones, Dosis),
                once((
                    PrincipioONombre == all
                ;   PrincipioONombre == MedId
                ;   PrincipioONombre == PA
                ;   medicamento_alias(PrincipioONombre, MedId)
                )),
                findall(C, contraindicacion_diag(MedId, C), ContrasDiag),
                findall(Otro-Grav-Exp,
                        (   (   interaccion_farmaco(PA, Otro, Grav, Exp)
                            ;   interaccion_farmaco(Otro, PA, Grav, Exp)
                            ;   interaccion_farmaco(Clase, Otro, Grav, Exp)
                            ;   interaccion_farmaco(Otro, Clase, Grav, Exp)
                            )
                        ),
                        InteraccionesBrutas),
                sort(InteraccionesBrutas, Interacciones)
            ),
            Lista).

api_signos_alarma(Lista) :-
    findall(alarma(Sintoma, Destino, Motivo), signo_alarma(Sintoma, Destino, Motivo), Lista).

% --- Sincronización dinámica desde base-datos-mcp (datos nuevos en calificación) ---

api_sync_enfermedad(EnfId, Nombre, Origen, Gravedad, ListaSintomas) :-
    retractall(enfermedad_kb(EnfId, _, _, _, _)),
    (Gravedad == grave -> Ref = medico ; Ref = none),
    assertz(enfermedad_kb(EnfId, Nombre, Origen, Gravedad, Ref)),
    retractall(criterio_sintoma(EnfId, _, _)),
    length(ListaSintomas, N),
    (   N > 0
    ->  Peso is max(15, round(100 / N)),
        forall(member(S, ListaSintomas), assertz(criterio_sintoma(EnfId, S, Peso)))
    ;   true
    ).

api_sync_producto(MedId, Nombre, PA, Pres, Receta, Indicaciones, DosisRef) :-
    (   medicamento(MedId, _, _, ClasePrev, _, _, IndPrev, RestPrev, DosisPrev)
    ->  Clase = ClasePrev,
        (Indicaciones == [] -> IndFinal = IndPrev ; IndFinal = Indicaciones),
        Restricciones = RestPrev,
        (DosisRef == '' -> DosisFinal = DosisPrev ; DosisFinal = DosisRef),
        retractall(medicamento(MedId, _, _, _, _, _, _, _, _))
    ;   Clase = general,
        IndFinal = Indicaciones,
        Restricciones = [],
        (DosisRef == '' -> DosisFinal = 'Consultar dosificación aprobada en ficha o receta médica.' ; DosisFinal = DosisRef)
    ),
    assertz(medicamento(MedId, Nombre, PA, Clase, Pres, Receta, IndFinal, Restricciones, DosisFinal)),
    (PA \= no_aplica -> (retractall(medicamento_alias(PA, MedId)), assertz(medicamento_alias(PA, MedId))) ; true).

% --- Adaptadores a diccionarios SWI-Prolog para janus_swi ---

bool_a_prolog(V, true) :- (V == true ; V == @(true) ; V == si), !.
bool_a_prolog(_, false).

bool_a_py(true, @(true)) :- !.
bool_a_py(@(true), @(true)) :- !.
bool_a_py(_, @(false)).

alarma_a_dict(alarma(Sint, Dest, Motivo), _{sintoma: Sint, destino: Dest, motivo: Motivo}).

diag_a_dict(diag(Score, EnfId, Nombre, Origen, Gravedad, _RefDef, Nivel, Criterios, Just),
            _{
                enfermedad_id: EnfId,
                nombre: Nombre,
                origen: Origen,
                gravedad: Gravedad,
                probabilidad_score: Score,
                nivel_probabilidad: Nivel,
                criterios_cumplidos: Criterios,
                justificacion_logica: Just
            }).

py_diagnosticar(Sintomas, Edad, PesoKg, EmbarazoIn, Alergias, MedsActuales, DictOut) :-
    bool_a_prolog(EmbarazoIn, Emb),
    api_diagnosticar(Sintomas, Edad, PesoKg, Emb, Alergias, MedsActuales, Salida),
    (   Salida = error(Msg)
    ->  DictOut = _{ok: @(false), error: Msg}
    ;   Salida = ok(Diags, Alarmas, ReqRef, NivelRef, MotivoRef),
        maplist(diag_a_dict, Diags, DiagsDicts),
        maplist(alarma_a_dict, Alarmas, AlarmasDicts),
        bool_a_py(ReqRef, ReqRefPy),
        DictOut = _{
            ok: @(true),
            diagnosticos: DiagsDicts,
            signos_alarma: AlarmasDicts,
            requiere_referencia: ReqRefPy,
            nivel_referencia: NivelRef,
            motivo_referencia: MotivoRef
        }
    ).

med_seguro_a_dict(med(MedId, Nombre, PA, Clase, Pres, Receta, Dosis),
                  _{
                      medicamento_id: MedId,
                      nombre: Nombre,
                      principio_activo: PA,
                      clase: Clase,
                      presentacion: Pres,
                      requiere_receta: RecetaPy,
                      dosis_referencia: Dosis
                  }) :-
    bool_a_py(Receta, RecetaPy).

med_desc_a_dict(desc(MedId, Nombre, Tipo, Motivo),
                _{
                    medicamento_id: MedId,
                    nombre: Nombre,
                    motivo_tipo: Tipo,
                    motivo: Motivo
                }).

py_recomendar(Diagnostico, Edad, PesoKg, EmbarazoIn, Alergias, MedsActuales, SintomasOpt, DictOut) :-
    bool_a_prolog(EmbarazoIn, Emb),
    api_recomendar(Diagnostico, Edad, PesoKg, Emb, Alergias, MedsActuales, SintomasOpt, Salida),
    (   Salida = error(Msg)
    ->  DictOut = _{ok: @(false), error: Msg}
    ;   Salida = not_found(Diag)
    ->  format(atom(Msg), 'Diagnóstico "~w" no encontrado en la base de conocimiento.', [Diag]),
        DictOut = _{ok: @(false), encontrado: @(false), error: Msg}
    ;   Salida = alarma_referencia(Dest, MotivoAlarma, Alarmas)
    ->  maplist(alarma_a_dict, Alarmas, AlarmasDicts),
        DictOut = _{
            ok: @(true),
            encontrado: @(true),
            recomendados: [],
            descartados: [],
            signos_alarma: AlarmasDicts,
            requiere_referencia: @(true),
            nivel_referencia: Dest,
            motivo_referencia: MotivoAlarma
        }
    ;   Salida = ok(DiagId, NombreDiag, Seguros, Descartados, ReqRef, NivelRef, MotivoRef),
        maplist(med_seguro_a_dict, Seguros, SegurosDicts),
        maplist(med_desc_a_dict, Descartados, DescDicts),
        bool_a_py(ReqRef, ReqRefPy),
        DictOut = _{
            ok: @(true),
            encontrado: @(true),
            diagnostico_id: DiagId,
            diagnostico: NombreDiag,
            recomendados: SegurosDicts,
            descartados: DescDicts,
            signos_alarma: [],
            requiere_referencia: ReqRefPy,
            nivel_referencia: NivelRef,
            motivo_referencia: MotivoRef
        }
    ).

interaccion_a_dict(interaccion(A, B, Grav, Exp),
                   _{medicamento_a: A, medicamento_b: B, gravedad: Grav, explicacion: Exp}).

py_verificar_interacciones(Medicamentos, DictOut) :-
    api_verificar_interacciones(Medicamentos, Interacciones),
    maplist(interaccion_a_dict, Interacciones, InterDicts),
    length(InterDicts, Count),
    (Count > 0 -> HayPy = @(true) ; HayPy = @(false)),
    DictOut = _{ok: @(true), hay_interacciones: HayPy, total: Count, interacciones: InterDicts}.

alt_a_dict(alt(Prioridad, TipoEquiv, AltId, AltNombre, AltPA, AltPres, AltReceta, AltDosis),
           _{
               prioridad: Prioridad,
               tipo_equivalencia: TipoEquiv,
               medicamento_id: AltId,
               nombre: AltNombre,
               principio_activo: AltPA,
               presentacion: AltPres,
               requiere_receta: RecetaPy,
               dosis_referencia: AltDosis
           }) :-
    bool_a_py(AltReceta, RecetaPy).

py_alternativas(MedRaw, Edad, PesoKg, EmbarazoIn, Alergias, MedsActuales, DictOut) :-
    bool_a_prolog(EmbarazoIn, Emb),
    api_alternativas(MedRaw, Edad, PesoKg, Emb, Alergias, MedsActuales, Salida),
    (   Salida = error(Msg)
    ->  DictOut = _{ok: @(false), error: Msg}
    ;   Salida = not_found(Med)
    ->  format(atom(Msg), 'Medicamento "~w" no encontrado en la base de conocimiento.', [Med]),
        DictOut = _{ok: @(false), encontrado: @(false), error: Msg}
    ;   Salida = ok(MedId, NombreOrig, PAOrig, Alts),
        maplist(alt_a_dict, Alts, AltsDicts),
        DictOut = _{
            ok: @(true),
            encontrado: @(true),
            medicamento_original_id: MedId,
            medicamento_original: NombreOrig,
            principio_activo_original: PAOrig,
            alternativas: AltsDicts
        }
    ).

py_resolver_medicamento(Entrada, DictOut) :-
    (   api_resolver_medicamento(Entrada, MedId, Nombre, PA, Clase, Pres, Receta, Dosis)
    ->  bool_a_py(Receta, RecetaPy),
        DictOut = _{
            encontrado: @(true),
            medicamento_id: MedId,
            nombre: Nombre,
            principio_activo: PA,
            clase: Clase,
            presentacion: Pres,
            requiere_receta: RecetaPy,
            dosis_referencia: Dosis
        }
    ;   DictOut = _{encontrado: @(false)}
    ).

sint_peso_a_dict(S-P, _{sintoma: S, peso: P}).
excl_a_dict(S-M, _{sintoma_exclusion: S, motivo: M}).

enf_a_dict(enf(EnfId, Nombre, Origen, Gravedad, RefDef, Sintomas, Minimos, Exclusiones),
           _{
               enfermedad_id: EnfId,
               nombre: Nombre,
               origen: Origen,
               gravedad: Gravedad,
               referencia_default: RefDef,
               criterios_sintoma: SintsDicts,
               criterios_minimos: Minimos,
               criterios_exclusion: ExclDicts
           }) :-
    maplist(sint_peso_a_dict, Sintomas, SintsDicts),
    maplist(excl_a_dict, Exclusiones, ExclDicts).

py_listar_enfermedades(DictsOut) :-
    api_listar_enfermedades(Lista),
    maplist(enf_a_dict, Lista, DictsOut).

inter_ficha_a_dict(Otro-Grav-Exp, _{interactua_con: Otro, gravedad: Grav, explicacion: Exp}).

ficha_a_dict(ficha(MedId, Nombre, PA, Clase, Pres, Receta, Inds, Contras, Rests, Dosis, Inters),
             _{
                 medicamento_id: MedId,
                 nombre: Nombre,
                 principio_activo: PA,
                 clase: Clase,
                 presentacion: Pres,
                 requiere_receta: RecetaPy,
                 indicaciones: Inds,
                 contraindicaciones_diagnostico: Contras,
                 restricciones: RestsStr,
                 dosis_referencia: Dosis,
                 interacciones: IntersDicts
             }) :-
    bool_a_py(Receta, RecetaPy),
    maplist(term_to_atom, Rests, RestsStr),
    maplist(inter_ficha_a_dict, Inters, IntersDicts).

py_ficha_medicamento(PrincipioONombre, DictsOut) :-
    api_ficha_medicamento(PrincipioONombre, Lista),
    maplist(ficha_a_dict, Lista, DictsOut).

py_signos_alarma(DictsOut) :-
    api_signos_alarma(Lista),
    maplist(alarma_a_dict, Lista, DictsOut).
