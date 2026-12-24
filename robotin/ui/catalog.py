from __future__ import annotations

import base64
import json
from typing import Any


def _svg_data_uri(svg_markup: str) -> str:
    encoded = base64.b64encode(svg_markup.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


_RAW_EMBLEM = (
    '<svg width="36" height="36" viewBox="0 0 36 36" fill="none" xmlns="http://www.w3.org/2000/svg">'
    '<rect width="36" height="36" rx="10" fill="#0B6B53"/>'
    '<path d="M15.25 9.5H20.75V15.25H26.5V20.75H20.75V26.5H15.25V20.75H9.5V15.25H15.25V9.5Z" fill="#FFFFFF"/>'
    "</svg>"
)

_RAW_EMBLEM_SM = (
    '<svg width="28" height="28" viewBox="0 0 28 28" fill="none" xmlns="http://www.w3.org/2000/svg">'
    '<rect width="28" height="28" rx="8" fill="#0B6B53"/>'
    '<path d="M11.8 7.4H16.2V11.8H20.6V16.2H16.2V20.6H11.8V16.2H7.4V11.8H11.8V7.4Z" fill="#FFFFFF"/>'
    "</svg>"
)

_RAW_CLINICAL = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0B6B53" stroke-width="1.85" '
    'stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M10.5 20.5L3.5 13.5C1.5 11.5 1.5 8.2 3.5 6.2C5.5 4.2 8.8 4.2 10.8 6.2L17.8 13.2C19.8 15.2 19.8 18.5 17.8 20.5C15.8 22.5 12.5 22.5 10.5 20.5Z"/>'
    '<path d="M7 17L14 10"/>'
    "</svg>"
)

_RAW_CALENDAR = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0B6B53" stroke-width="1.85" '
    'stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<rect x="3" y="4.5" width="18" height="16.5" rx="3"/>'
    '<path d="M16 3V6"/>'
    '<path d="M8 3V6"/>'
    '<path d="M3 9.5H21"/>'
    '<path d="M9 14.5L11 16.5L15.5 12"/>'
    "</svg>"
)

_RAW_ANALYTICS = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0B6B53" stroke-width="1.85" '
    'stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M4 19.5H20"/>'
    '<path d="M7 16V11"/>'
    '<path d="M12 16V7"/>'
    '<path d="M17 16V9.5"/>'
    "</svg>"
)

_RAW_CONFIRM = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#9A4B08" stroke-width="1.85" '
    'stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M12 3L4 6.5V12C4 16.8 7.4 20.8 12 22C16.6 20.8 20 16.8 20 12V6.5L12 3Z"/>'
    '<path d="M12 8.5V12.5"/>'
    '<circle cx="12" cy="16" r="0.9" fill="#9A4B08"/>'
    "</svg>"
)

_RAW_DOCUMENT = (
    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#0B6B53" stroke-width="1.85" '
    'stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M14 3H7C5.9 3 5 3.9 5 5V19C5 20.1 5.9 21 7 21H17C18.1 21 19 20.1 19 19V8L14 3Z"/>'
    '<path d="M14 3V8H19"/>'
    '<path d="M9 13H15"/>'
    '<path d="M9 17H13"/>'
    "</svg>"
)

SVG_ICON_STYLES = f"""
.disp-icon {{
    display: inline-block;
    background-repeat: no-repeat;
    background-position: center;
    background-size: contain;
    flex-shrink: 0;
}}
.disp-icon-emblem {{
    width: 38px;
    height: 38px;
    background-image: url("{_svg_data_uri(_RAW_EMBLEM)}");
}}
.disp-icon-emblem-sm {{
    width: 28px;
    height: 28px;
    background-image: url("{_svg_data_uri(_RAW_EMBLEM_SM)}");
}}
.disp-icon-clinical {{
    width: 20px;
    height: 20px;
    background-image: url("{_svg_data_uri(_RAW_CLINICAL)}");
}}
.disp-icon-calendar {{
    width: 20px;
    height: 20px;
    background-image: url("{_svg_data_uri(_RAW_CALENDAR)}");
}}
.disp-icon-analytics {{
    width: 20px;
    height: 20px;
    background-image: url("{_svg_data_uri(_RAW_ANALYTICS)}");
}}
.disp-icon-confirm {{
    width: 20px;
    height: 20px;
    background-image: url("{_svg_data_uri(_RAW_CONFIRM)}");
}}
.disp-icon-document {{
    width: 16px;
    height: 16px;
    background-image: url("{_svg_data_uri(_RAW_DOCUMENT)}");
}}
"""

PHARMACY_EMBLEM_SVG = '<span class="disp-icon disp-icon-emblem" aria-hidden="true"></span>'
PHARMACY_EMBLEM_SM_SVG = '<span class="disp-icon disp-icon-emblem-sm" aria-hidden="true"></span>'
ICON_CLINICAL_SVG = '<span class="disp-icon disp-icon-clinical" aria-hidden="true"></span>'
ICON_CALENDAR_SVG = '<span class="disp-icon disp-icon-calendar" aria-hidden="true"></span>'
ICON_ANALYTICS_SVG = '<span class="disp-icon disp-icon-analytics" aria-hidden="true"></span>'
ICON_CONFIRM_SVG = '<span class="disp-icon disp-icon-confirm" aria-hidden="true"></span>'
ICON_DOCUMENT_SVG = '<span class="disp-icon disp-icon-document" aria-hidden="true"></span>'

