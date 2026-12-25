from __future__ import annotations

import html
import json
from typing import Any, TypeVar

import streamlit as st

from robotin.auth.service import AuthSession
from robotin.config.settings import ROLE_LABELS
from robotin.mcp.client import PromptSpec, ResourceSpec, RobotinMCPClient
from robotin.ui.catalog import (
    PHARMACY_EMBLEM_SM_SVG,
    humanize_param_name,
    humanize_resource,
)
from robotin.utils.logger import get_logger

_MCPItemT = TypeVar("_MCPItemT", PromptSpec, ResourceSpec)


def _group_by_mcp(items: list[_MCPItemT]) -> dict[str, tuple[str, list[_MCPItemT]]]:
    groups: dict[str, tuple[str, list[_MCPItemT]]] = {}
    for item in items:
        if item.card_key not in groups:
            groups[item.card_key] = (item.card_label, [])
        groups[item.card_key][1].append(item)
    return groups


def _resolve_resource_uri(spec: ResourceSpec, values: dict[str, str]) -> tuple[str, list[str]]:
    resolved = spec.uri_template
    missing: list[str] = []
    for param in spec.parameters:
        val = (values.get(param) or "").strip()
        if not val:
            missing.append(humanize_param_name(param))
            continue
        resolved = resolved.replace(f"{{{param}}}", val)
    return resolved, missing


def _default_param_placeholder(param_name: str, uri_template: str = "") -> str:
    if param_name == "id" and uri_template.startswith("marketing://segmentos/"):
        return "ID de segmento (ej. 1)"
    placeholders = {
        "principio_activo": "Ej. paracetamol",
        "id": "ID del documento",
        "nombre": "Ej. vista_catalogo_publico",
        "sucursal": "ID de sucursal (ej. 1)",
        "fecha": "YYYY-MM-DD",
    }
    return placeholders.get(param_name, "Ingresa un valor")


def _format_preview_content(raw_content: str) -> str:
    stripped = raw_content.strip()
    if not (stripped.startswith("{") or stripped.startswith("[")):
        return stripped
    try:
        parsed = json.loads(stripped)
    except Exception:
        return stripped

    if isinstance(parsed, dict):
        lines: list[str] = []
        for key, value in parsed.items():
            label = humanize_param_name(str(key))
            if isinstance(value, list):
                lines.append(f"{label}:")
                for item in value[:6]:
                    if isinstance(item, dict):
                        summary = ", ".join(f"{humanize_param_name(str(k))}: {v}" for k, v in list(item.items())[:4])
                        lines.append(f"  - {summary}")
                    else:
                        lines.append(f"  - {item}")
            elif isinstance(value, dict):
                nested = ", ".join(f"{humanize_param_name(str(k))}: {v}" for k, v in value.items())
                lines.append(f"{label}: {nested}")
            else:
                lines.append(f"{label}: {value}")
        return "\n".join(lines)

    if isinstance(parsed, list):
        lines = []
        for item in parsed[:8]:
            if isinstance(item, dict):
                summary = " · ".join(f"{humanize_param_name(str(k))}: {v}" for k, v in list(item.items())[:3])
                lines.append(f"- {summary}")
            else:
                lines.append(f"- {item}")
        return "\n".join(lines)

    return stripped


