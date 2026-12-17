:- encoding(utf8).
% schema.pl - Esquema de hechos dinámicos para Medicina MCP (adaptado de Proyecto 1)

:- multifile enfermedad_kb/5.        % enfermedad_kb(EnfId, Nombre, Origen, Gravedad, ReferenciaDefault)
:- dynamic   enfermedad_kb/5.

:- multifile criterio_sintoma/3.     % criterio_sintoma(EnfId, SintomaNorm, Peso)
:- dynamic   criterio_sintoma/3.

:- multifile criterio_minimo/2.      % criterio_minimo(EnfId, ListaSintomasNorm)
:- dynamic   criterio_minimo/2.

:- multifile criterio_exclusion/3.   % criterio_exclusion(EnfId, SintomaNorm, Motivo)
:- dynamic   criterio_exclusion/3.

:- multifile signo_alarma/3.         % signo_alarma(SintomaNorm, Destino, Motivo)
:- dynamic   signo_alarma/3.

:- multifile enfermedad_alias/2.     % enfermedad_alias(AliasNorm, EnfId)
:- dynamic   enfermedad_alias/2.

:- multifile sintoma_alias/2.        % sintoma_alias(AliasNorm, SintomaCanonico)
:- dynamic   sintoma_alias/2.

:- multifile medicamento/9.          % medicamento(MedId, Nombre, PA, Clase, Presentación, RequiereReceta, Indicaciones, Restricciones, DosisRef)
:- dynamic   medicamento/9.

:- multifile contraindicacion_diag/2. % contraindicacion_diag(MedId, EnfId)
:- dynamic   contraindicacion_diag/2.

:- multifile medicamento_alias/2.    % medicamento_alias(AliasNorm, MedId)
:- dynamic   medicamento_alias/2.

:- multifile interaccion_farmaco/4.  % interaccion_farmaco(TermA, TermB, Gravedad, Explicación)
:- dynamic   interaccion_farmaco/4.

:- multifile familia_alergia/2.      % familia_alergia(AlergiaNorm, ListaCoincidencias)
:- dynamic   familia_alergia/2.
