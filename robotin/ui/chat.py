from __future__ import annotations

import html
import re
from typing import Any

import streamlit as st
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.types import Command

from robotin.auth.service import AuthSession
from robotin.config.llm_factory import LLMFactory
from robotin.config.settings import ROLE_LABELS, Settings
from robotin.mcp.client import CardState
from robotin.ui.catalog import (
    ICON_CONFIRM_SVG,
    ICON_DOCUMENT_SVG,
    PHARMACY_EMBLEM_SM_SVG,
    PHARMACY_EMBLEM_SVG,
    ROLE_CONTEXT_COPY,
    format_human_args,
    humanize_resource,
    humanize_tool_name,
)
from robotin.utils.logger import get_logger

QUICK_STARTERS_BY_ROLE: dict[str, list[tuple[str, str]]] = {
    "cliente": [
        (
            "Consultar precio y presentaciones",
            "Ayúdame a consultar el precio vigente y las presentaciones disponibles de un medicamento.",
        ),
        (
            "Ver servicios de consultorio",
            "¿Qué servicios clínicos en consultorio tienen disponibles y qué horarios hay?",
        ),
        (
            "Agendar una cita",
            "Quiero agendar una cita en consultorio. ¿Qué datos necesitas para consultar disponibilidad?",
        ),
    ],
    "farmaceutico": [
        (
            "Orientación clínica y existencias",
            "Necesito orientación clínica para un paciente y revisar existencias en mi sucursal.",
        ),
        (
            "Verificar interacciones",
            "Ayúdame a verificar posibles interacciones farmacológicas entre medicamentos.",
        ),
        (
            "Consultar agenda de sucursal",
            "Muéstrame la agenda de citas programadas para mi sucursal.",
        ),
    ],
    "gerente": [
        (
            "Segmentación y retención",
            "Analiza los segmentos actuales de clientes y muestra los clientes prioritarios para retención.",
        ),
        (
            "Consultar reportes disponibles",
            "Muestra las vistas y reportes operativos disponibles para mi perfil.",
        ),
        (
            "Actualizar índice del catálogo",
            "Necesito ejecutar la actualización del índice del catálogo de soporte.",
        ),
    ],
}

_ATTACHMENT_MARKER = "\n\nConsulta del usuario:\n"
_ATTACHMENT_HEADER_RE = re.compile(r"\[(?:Recurso|Documento) adjunto ([^\]]+)\]")

_PROVIDER_LABELS: dict[str, str] = {
    "ollama": "Asistente local (Ollama)",
    "openrouter": "OpenRouter",
    "bedrock": "Amazon Bedrock",
}


def _extract_visible_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return str(content).strip()


def _compose_message_with_attachments(user_text: str) -> str:
    attached: list[dict[str, str]] = list(st.session_state.get("attached_resources", []))
    if not attached:
        return user_text
    blocks = [
        f"[Documento adjunto {item.get('title') or item['uri']}]\n{item['content']}"
        for item in attached
    ]
    st.session_state["attached_resources"] = []
    return "\n\n".join(blocks) + f"{_ATTACHMENT_MARKER}{user_text}"


def _parse_user_message_for_display(raw_text: str) -> tuple[list[str], str]:
    if _ATTACHMENT_MARKER not in raw_text:
        return [], raw_text
    prefix, question = raw_text.split(_ATTACHMENT_MARKER, 1)
    titles = [m.strip() for m in _ATTACHMENT_HEADER_RE.findall(prefix) if m.strip()]
    friendly_titles = [
        humanize_resource(t)[0] if "://" in t else t
        for t in titles
    ]
    return friendly_titles, question.strip()


