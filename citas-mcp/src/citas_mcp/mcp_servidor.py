"""Definición de capacidades MCP (herramientas, recursos y prompts) con autorización por rol."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from pydantic import AnyUrl

from citas_mcp.autenticacion import exigir_rol, obtener_usuario_actual
from citas_mcp.modelos import ErrorAutorizacion, ErrorCitas, ErrorNoEncontrado, ErrorValidacion
from citas_mcp.servicio_citas import (
    ROL_CLIENTE,
    ROL_FARMACEUTICO,
    ROLES_AGENDAR_CANCELAR,
    ROLES_AGENDA_SUCURSAL,
    ROLES_LECTURA_CATALOGO,
    ServicioCitas,
)

logger = logging.getLogger(__name__)

URI_SERVICIOS = "citas://servicios"
URI_POLITICA_CANCELACION = "citas://politica-cancelacion"
URI_PLANTILLA_AGENDA = "citas://agenda/{sucursal}/{fecha}"
_PATRON_URI_AGENDA = re.compile(r"^citas://agenda/([^/]+)/([^/]+)$")

_ROLES_HERRAMIENTAS: dict[str, frozenset[str]] = {
    "listar_servicios": ROLES_LECTURA_CATALOGO,
    "consultar_disponibilidad": ROLES_LECTURA_CATALOGO,
    "agendar_cita": ROLES_AGENDAR_CANCELAR,
    "mis_citas": ROL_CLIENTE,
    "cancelar_cita": ROLES_AGENDAR_CANCELAR,
    "agenda_sucursal": ROLES_AGENDA_SUCURSAL,
    "registrar_asistencia": ROL_FARMACEUTICO,
}

_ROLES_PROMPTS: dict[str, frozenset[str]] = {
    "agendar_guiado": ROLES_AGENDAR_CANCELAR,
    "resumen_agenda": ROLES_AGENDA_SUCURSAL,
}


def _serializar_json(datos: dict[str, Any]) -> str:
    return json.dumps(datos, ensure_ascii=False, indent=2)


def _catalogo_herramientas() -> list[types.Tool]:
    return [
        types.Tool(
            name="listar_servicios",
            description=(
                "Lista los servicios farmacéuticos disponibles en agenda.servicio "
                "(servicio_id textual, nombre, duracion_min, plazo_cancelacion_horas) "
                "y las sucursales donde se ofrecen."
            ),
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Listar servicios disponibles",
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        ),
        types.Tool(
            name="consultar_disponibilidad",
            description=(
                "Consulta los espacios disponibles para un servicio en una sucursal y fecha específica "
                "(YYYY-MM-DD), considerando horarios de atención en PostgreSQL, duración del servicio, "
                "citas activas y bloques ocupados en Google Calendar."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "servicio": {
                        "type": "string",
                        "minLength": 1,
                        "description": (
                            "Identificador textual del servicio (ej. vacunacion, presion, glucosa, asesoria) "
                            "o su nombre."
                        ),
                    },
                    "sucursal": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Identificador numérico de la sucursal (1..4).",
                    },
                    "fecha": {
                        "type": "string",
                        "pattern": r"^\d{4}-\d{2}-\d{2}$",
                        "description": "Fecha a consultar en formato YYYY-MM-DD (zona horaria America/Guatemala).",
                    },
                },
                "required": ["servicio", "sucursal", "fecha"],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Consultar disponibilidad de citas",
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=True,
            ),
        ),
        types.Tool(
            name="agendar_cita",
            description=(
                "[ACCIÓN DE ESCRITURA - REQUIERE CONFIRMACIÓN DEL USUARIO] Registra una nueva cita "
                "activa en PostgreSQL (esquema agenda) y crea su evento en Google Calendar. Para el rol "
                "cliente se usa exclusivamente el cliente_id del JWT; para farmacéutico requiere cliente_id "
                "y opera solo en su sucursal."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "servicio": {
                        "type": "string",
                        "minLength": 1,
                        "description": (
                            "Identificador textual del servicio (ej. vacunacion, presion, glucosa, asesoria) "
                            "o su nombre."
                        ),
                    },
                    "sucursal": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Identificador numérico de la sucursal (1..4).",
                    },
                    "inicio": {
                        "type": "string",
                        "description": (
                            "Fecha y hora de inicio en formato ISO-8601 "
                            "(ej. 2026-12-21T09:00:00-06:00). Zona horaria America/Guatemala."
                        ),
                    },
                    "cliente_id": {
                        "type": "integer",
                        "minimum": 1,
                        "description": (
                            "Opcional. Solo utilizado por farmacéuticos para indicar el cliente; "
                            "ignorado para el rol cliente."
                        ),
                    },
                },
                "required": ["servicio", "sucursal", "inicio"],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Agendar cita",
                readOnlyHint=False,
                destructiveHint=False,
                idempotentHint=False,
                openWorldHint=True,
            ),
        ),
        types.Tool(
            name="mis_citas",
            description=(
                "Devuelve las citas futuras del cliente autenticado, consultadas en agenda.cita "
                "bajo seguridad por filas (RLS)."
            ),
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Consultar mis citas futuras",
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        ),
        types.Tool(
            name="cancelar_cita",
            description=(
                "[ACCIÓN DESTRUCTIVA - REQUIERE CONFIRMACIÓN DEL USUARIO] Cancela una cita activa "
                "y elimina su evento en Google Calendar respetando la propiedad, la sucursal y el plazo "
                "de cancelación configurado por servicio en PostgreSQL."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "cita_id": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Identificador numérico de la cita (cita_id) a cancelar.",
                    },
                },
                "required": ["cita_id"],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Cancelar cita",
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=False,
                openWorldHint=True,
            ),
        ),
        types.Tool(
            name="agenda_sucursal",
            description=(
                "Consulta todas las citas de un día para una sucursal (servicio, cliente, horario, "
                "estado y asistencia). El farmacéutico solo accede a su sucursal; el gerente accede a todas."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sucursal": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Identificador numérico de la sucursal (1..4).",
                    },
                    "fecha": {
                        "type": "string",
                        "pattern": r"^\d{4}-\d{2}-\d{2}$",
                        "description": "Fecha de la agenda en formato YYYY-MM-DD.",
                    },
                },
                "required": ["sucursal", "fecha"],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Consultar agenda de sucursal",
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        ),
        types.Tool(
            name="registrar_asistencia",
            description=(
                "[ACCIÓN DE ESCRITURA - REQUIERE CONFIRMACIÓN DEL USUARIO] Registra en agenda.cita.asistio "
                "si el cliente asistió (true/false) en una cita activa de la sucursal del farmacéutico "
                "y actualiza el evento correspondiente en Google Calendar."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "cita_id": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Identificador numérico de la cita (cita_id).",
                    },
                    "asistio": {
                        "type": "boolean",
                        "description": "true si el cliente asistió; false si no asistió.",
                    },
                },
                "required": ["cita_id", "asistio"],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                title="Registrar asistencia de cita",
                readOnlyHint=False,
                destructiveHint=False,
                idempotentHint=False,
                openWorldHint=True,
            ),
        ),
    ]


def crear_servidor_mcp(servicio_citas: ServicioCitas) -> Server:
    """Construye el servidor MCP de Citas con control de acceso basado en rol."""
    servidor = Server(
        "robotin-citas-mcp",
        instructions=(
            "Servidor MCP de citas farmacéuticas de Robotín (zona horaria America/Guatemala, "
            "esquema oficial agenda). Solicita confirmación explícita al usuario antes de ejecutar "
            "agendar_cita, cancelar_cita o registrar_asistencia."
        ),
    )
    todas_las_herramientas = _catalogo_herramientas()

    @servidor.list_tools()
    async def listar_herramientas() -> list[types.Tool]:
        usuario = obtener_usuario_actual()
        return [
            herramienta
            for herramienta in todas_las_herramientas
            if usuario.rol in _ROLES_HERRAMIENTAS[herramienta.name]
        ]

    @servidor.call_tool()
    async def ejecutar_herramienta(
        name: str, arguments: dict[str, Any] | None
    ) -> types.CallToolResult:
        usuario = obtener_usuario_actual()
        args = arguments or {}

        roles_permitidos = _ROLES_HERRAMIENTAS.get(name)
        if roles_permitidos is None:
            return _resultado_error(f"Herramienta desconocida: '{name}'.", "HERRAMIENTA_DESCONOCIDA")

        try:
            exigir_rol(usuario, roles_permitidos)

            if name == "listar_servicios":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.listar_servicios(usuario)
                )
            elif name == "consultar_disponibilidad":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.consultar_disponibilidad(
                        usuario,
                        servicio=args.get("servicio"),
                        sucursal=args.get("sucursal"),
                        fecha=args.get("fecha"),
                    )
                )
            elif name == "agendar_cita":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.agendar_cita(
                        usuario,
                        servicio=args.get("servicio"),
                        sucursal=args.get("sucursal"),
                        inicio=args.get("inicio"),
                        cliente_id=args.get("cliente_id"),
                    )
                )
            elif name == "mis_citas":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.mis_citas(usuario)
                )
            elif name == "cancelar_cita":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.cancelar_cita(usuario, cita_id=args.get("cita_id"))
                )
            elif name == "agenda_sucursal":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.agenda_sucursal(
                        usuario,
                        sucursal=args.get("sucursal"),
                        fecha=args.get("fecha"),
                    )
                )
            elif name == "registrar_asistencia":
                resultado = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.registrar_asistencia(
                        usuario,
                        cita_id=args.get("cita_id"),
                        asistio=args.get("asistio"),
                    )
                )
            else:
                return _resultado_error(
                    f"Herramienta desconocida: '{name}'.", "HERRAMIENTA_DESCONOCIDA"
                )

            return types.CallToolResult(
                content=[types.TextContent(type="text", text=_serializar_json(resultado))],
                structuredContent=resultado,
                isError=False,
            )
        except ErrorCitas as exc:
            return _resultado_error(exc.mensaje, exc.codigo)
        except Exception:
            logger.exception("Error inesperado ejecutando herramienta MCP '%s'.", name)
            return _resultado_error(
                "Ocurrió un error interno al procesar la solicitud.",
                "ERROR_INTERNO",
            )

    @servidor.list_resources()
    async def listar_recursos() -> list[types.Resource]:
        usuario = obtener_usuario_actual()
        exigir_rol(usuario, ROLES_LECTURA_CATALOGO)
        return [
            types.Resource(
                uri=AnyUrl(URI_SERVICIOS),
                name="servicios",
                title="Catálogo de servicios y horarios de atención",
                description="Servicios oficiales, duración, plazo de cancelación, sucursales y horarios de atención.",
                mimeType="application/json",
            ),
            types.Resource(
                uri=AnyUrl(URI_POLITICA_CANCELACION),
                name="politica-cancelacion",
                title="Política de cancelación de citas",
                description="Condiciones, roles habilitados y plazo mínimo de anticipación por servicio.",
                mimeType="application/json",
            ),
        ]

    @servidor.list_resource_templates()
    async def listar_plantillas_recursos() -> list[types.ResourceTemplate]:
        usuario = obtener_usuario_actual()
        if usuario.rol not in ROLES_AGENDA_SUCURSAL:
            return []
        return [
            types.ResourceTemplate(
                uriTemplate=URI_PLANTILLA_AGENDA,
                name="agenda-sucursal",
                title="Agenda diaria de sucursal",
                description=(
                    "Agenda de citas de una sucursal para una fecha YYYY-MM-DD. "
                    "Disponible únicamente para farmacéuticos (su sucursal) y gerentes."
                ),
                mimeType="application/json",
            )
        ]

    @servidor.read_resource()
    async def leer_recurso(uri: AnyUrl) -> str:
        usuario = obtener_usuario_actual()
        uri_str = str(uri).strip()

        try:
            if uri_str == URI_SERVICIOS:
                datos = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.listar_servicios(usuario, incluir_horarios=True)
                )
                return _serializar_json(datos)

            if uri_str == URI_POLITICA_CANCELACION:
                datos = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.obtener_politica_cancelacion(usuario)
                )
                return _serializar_json(datos)

            coincidencia = _PATRON_URI_AGENDA.match(uri_str)
            if coincidencia:
                exigir_rol(usuario, ROLES_AGENDA_SUCURSAL)
                sucursal_raw, fecha_raw = coincidencia.groups()
                datos = await anyio.to_thread.run_sync(
                    lambda: servicio_citas.agenda_sucursal(
                        usuario,
                        sucursal=sucursal_raw,
                        fecha=fecha_raw,
                    )
                )
                return _serializar_json(datos)

            raise ErrorNoEncontrado(f"Recurso no encontrado: '{uri_str}'.")
        except ErrorCitas as exc:
            raise ValueError(f"[{exc.codigo}] {exc.mensaje}") from None

    @servidor.list_prompts()
    async def listar_prompts() -> list[types.Prompt]:
        usuario = obtener_usuario_actual()
        prompts: list[types.Prompt] = []

        if usuario.rol in _ROLES_PROMPTS["agendar_guiado"]:
            prompts.append(
                types.Prompt(
                    name="agendar_guiado",
                    title="Agendamiento guiado de cita",
                    description=(
                        "Guía al asistente para recopilar datos, consultar disponibilidad, "
                        "proponer horarios y pedir confirmación antes de reservar."
                    ),
                    arguments=[
                        types.PromptArgument(
                            name="servicio",
                            description="Identificador (vacunacion, presion, glucosa, asesoria) o nombre del servicio.",
                            required=True,
                        )
                    ],
                )
            )

        if usuario.rol in _ROLES_PROMPTS["resumen_agenda"]:
            prompts.append(
                types.Prompt(
                    name="resumen_agenda",
                    title="Resumen operativo de agenda",
                    description=(
                        "Guía al asistente para presentar citas activas, canceladas, horarios disponibles "
                        "y resumen de asistencia de una sucursal."
                    ),
                    arguments=[
                        types.PromptArgument(
                            name="sucursal",
                            description="Identificador numérico de la sucursal.",
                            required=True,
                        ),
                        types.PromptArgument(
                            name="fecha",
                            description="Fecha en formato YYYY-MM-DD.",
                            required=True,
                        ),
                    ],
                )
            )

        return prompts

    @servidor.get_prompt()
    async def obtener_prompt(
        name: str, arguments: dict[str, str] | None
    ) -> types.GetPromptResult:
        usuario = obtener_usuario_actual()
        args = arguments or {}

        roles_permitidos = _ROLES_PROMPTS.get(name)
        if roles_permitidos is None:
            raise ValueError(f"[NO_ENCONTRADO] Prompt desconocido: '{name}'.")

        try:
            exigir_rol(usuario, roles_permitidos)

            if name == "agendar_guiado":
                servicio_txt = str(args.get("servicio", "")).strip()
                if not servicio_txt:
                    raise ErrorValidacion("El prompt 'agendar_guiado' requiere el argumento 'servicio'.")

                nota_rol = (
                    "El usuario autenticado es un cliente: utiliza exclusivamente su identidad "
                    "del token JWT y no solicites ni envíes cliente_id."
                    if usuario.rol == "cliente"
                    else (
                        f"El usuario autenticado es un farmacéutico de la sucursal {usuario.sucursal_id}: "
                        "opera únicamente sobre esa sucursal y solicita el cliente_id del paciente antes de agendar."
                    )
                )

                instrucciones = (
                    f"Asiste al usuario para agendar una cita del servicio '{servicio_txt}' "
                    "en zona horaria America/Guatemala.\n"
                    f"1. {nota_rol}\n"
                    "2. Verifica el servicio, duración y sucursales habilitadas con `listar_servicios` o `citas://servicios`.\n"
                    "3. Solicita los datos faltantes (sucursal y fecha YYYY-MM-DD; además cliente_id si eres farmacéutico).\n"
                    "4. Consulta espacios reales con `consultar_disponibilidad(servicio, sucursal, fecha)`.\n"
                    "5. Propón horarios disponibles claros y pide confirmación explícita con servicio, sucursal, "
                    "fecha y hora exacta antes de invocar `agendar_cita`.\n"
                    "6. Informa el plazo de cancelación aplicable a ese servicio consultando `citas://politica-cancelacion`."
                )
                return types.GetPromptResult(
                    description=f"Flujo guiado para agendar '{servicio_txt}'.",
                    messages=[
                        types.PromptMessage(
                            role="user",
                            content=types.TextContent(type="text", text=instrucciones),
                        )
                    ],
                )

            if name == "resumen_agenda":
                sucursal_txt = str(args.get("sucursal", "")).strip()
                fecha_txt = str(args.get("fecha", "")).strip()
                if not sucursal_txt or not sucursal_txt.isdigit() or int(sucursal_txt) <= 0:
                    raise ErrorValidacion("El argumento 'sucursal' debe ser un entero positivo.")
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", fecha_txt):
                    raise ErrorValidacion("El argumento 'fecha' debe tener formato YYYY-MM-DD.")

                sucursal_id = int(sucursal_txt)
                if usuario.rol == "farmaceutico" and usuario.sucursal_id != sucursal_id:
                    raise ErrorAutorizacion(
                        "Solo puedes generar resúmenes de agenda para tu sucursal asignada."
                    )

                instrucciones = (
                    f"Genera un resumen ejecutivo de la agenda para la sucursal {sucursal_id} "
                    f"en la fecha {fecha_txt} (zona horaria America/Guatemala).\n"
                    f"1. Consulta `agenda_sucursal(sucursal={sucursal_id}, fecha='{fecha_txt}')` "
                    f"o el recurso `citas://agenda/{sucursal_id}/{fecha_txt}`.\n"
                    "2. Consulta los servicios vigentes con `listar_servicios` y verifica espacios libres "
                    "relevantes con `consultar_disponibilidad`.\n"
                    "3. Presenta:\n"
                    "   - Total de citas y desglose de activas, canceladas y asistencia (asistió, no asistió, pendiente).\n"
                    "   - Lista cronológica de citas del día con horario, servicio, cliente_id, estado y asistencia.\n"
                    "   - Espacios disponibles destacados para nuevas reservas.\n"
                    "4. No modifiques registros salvo solicitud y confirmación explícita (y nunca si el rol es gerente)."
                )
                return types.GetPromptResult(
                    description=f"Resumen operativo de la sucursal {sucursal_id} para {fecha_txt}.",
                    messages=[
                        types.PromptMessage(
                            role="user",
                            content=types.TextContent(type="text", text=instrucciones),
                        )
                    ],
                )

            raise ErrorNoEncontrado(f"Prompt desconocido: '{name}'.")
        except ErrorCitas as exc:
            raise ValueError(f"[{exc.codigo}] {exc.mensaje}") from None

    return servidor


def _resultado_error(mensaje: str, codigo: str) -> types.CallToolResult:
    cuerpo = {"error": mensaje, "codigo": codigo}
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_serializar_json(cuerpo))],
        structuredContent=cuerpo,
        isError=True,
    )