ROLE_CONTEXT_COPY: dict[str, str] = {
    "cliente": "Consulta medicamentos, precios vigentes, políticas de servicio y gestiona tus citas en consultorio.",
    "farmaceutico": "Apoyo en orientación clínica, revisión de interacciones, existencias y agenda de sucursal.",
    "gerente": "Análisis de clientes, campañas de retención, reportes operativos y actualización de catálogo.",
}

RESOURCE_HUMAN_CATALOG: dict[str, tuple[str, str]] = {
    "medicina://enfermedades": (
        "Guía de padecimientos frecuentes",
        "Listado clínico de afecciones registradas y su nivel de atención.",
    ),
    "medicina://medicamentos/{principio_activo}": (
        "Ficha por principio activo",
        "Indicaciones, contraindicaciones, interacciones, dosis de referencia y requisito de receta.",
    ),
    "medicina://signos-alarma": (
        "Protocolo de signos de alarma",
        "Criterios clínicos que indican referencia médica inmediata.",
    ),
    "soporte://indice": (
        "Estado del índice del catálogo",
        "Fecha de última indexación, documentos y fragmentos indexados, modelo de embeddings y umbral.",
    ),
    "soporte://documentos": (
        "Manuales y políticas de servicio",
        "Compendio de lineamientos operativos vigentes en sucursal.",
    ),
    "soporte://documentos/{id}": (
        "Documento de soporte por folio",
        "Consulta puntual de un manual o política específica.",
    ),
    "marketing://variables": (
        "Indicadores de hábito de compra",
        "Criterios utilizados para evaluar frecuencia, recencia y consumo.",
    ),
    "marketing://segmentacion/actual": (
        "Panorama actual de grupos de clientes",
        "Resumen vigente de perfiles de compra identificados.",
    ),
    "marketing://segmentos/{id}": (
        "Perfil detallado de grupo de clientes",
        "Características comerciales de un grupo específico.",
    ),
    "marketing://modelos/abandono": (
        "Criterios de retención de clientes",
        "Indicadores para identificar clientes con menor frecuencia de visita.",
    ),
    "marketing://reglas-asociacion": (
        "Productos adquiridos en conjunto",
        "Artículos que suelen comprarse de manera complementaria.",
    ),
    "bd://vistas": (
        "Catálogo de reportes disponibles",
        "Listado de vistas informativas habilitadas para tu puesto.",
    ),
    "bd://vistas/{nombre}": (
        "Estructura de reporte específico",
        "Campos e información contenidos en el reporte seleccionado.",
    ),
    "citas://servicios": (
        "Servicios de consultorio y tarifas",
        "Atenciones clínicas disponibles, duración estimada y precios.",
    ),
    "citas://politica-cancelacion": (
        "Política de cambios y cancelaciones",
        "Plazos y requisitos para modificar o cancelar una cita.",
    ),
    "citas://agenda/{sucursal}/{fecha}": (
        "Agenda diaria por sucursal",
        "Citas programadas en una sucursal para una fecha específica.",
    ),
}

TOOL_HUMAN_LABELS: dict[str, str] = {
    "diagnosticar": "Orientación por síntomas",
    "recomendar_medicamento": "Sugerencia de medicamento",
    "verificar_interacciones": "Revisión de interacciones",
    "revisar_existencias": "Consulta de existencias",
    "sugerir_alternativa": "Búsqueda de alternativas",
    "buscar_producto": "Búsqueda en catálogo",
    "consultar_precio": "Consulta de precio y promociones",
    "consultar_politica": "Consulta de políticas de servicio",
    "reindexar_catalogo": "Actualización de índice del catálogo",
    "buscar_en_internet": "Consulta de referencia sanitaria",
    "evaluar_k": "Evaluación de grupos óptimos",
    "segmentar_clientes": "Agrupación de clientes",
    "describir_segmento": "Detalle de grupo de clientes",
    "segmento_de_cliente": "Grupo asignado a cliente",
    "riesgo_abandono": "Evaluación individual de retención",
    "clientes_en_riesgo": "Clientes prioritarios para retención",
    "productos_relacionados": "Productos complementarios",
    "proponer_campana": "Propuesta de campaña comercial",
    "listar_vistas": "Consulta de reportes disponibles",
    "describir_vista": "Estructura de reporte",
    "consultar": "Consulta de datos operativos",
    "explicar_consulta": "Revisión de consulta de datos",
    "listar_servicios": "Servicios de consultorio",
    "consultar_disponibilidad": "Consulta de horarios disponibles",
    "agendar_cita": "Registro de cita en consultorio",
    "mis_citas": "Consulta de mis citas",
    "cancelar_cita": "Cancelación de cita",
    "agenda_sucursal": "Consulta de agenda de sucursal",
    "registrar_asistencia": "Registro de asistencia a cita",
}