def _render_model_selector(
    settings: Settings,
    llm_label: str,
    has_error: bool = False,
) -> None:
    bar_key = "chat_composer_bar_error" if has_error else "chat_composer_bar"
    with st.container(key=bar_key):
        with st.popover(
            llm_label,
            key="chat_model_popover",
            width="content",
            help="Cambiar motor y versión del modelo de respuesta",
        ):
            st.html(
                """
                <div class="disp-model-pop-title">Modelo de respuesta</div>
                <div class="disp-model-pop-sub">Elige el proveedor y la versión activa para esta conversación.</div>
                """
            )
            current_provider = st.session_state.get("llm_provider", settings.llm_provider)
            provider_options = list(_PROVIDER_LABELS)
            provider_index = provider_options.index(current_provider) if current_provider in provider_options else 0
            selected_provider = st.selectbox(
                "Motor de respuesta",
                options=provider_options,
                index=provider_index,
                format_func=lambda p: _PROVIDER_LABELS.get(p, p),
                key="chat_provider_select",
                filter_mode=None,
            )

            if selected_provider == "ollama":
                installed_models = LLMFactory.list_ollama_models(settings.ollama_base_url)
                current_model = (
                    st.session_state.get("llm_model", settings.ollama_model)
                    if current_provider == "ollama"
                    else settings.ollama_model
                )
                if installed_models:
                    if current_model not in installed_models:
                        current_model = LLMFactory.resolve_ollama_model(current_model, settings.ollama_base_url)
                    selected_model = st.selectbox(
                        "Versión del modelo",
                        options=installed_models,
                        index=installed_models.index(current_model),
                        key="chat_ollama_model_select",
                        filter_mode=None,
                    )
                else:
                    selected_model = st.text_input(
                        "Versión del modelo",
                        value=current_model,
                        key="chat_ollama_model_input",
                        disabled=True,
                    )
            elif selected_provider == "openrouter":
                default_openrouter = (
                    st.session_state.get("llm_model", settings.openrouter_model)
                    if current_provider == "openrouter"
                    else settings.openrouter_model
                )
                selected_model = st.text_input(
                    "Versión del modelo",
                    value=default_openrouter,
                    key="chat_openrouter_model_input",
                    disabled=True,
                )
            else:
                default_bedrock = (
                    st.session_state.get("llm_model", settings.bedrock_model)
                    if current_provider == "bedrock"
                    else settings.bedrock_model
                )
                selected_model = st.text_input(
                    "Versión del modelo",
                    value=default_bedrock,
                    key="chat_bedrock_model_input",
                    disabled=True,
                )

            if st.button("Aplicar modelo", key="btn_apply_llm", type="primary", width="stretch"):
                cleaned_model = selected_model.strip()
                if not cleaned_model:
                    st.warning("Ingresa un identificador de modelo válido.")
                else:
                    st.session_state["llm_provider"] = selected_provider
                    st.session_state["llm_model"] = cleaned_model
                    st.rerun()


def render_workspace_header(
    auth_session: AuthSession,
    card_states: list[CardState],
    settings: Settings,
) -> None:
    role_key = auth_session.user.rol
    role_label = ROLE_LABELS.get(role_key, role_key.capitalize())
    if auth_session.user.sucursal_id is not None:
        role_display = f"{role_label} · Sucursal {auth_session.user.sucursal_id}"
    elif auth_session.user.cliente_id is not None:
        role_display = f"{role_label} · Cuenta #{auth_session.user.cliente_id}"
    else:
        role_display = role_label

    purpose_copy = ROLE_CONTEXT_COPY.get(role_key, settings.app_purpose)
    connected_count = sum(1 for c in card_states if c.connected)
    areas_badge = f"{connected_count}/{len(card_states)} áreas en línea"

    st.html(
        f"""
        <header class="disp-header-card">
            <div class="disp-header-left">
                <div>{PHARMACY_EMBLEM_SVG}</div>
                <div>
                    <h1 class="disp-header-title">{html.escape(settings.app_name)}</h1>
                    <p class="disp-header-purpose">{html.escape(purpose_copy)}</p>
                </div>
            </div>
            <div class="disp-header-badges">
                <span class="disp-pill-badge disp-pill-badge-accent">{html.escape(role_display)}</span>
                <span class="disp-pill-badge">{html.escape(areas_badge)}</span>
            </div>
        </header>
        """
    )


