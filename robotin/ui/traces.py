from __future__ import annotations

import html
import json
from collections import defaultdict
from typing import Any

import jwt
import streamlit as st

from robotin.auth.service import AuthSession
from robotin.config.settings import ROLE_LABELS
from robotin.mcp.client import CardState
from robotin.ui.catalog import (
    format_human_args,
    humanize_tool_name,
    summarize_output_text,
)
from robotin.utils.logger import get_logger


def render_traces_panel(
    graph: Any,
    graph_config: dict[str, Any],
    card_states: list[CardState] | None = None,
) -> None:
    snapshot = graph.get_state(graph_config) if graph is not None else None
    values: dict[str, Any] = snapshot.values if (snapshot and snapshot.values) else {}
    traces: list[dict[str, Any]] = list(values.get("traces", []))

    total = len(traces)
    count_label = "1 operación registrada" if total == 1 else f"{total} operaciones registradas"

    st.html(
        f"""
        <div class="disp-inspector-intro">
            <div>
                <h2 class="disp-inspector-title">Actividad de la conversación</h2>
                <p class="disp-inspector-sub">
                    Resumen paso a paso de las consultas realizadas por el asistente durante la sesión.
                </p>
            </div>
            <span class="disp-pill-badge disp-pill-badge-accent">{html.escape(count_label)}</span>
        </div>
        """
    )

    if not traces:
        areas_note = ""
        if card_states:
            joined = ", ".join(c.label for c in card_states)
            areas_note = f" Áreas disponibles para tu perfil: {joined}."
        st.html(
            f"""
            <div class="disp-empty-card">
                Todavía no se han ejecutado operaciones en esta conversación. Cuando el asistente consulte
                el catálogo, el inventario, la agenda o los reportes para responderte, verás aquí el resumen de cada paso.{html.escape(areas_note)}
            </div>
            """
        )
        return

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in traces:
        turn_num = int(item.get("turn_id", 1))
        grouped[turn_num].append(item)

    for turn_id in sorted(grouped.keys()):
        st.html(f'<div class="disp-turn-group-heading">Consulta #{turn_id}</div>')
        for idx, entry in enumerate(grouped[turn_id]):
            area_label = str(entry.get("tarjeta", "General"))
            raw_tool = str(entry.get("tool", "operacion"))
            human_action = humanize_tool_name(raw_tool)
            raw_args = entry.get("args", {})
            raw_out = entry.get("output", "")
            elapsed = float(entry.get("elapsed_seconds", 0.0))
            status = str(entry.get("status", "ok")).lower()

            status_cls = "disp-status-ok"
            status_text = f"Completado · {elapsed:.2f} s"
            if status == "cancelado":
                status_cls = "disp-status-warn"
                status_text = "Cancelado por el usuario"
            elif status == "error":
                status_cls = "disp-status-err"
                status_text = f"No completado · {elapsed:.2f} s"

            arg_pairs = format_human_args(raw_args)
            args_summary = (
                " · ".join(f"{k}: {v}" for k, v in arg_pairs)
                if arg_pairs
                else "Sin parámetros adicionales"
            )
            output_summary = summarize_output_text(raw_out, max_chars=180)

            st.html(
                f"""
                <div class="disp-activity-card">
                    <div class="disp-activity-top">
                        <div>
                            <span class="disp-activity-title">{html.escape(human_action)}</span>
                            <span class="disp-activity-area">{html.escape(area_label)}</span>
                        </div>
                        <span class="disp-status-pill {status_cls}">{html.escape(status_text)}</span>
                    </div>
                    <div class="disp-activity-row"><strong>Datos enviados:</strong> {html.escape(args_summary)}</div>
                    <div class="disp-activity-row"><strong>Resultado:</strong> {html.escape(output_summary)}</div>
                </div>
                """
            )

            with st.expander(f"Ver detalle técnico — {human_action} ({raw_tool})", expanded=False):
                col_a, col_b = st.columns([1, 1.5])
                with col_a:
                    st.caption("Parámetros de entrada")
                    st.json(raw_args if isinstance(raw_args, dict) else {"valor": raw_args})
                with col_b:
                    st.caption("Respuesta completa")
                    raw_str = raw_out if isinstance(raw_out, str) else json.dumps(raw_out, ensure_ascii=False, indent=2)
                    st.code(raw_str, language="json")


def render_session_audit_panel(
    auth_session: AuthSession,
    card_states: list[CardState],
    llm_label: str,
) -> None:
    user = auth_session.user
    role_label = ROLE_LABELS.get(user.rol, user.rol.capitalize())
    if user.sucursal_id is not None:
        scope_value = f"{role_label} (Sucursal {user.sucursal_id})"
    elif user.cliente_id is not None:
        scope_value = f"{role_label} (Cuenta #{user.cliente_id})"
    else:
        scope_value = role_label

    areas_joined = ", ".join(c.label for c in card_states) if card_states else "Ninguna"
    operator_display = f"{user.nombre_mostrar or user.usuario} ({user.usuario})"

    st.html(
        f"""
        <div class="disp-inspector-intro">
            <div>
                <h2 class="disp-inspector-title">Información de sesión y registro</h2>
                <p class="disp-inspector-sub">
                    Detalles de la cuenta activa, áreas habilitadas e historial de eventos de la sesión.
                </p>
            </div>
        </div>
        <div class="disp-session-grid">
            <div class="disp-session-tile">
                <div class="disp-session-tile-label">Titular de la cuenta</div>
                <div class="disp-session-tile-value">{html.escape(operator_display)}</div>
            </div>
            <div class="disp-session-tile">
                <div class="disp-session-tile-label">Perfil asignado</div>
                <div class="disp-session-tile-value">{html.escape(scope_value)}</div>
            </div>
            <div class="disp-session-tile">
                <div class="disp-session-tile-label">Motor activo</div>
                <div class="disp-session-tile-value">{html.escape(llm_label)}</div>
            </div>
            <div class="disp-session-tile">
                <div class="disp-session-tile-label">Áreas habilitadas</div>
                <div class="disp-session-tile-value">{html.escape(areas_joined)}</div>
            </div>
        </div>
        """
    )

    st.markdown("#### Historial de eventos")
    entries = get_logger().recent(limit=30)
    if not entries:
        st.caption("Aún no se registran eventos en la sesión actual.")
    else:
        rows = [
            {
                "Fecha y hora": e.timestamp,
                "Perfil": ROLE_LABELS.get(e.role, e.role.capitalize()),
                "Operación": humanize_tool_name(e.tool) if e.tool and e.tool != "-" else "Sesión",
                "Detalle": e.message,
                "Estado": e.error if e.error else "Correcto",
            }
            for e in reversed(entries)
        ]
        st.dataframe(rows, width="stretch", hide_index=True)

    with st.expander("Credencial técnica de seguridad de la sesión (JWT)", expanded=False):
        header_data = jwt.get_unverified_header(auth_session.access_token)
        col_h, col_p = st.columns([1, 2])
        with col_h:
            st.caption("Encabezado")
            st.json(header_data)
        with col_p:
            st.caption("Datos verificados de la sesión")
            st.json(auth_session.claims)
