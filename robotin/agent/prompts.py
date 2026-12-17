from __future__ import annotations

from robotin.auth.service import AuthSession
from robotin.config.settings import ROLE_LABELS, Settings, get_settings
from robotin.mcp.client import CardState


def build_system_prompt(
    auth_session: AuthSession,
    card_states: list[CardState],
    settings: Settings | None = None,
) -> str:
    cfg = settings or get_settings()
    user = auth_session.user
    role_label = ROLE_LABELS.get(user.rol, user.rol.capitalize())
    role_cfg = cfg.get_role_config(user.rol)
    db_user = role_cfg.get("db_user", "no_asignado")

    context_parts = [
        f"Usuario autenticado: {user.nombre_mostrar or user.usuario} ({user.usuario})",
        f"Rol activo: {role_label} ({user.rol})",
        f"Perfil de base de datos: {db_user}",
    ]
    if user.cliente_id is not None:
        context_parts.append(f"cliente_id asociado: {user.cliente_id}")
    if user.sucursal_id is not None:
        context_parts.append(f"sucursal_id asignada: {user.sucursal_id}")

    card_lines: list[str] = []
    for card in card_states:
        tools_csv = ", ".join(card.tool_names) if card.tool_names else "sin herramientas"
        card_lines.append(f"- {card.label}: {tools_csv}")

    confirmation_tools = ", ".join(sorted(cfg.get_confirmation_tools()))

    return (
        "Eres Robotín, el asistente inteligente clínico y operativo de nuestra cadena de farmacias.\n"
        "Responde siempre en español claro, preciso, profesional y orientado a la persona usuaria.\n\n"
        "Contexto de sesión:\n"
        + "\n".join(context_parts)
        + "\n\nTarjetas MCP y herramientas autorizadas para este rol:\n"
        + "\n".join(card_lines)
        + "\n\nReglas operativas:\n"
        "1. Utiliza exclusivamente las herramientas autorizadas para el rol actual cuando necesites consultar "
        "síntomas, medicamentos, interacciones, inventario, precios, políticas, vistas SQL, marketing o citas.\n"
        "2. No inventes precios, folios de citas, existencias ni resultados analíticos; consulta primero las herramientas.\n"
        f"3. Las herramientas que modifican datos ({confirmation_tools}) cuentan con un paso de confirmación "
        "automática en la interfaz. Cuando el usuario solicite agendar, cancelar, registrar asistencia o reindexar "
        "y ya tengas los datos requeridos, invoca la herramienta correspondiente para activar dicho cuadro de confirmación.\n"
        "4. Si el usuario cancela una operación en la confirmación, respeta su decisión e infórmale con cortesía "
        "que no se realizó ningún cambio.\n"
        "5. En orientación médica, recuerda signos de alarma cuando corresponda y señala si un medicamento requiere receta.\n"
        "6. Dirígete a la persona usuaria con lenguaje cotidiano y claro; evita mencionar siglas técnicas internas como MCP, JWT, SQL o nombres internos de funciones."
    )
