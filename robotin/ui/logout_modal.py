from __future__ import annotations

import html
from collections.abc import Callable

import streamlit as st

from robotin.auth.service import AuthSession


@st.dialog("Cerrar sesión", width="small")
def render_logout_modal(
    auth_session: AuthSession,
    on_confirm: Callable[[], None],
) -> None:
    user_label = html.escape(auth_session.user.nombre_mostrar or auth_session.user.usuario)

    st.html(
        f"""
        <div style="
            font-family: var(--disp-sans);
            color: var(--disp-ink);
            margin-bottom: 1rem;
        ">
            <p style="margin: 0 0 0.5rem 0; font-size: 0.98rem; line-height: 1.5;">
                ¿Estás seguro de que deseas cerrar la sesión?
            </p>
            <p style="margin: 0; font-size: 0.88rem; line-height: 1.5; color: var(--disp-slate);">
                Se limpiará la conversación actual y tendrás que volver a iniciar sesión para continuar.
            </p>
        </div>
        """
    )

    col_cancel, col_confirm = st.columns(2, gap="small")
    with col_cancel:
        if st.button("Cancelar", key="btn_logout_cancel", width="stretch"):
            st.rerun()
    with col_confirm:
        if st.button(
            "Cerrar sesión",
            key="btn_logout_confirm",
            type="primary",
            width="stretch",
        ):
            on_confirm()
            st.rerun()