def render_chat_panel(
    graph: Any,
    graph_config: dict[str, Any],
    auth_session: AuthSession,
    settings: Settings,
    llm_label: str,
    llm_error: str | None = None,
) -> None:
    logger = get_logger()
    role = auth_session.user.rol

    snapshot = graph.get_state(graph_config) if graph is not None else None
    state_values: dict[str, Any] = snapshot.values if (snapshot and snapshot.values) else {}
    messages: list[BaseMessage] = list(state_values.get("messages", []))

    pending_interrupt: dict[str, Any] | None = None
    if snapshot and getattr(snapshot, "tasks", None):
        for task in snapshot.tasks:
            task_interrupts = getattr(task, "interrupts", None)
            if task_interrupts:
                raw_val = task_interrupts[0].value
                pending_interrupt = raw_val if isinstance(raw_val, dict) else {"question": str(raw_val), "actions": []}
                break

    if llm_error:
        st.error(
            "No fue posible conectar con el motor de respuesta configurado. "
            "Selecciona otro modelo en el selector debajo del campo de mensaje."
        )

    with st.container(key="chat_stage"):
        chat_stream = st.container(height=450, border=False)
        with chat_stream:
            visible_messages: list[tuple[str, str]] = []
            for msg in messages:
                if isinstance(msg, HumanMessage):
                    text = _extract_visible_text(msg.content)
                    if text:
                        visible_messages.append(("Usuario", text))
                elif isinstance(msg, AIMessage):
                    text = _extract_visible_text(msg.content)
                    if text:
                        visible_messages.append(("Robotín", text))

            if not visible_messages and pending_interrupt is None:
                display_name = (auth_session.user.nombre_mostrar or auth_session.user.usuario).strip()
                first_name = display_name.split()[0] if display_name else "Hola"
                st.html(
                    f"""
                    <div class="disp-welcome-box">
                        <h2 class="disp-welcome-title">Hola, {html.escape(first_name)}. ¿En qué puedo ayudarte hoy?</h2>
                        <p class="disp-welcome-sub">
                            Selecciona una consulta frecuente para comenzar de inmediato o escribe tu pregunta en el campo inferior.
                        </p>
                    </div>
                    """
                )
                starters = QUICK_STARTERS_BY_ROLE.get(role, QUICK_STARTERS_BY_ROLE["cliente"])
                with st.container(key="starter_grid"):
                    starter_cols = st.columns(len(starters), gap="medium")
                    for s_idx, (col, (btn_label, prompt_text)) in enumerate(zip(starter_cols, starters)):
                        with col:
                            if st.button(btn_label, key=f"quick_starter_{role}_{s_idx}", width="stretch"):
                                st.session_state["queued_prompt"] = prompt_text
                                st.rerun()
            else:
                total_msgs = len(visible_messages)
                for idx, (sender, text) in enumerate(visible_messages):
                    if sender == "Usuario":
                        att_titles, clean_question = _parse_user_message_for_display(text)
                        att_badge_html = ""
                        if att_titles:
                            joined = ", ".join(html.escape(t) for t in att_titles)
                            att_badge_html = (
                                f'<div style="font-size:0.78rem;font-weight:700;color:#08503E;margin-bottom:0.3rem;">'
                                f"Adjunto: {joined}</div>"
                            )
                        st.html(
                            f"""
                            <div class="disp-msg-user-row">
                                <div class="disp-msg-user-bubble">
                                    {att_badge_html}
                                    <div>{html.escape(clean_question)}</div>
                                </div>
                            </div>
                            """
                        )
                    else:
                        st.html(
                            f"""
                            <div class="disp-msg-bot-head">
                                {PHARMACY_EMBLEM_SM_SVG}
                                <span class="disp-msg-bot-name">Robotín</span>
                            </div>
                            """
                        )
                        st.markdown(text)
                        if idx < total_msgs - 1 or pending_interrupt is not None:
                            st.html('<div class="disp-turn-sep"></div>')

            if pending_interrupt is not None and graph is not None:
                question = str(pending_interrupt.get("question", "¿Confirmas realizar esta acción?"))
                actions = list(pending_interrupt.get("actions", []))
                detail_chips: list[str] = []
                for act in actions:
                    t_card = str(act.get("tarjeta", "")).strip()
                    t_label = humanize_tool_name(str(act.get("tool", "")))
                    if t_card:
                        detail_chips.append(
                            f'<span class="disp-confirm-chip"><strong>Área:</strong> {html.escape(t_card)}</span>'
                        )
                    detail_chips.append(
                        f'<span class="disp-confirm-chip"><strong>Acción:</strong> {html.escape(t_label)}</span>'
                    )
                    for p_label, p_val in format_human_args(act.get("args", {})):
                        detail_chips.append(
                            f'<span class="disp-confirm-chip"><strong>{html.escape(p_label)}:</strong> {html.escape(p_val)}</span>'
                        )

                st.html(
                    f"""
                    <div class="disp-confirm-card">
                        <div class="disp-confirm-head">
                            {ICON_CONFIRM_SVG}
                            <span>Confirmación requerida antes de guardar cambios</span>
                        </div>
                        <div class="disp-confirm-question">{html.escape(question)}</div>
                        <div class="disp-confirm-details">{"".join(detail_chips)}</div>
                    </div>
                    """
                )
                btn_confirm_col, btn_cancel_col = st.columns(2)
                with btn_confirm_col:
                    if st.button("Confirmar y guardar", key="btn_hitl_confirm", type="primary", width="stretch"):
                        with st.spinner("Guardando cambios..."):
                            graph.invoke(Command(resume={"approved": True}), config=graph_config)
                        st.rerun()
                with btn_cancel_col:
                    if st.button("Cancelar solicitud", key="btn_hitl_cancel", width="stretch"):
                        with st.spinner("Cancelando solicitud..."):
                            graph.invoke(Command(resume={"approved": False}), config=graph_config)
                        st.rerun()

        st.html('<div class="disp-composer-divider"></div>')

        attached_list: list[dict[str, str]] = list(st.session_state.get("attached_resources", []))
        if attached_list:
            doc_names = ", ".join(
                item.get("title") or humanize_resource(item["uri"])[0]
                for item in attached_list
            )
            att_col1, att_col2 = st.columns([5.2, 1.0], vertical_alignment="center")
            with att_col1:
                st.html(
                    f"""
                    <div class="disp-attach-bar">
                        {ICON_DOCUMENT_SVG}
                        <span><strong>Documento adjunto:</strong> {html.escape(doc_names)}</span>
                    </div>
                    """
                )
            with att_col2:
                if st.button("Quitar", key="btn_clear_attachments", width="stretch"):
                    st.session_state["attached_resources"] = []
                    st.rerun()

        input_disabled = pending_interrupt is not None or graph is None
        with st.form("robotin_chat_form", clear_on_submit=True, border=False):
            in_col, send_col = st.columns([5.0, 1.0])
            with in_col:
                typed_message = st.text_input(
                    "Consulta",
                    placeholder=(
                        "Confirma o cancela la solicitud pendiente arriba para continuar..."
                        if pending_interrupt is not None
                        else "Escribe tu consulta aquí..."
                    ),
                    label_visibility="collapsed",
                    disabled=input_disabled,
                )
            with send_col:
                send_clicked = st.form_submit_button(
                    "Enviar",
                    type="primary",
                    width="stretch",
                    disabled=input_disabled,
                )

        _render_model_selector(
            settings=settings,
            llm_label=llm_label,
            has_error=llm_error is not None,
        )

    queued_prompt = st.session_state.pop("queued_prompt", None)
    outgoing_raw = ""
    if send_clicked and typed_message.strip():
        outgoing_raw = typed_message.strip()
    elif queued_prompt and not input_disabled:
        outgoing_raw = str(queued_prompt).strip()

    if outgoing_raw and graph is not None:
        next_turn = int(st.session_state.get("turn_counter", 0)) + 1
        st.session_state["turn_counter"] = next_turn
        final_user_content = _compose_message_with_attachments(outgoing_raw)
        logger.log(role=role, message=f"Consulta #{next_turn} enviada: {outgoing_raw[:140]}")
        with st.spinner("Preparando respuesta..."):
            graph.invoke(
                {
                    "messages": [HumanMessage(content=final_user_content)],
                    "turn_id": next_turn,
                    "role": role,
                },
                config=graph_config,
            )
        st.rerun()