PARAM_HUMAN_LABELS: dict[str, str] = {
    "principio_activo": "Principio activo",
    "id": "Identificador",
    "nombre": "Nombre del reporte",
    "nombre_vista": "Reporte consultado",
    "sucursal": "Sucursal",
    "sucursal_id": "Sucursal",
    "fecha": "Fecha",
    "hora": "Horario",
    "servicio": "Servicio",
    "paciente": "Paciente",
    "cita_id": "Folio de cita",
    "motivo": "Motivo",
    "asistio": "Asistió",
    "medicamento": "Medicamento",
    "medicamentos": "Medicamentos",
    "producto": "Producto",
    "sintomas": "Síntomas",
    "duracion_dias": "Días de evolución",
    "padecimiento": "Padecimiento",
    "edad_paciente": "Edad del paciente",
    "termino": "Término buscado",
    "categoria": "Categoría",
    "tema": "Tema",
    "consulta": "Consulta",
    "sql": "Consulta solicitada",
    "k": "Cantidad de grupos",
    "k_min": "Mínimo de grupos",
    "k_max": "Máximo de grupos",
    "segmento_id": "Grupo de clientes",
    "cliente_id": "Número de cliente",
    "umbral": "Nivel mínimo de riesgo",
    "limite": "Máximo de registros",
    "objetivo": "Objetivo",
}


def humanize_tool_name(tool_name: str) -> str:
    clean = tool_name.split(".", 1)[-1] if "." in tool_name else tool_name
    if clean in TOOL_HUMAN_LABELS:
        return TOOL_HUMAN_LABELS[clean]
    return clean.replace("_", " ").capitalize()


def humanize_param_name(param_name: str) -> str:
    if param_name in PARAM_HUMAN_LABELS:
        return PARAM_HUMAN_LABELS[param_name]
    return param_name.replace("_", " ").capitalize()


def humanize_resource(uri_template: str) -> tuple[str, str]:
    if uri_template in RESOURCE_HUMAN_CATALOG:
        return RESOURCE_HUMAN_CATALOG[uri_template]
    tail = uri_template.split("://", 1)[-1].replace("/", " · ").replace("_", " ").replace("-", " ")
    return tail.capitalize(), "Documento de consulta disponible para tu perfil."


def humanize_model_name(provider: str, model_name: str) -> str:
    if provider.lower() == "openrouter":
        short_name = model_name.split("/")[-1].split(":", 1)[0].strip()
        return f"{short_name}" if short_name else "OpenRouter"
    if provider.lower() == "bedrock":
        base = model_name.split(":", 1)[0].strip()
        parts = base.split(".") if base else []
        if len(parts) >= 3 and parts[0].lower() in {"us", "eu", "apac", "global", "jp", "au"}:
            parts = parts[1:]
        if len(parts) >= 2 and parts[0].isalnum() and not parts[1].isdigit():
            parts = parts[1:]
        short_name = ".".join(parts).strip()
        return f"{short_name}" if short_name else "Amazon Bedrock"
    base = model_name.split(":", 1)[0].replace("-", " ").strip()
    formatted = " ".join(part.upper() if part.lower() in {"ai", "pro"} else part.capitalize() for part in base.split())
    return f"{formatted} (local)" if formatted else "Asistente local"


def format_human_args(args: Any) -> list[tuple[str, str]]:
    if not isinstance(args, dict) or not args:
        return []
    pairs: list[tuple[str, str]] = []
    for key, val in args.items():
        label = humanize_param_name(str(key))
        if isinstance(val, bool):
            val_str = "Sí" if val else "No"
        elif isinstance(val, list):
            val_str = ", ".join(str(v) for v in val)
        elif isinstance(val, dict):
            val_str = json.dumps(val, ensure_ascii=False)
        else:
            val_str = str(val)
        if val_str.strip():
            pairs.append((label, val_str))
    return pairs


def summarize_output_text(raw_output: Any, max_chars: int = 160) -> str:
    parsed: Any = raw_output
    if isinstance(raw_output, str):
        stripped = raw_output.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except Exception:
                parsed = stripped
        else:
            parsed = stripped

    if isinstance(parsed, dict):
        if "error" in parsed and parsed["error"]:
            text = str(parsed["error"])
        else:
            pieces: list[str] = []
            for k, v in list(parsed.items())[:3]:
                label = humanize_param_name(str(k))
                if isinstance(v, list):
                    pieces.append(f"{label}: {len(v)} registros")
                elif isinstance(v, dict):
                    pieces.append(f"{label}: detalle disponible")
                elif isinstance(v, bool):
                    pieces.append(f"{label}: {'Sí' if v else 'No'}")
                else:
                    pieces.append(f"{label}: {v}")
            text = " · ".join(pieces) if pieces else "Consulta completada."
    elif isinstance(parsed, list):
        text = f"{len(parsed)} resultados encontrados."
    else:
        text = str(parsed).strip() or "Consulta completada."

    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3] + "..."