def render_sidebar(
    auth_session: AuthSession,
    mcp_client: RobotinMCPClient,
) -> dict[str, Any]:
    logger = get_logger()
    events: dict[str, Any] = {"logout": False, "reset_chat": False}
    role_label = ROLE_LABELS.get(auth_session.user.rol, auth_session.user.rol.capitalize())

    if auth_session.user.sucursal_id is not None:
        scope_line = f"{role_label} · Sucursal {auth_session.user.sucursal_id}"
    elif auth_session.user.cliente_id is not None:
        scope_line = f"{role_label} · Cuenta #{auth_session.user.cliente_id}"
    else:
        scope_line = role_label

    with st.sidebar:
        st.html(
            f"""
            <div class="disp-rail-profile">
                <div>{PHARMACY_EMBLEM_SM_SVG}</div>
                <div>
                    <div class="disp-rail-operator">{html.escape(auth_session.user.nombre_mostrar or auth_session.user.usuario)}</div>
                    <div class="disp-rail-role">{html.escape(scope_line)}</div>
                </div>
            </div>
            """
        )

        if st.button("Nueva conversación", key="btn_new_thread", type="primary", width="stretch"):
            events["reset_chat"] = True

        card_states = mcp_client.get_card_states()
        active_count = sum(1 for card in card_states if card.connected)
        count_badge = f"{active_count}/{len(card_states)} en línea"

        st.html(
            f"""
            <div class="disp-rail-section-label">
                <span>Áreas habilitadas</span>
                <span class="disp-rail-count">{html.escape(count_badge)}</span>
            </div>
            """
        )

        area_rows: list[str] = ['<div class="disp-area-list">']
        for card in card_states:
            if card.status == "ok":
                dot_cls = "disp-dot-live"
                state_label = "En línea"
            elif card.status == "warning":
                dot_cls = "disp-dot-warn"
                state_label = "Advertencia"
            else:
                dot_cls = "disp-dot-error"
                state_label = "Sin conexión"
            tooltip = f"{card.description} ({card.error_detail})" if card.error_detail else card.description
            area_rows.append(
                f"""
                <div class="disp-area-pill" title="{html.escape(tooltip)}">
                    <span class="disp-area-left">
                        <span class="disp-dot {dot_cls}"></span>
                        <span>{html.escape(card.label)}</span>
                    </span>
                    <span class="disp-area-state">{html.escape(state_label)}</span>
                </div>
                """
            )
        area_rows.append("</div>")
        st.html("".join(area_rows))

        if st.button("Actualizar servicios", key="btn_refresh_mcp", width="stretch"):
            mcp_client.refresh_connections()
            st.rerun()

        prompts: list[PromptSpec] = mcp_client.get_allowed_prompts()
        with st.expander("Consultas guiadas - Prompts", expanded=False):
            if not prompts:
                if active_count == 0:
                    st.caption("No hay servicios en línea disponibles para consultas guiadas.")
                elif active_count < len(card_states):
                    st.caption("No hay consultas guiadas disponibles en los servicios en línea.")
                else:
                    st.caption("No hay consultas guiadas disponibles para este perfil.")
            else:
                prompt_groups = _group_by_mcp(prompts)
                if st.session_state.get("sidebar_prompt_mcp_key") not in prompt_groups:
                    st.session_state.pop("sidebar_prompt_mcp_key", None)
                selected_prompt_mcp = st.selectbox(
                    "Servicio",
                    options=list(prompt_groups.keys()),
                    format_func=lambda key: f"{prompt_groups[key][0]} ({len(prompt_groups[key][1])})",
                    key="sidebar_prompt_mcp_key",
                )
                _, mcp_prompts = prompt_groups[selected_prompt_mcp]
                selected_p_idx = st.selectbox(
                    "Tipo de consulta",
                    options=list(range(len(mcp_prompts))),
                    format_func=lambda idx: mcp_prompts[idx].title,
                    key=f"sidebar_guided_prompt_idx_{selected_prompt_mcp}",
                )
                chosen_prompt = mcp_prompts[selected_p_idx]
                st.caption(chosen_prompt.description)
                prompt_form_key = f"{chosen_prompt.card_key}_{chosen_prompt.name}"
                with st.form(f"guided_prompt_form_{prompt_form_key}", clear_on_submit=False, border=False):
                    raw_args: dict[str, str] = {}
                    for arg_field in chosen_prompt.arguments:
                        raw_args[arg_field.name] = st.text_input(
                            arg_field.label,
                            value="",
                            placeholder=arg_field.placeholder,
                            key=f"prompt_arg_{prompt_form_key}_{arg_field.name}",
                        )
                    run_prompt = st.form_submit_button("Enviar a la conversación", width="stretch")
                if run_prompt:
                    missing: list[str] = []
                    collected_args: dict[str, str] = {}
                    for arg_field in chosen_prompt.arguments:
                        val = (raw_args.get(arg_field.name) or "").strip()
                        if not val:
                            if arg_field.required:
                                missing.append(arg_field.label)
                            continue
                        collected_args[arg_field.name] = val
                    if missing:
                        st.warning(f"Completa los campos requeridos: {', '.join(missing)}.")
                    else:
                        try:
                            rendered_text = mcp_client.render_prompt(
                                chosen_prompt.card_key,
                                chosen_prompt.name,
                                collected_args,
                            )
                        except (ConnectionError, PermissionError, ValueError) as exc:
                            st.error(str(exc))
                            logger.log(
                                role=auth_session.user.rol,
                                message=f"Error en consulta guiada: {chosen_prompt.title}",
                                tool=f"{chosen_prompt.card_key}.{chosen_prompt.name}",
                                error=str(exc),
                            )
                        else:
                            st.session_state["queued_prompt"] = rendered_text
                            logger.log(
                                role=auth_session.user.rol,
                                message=f"Consulta guiada enviada: {chosen_prompt.title}",
                                tool=f"{chosen_prompt.card_key}.{chosen_prompt.name}",
                            )
                            st.rerun()

        resources = mcp_client.get_allowed_resources()
        with st.expander("Documentos de referencia", expanded=False):
            if not resources:
                if active_count == 0:
                    st.caption("No hay servicios en línea disponibles para documentos de referencia.")
                elif active_count < len(card_states):
                    st.caption("No hay documentos de referencia disponibles en los servicios en línea.")
                else:
                    st.caption("No hay documentos de consulta para este perfil.")
            else:
                resource_groups = _group_by_mcp(resources)
                if st.session_state.get("sidebar_resource_mcp_key") not in resource_groups:
                    st.session_state.pop("sidebar_resource_mcp_key", None)
                selected_resource_mcp = st.selectbox(
                    "Servicio",
                    options=list(resource_groups.keys()),
                    format_func=lambda key: f"{resource_groups[key][0]} ({len(resource_groups[key][1])})",
                    key="sidebar_resource_mcp_key",
                )
                _, mcp_resources = resource_groups[selected_resource_mcp]
                selected_r_idx = st.selectbox(
                    "Documento",
                    options=list(range(len(mcp_resources))),
                    format_func=lambda idx: humanize_resource(mcp_resources[idx].uri_template)[0],
                    key=f"sidebar_resource_idx_{selected_resource_mcp}",
                )
                chosen_res = mcp_resources[selected_r_idx]
                res_title, res_desc = humanize_resource(chosen_res.uri_template)
                st.caption(res_desc)
                res_widget_key = f"{chosen_res.card_key}_{selected_r_idx}"
                param_values: dict[str, str] = {}
                for p_name in chosen_res.parameters:
                    param_values[p_name] = st.text_input(
                        humanize_param_name(p_name),
                        value="",
                        placeholder=_default_param_placeholder(p_name, chosen_res.uri_template),
                        key=f"res_param_{res_widget_key}_{p_name}",
                    )
                col_view, col_attach = st.columns(2)
                with col_view:
                    if st.button("Consultar", key=f"res_open_{res_widget_key}", width="stretch"):
                        final_uri, missing = _resolve_resource_uri(chosen_res, param_values)
                        if missing:
                            st.warning(f"Completa los campos requeridos: {', '.join(missing)}.")
                        else:
                            try:
                                content = mcp_client.read_resource(chosen_res.card_key, final_uri)
                            except (ConnectionError, PermissionError) as exc:
                                st.error(str(exc))
                                logger.log(
                                    role=auth_session.user.rol,
                                    message=f"Error al consultar documento: {res_title} ({final_uri})",
                                    tool=f"{chosen_res.card_key}.resource",
                                    error=str(exc),
                                )
                            else:
                                st.session_state["opened_resource"] = {
                                    "uri": final_uri,
                                    "title": res_title,
                                    "card": chosen_res.card_label,
                                    "content": content,
                                }
                                logger.log(
                                    role=auth_session.user.rol,
                                    message=f"Documento consultado: {res_title} ({final_uri})",
                                    tool=f"{chosen_res.card_key}.resource",
                                )
                with col_attach:
                    if st.button("Adjuntar", key=f"res_attach_{res_widget_key}", width="stretch"):
                        final_uri, missing = _resolve_resource_uri(chosen_res, param_values)
                        if missing:
                            st.warning(f"Completa los campos requeridos: {', '.join(missing)}.")
                        else:
                            try:
                                content = mcp_client.read_resource(chosen_res.card_key, final_uri)
                            except (ConnectionError, PermissionError) as exc:
                                st.error(str(exc))
                                logger.log(
                                    role=auth_session.user.rol,
                                    message=f"Error al adjuntar documento: {res_title} ({final_uri})",
                                    tool=f"{chosen_res.card_key}.resource",
                                    error=str(exc),
                                )
                            else:
                                attached: list[dict[str, str]] = list(st.session_state.get("attached_resources", []))
                                attached = [a for a in attached if a["uri"] != final_uri]
                                attached.append(
                                    {
                                        "uri": final_uri,
                                        "title": res_title,
                                        "card": chosen_res.card_label,
                                        "content": content,
                                    }
                                )
                                st.session_state["attached_resources"] = attached
                                logger.log(
                                    role=auth_session.user.rol,
                                    message=f"Documento adjuntado al chat: {res_title} ({final_uri})",
                                    tool=f"{chosen_res.card_key}.resource",
                                )
                                st.rerun()

        opened = st.session_state.get("opened_resource")
        if opened:
            preview_title = opened.get("title") or humanize_resource(opened["uri"])[0]
            preview_body = _format_preview_content(str(opened["content"]))
            st.html(
                f"""
                <div class="disp-doc-preview">
                    <div class="disp-doc-preview-title">{html.escape(preview_title)}</div>
                    <div class="disp-doc-preview-body">{html.escape(preview_body)}</div>
                </div>
                """
            )
            if st.button("Cerrar vista previa", key="btn_close_resource_preview", width="stretch"):
                st.session_state.pop("opened_resource", None)
                st.rerun()

        st.html('<div class="disp-rail-footer"></div>')
        if st.button("Cerrar sesión", key="btn_logout", width="stretch"):
            events["logout"] = True

    return events
