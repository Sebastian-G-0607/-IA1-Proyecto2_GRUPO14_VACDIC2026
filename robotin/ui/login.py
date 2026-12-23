from __future__ import annotations

import html

import streamlit as st

from robotin.auth.service import AuthBackendError, AuthService
from robotin.config.settings import Settings
from robotin.ui.catalog import (
    ICON_ANALYTICS_SVG,
    ICON_CALENDAR_SVG,
    ICON_CLINICAL_SVG,
    PHARMACY_EMBLEM_SM_SVG,
    PHARMACY_EMBLEM_SVG,
)
from robotin.utils.logger import get_logger

PHARMACY_CROSS_SVG = PHARMACY_EMBLEM_SM_SVG


def render_login_screen(auth_service: AuthService, settings: Settings) -> bool:
    logger = get_logger()
    title_safe = html.escape(settings.app_name)

    st.html(
        """
        <style>
        section[data-testid="stSidebar"],
        [data-testid="stSidebarCollapsedControl"],
        [data-testid="collapsedControl"],
        header[data-testid="stHeader"] {
            display: none !important;
        }
        [data-testid="stMainBlockContainer"],
        .block-container {
            max-width: 1260px !important;
            min-height: 88dvh !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: center !important;
            padding: clamp(2rem, 5vh, 4rem) clamp(1.5rem, 4vw, 3.5rem) !important;
        }
        [data-testid="stMainBlockContainer"] > div {
            width: 100% !important;
            flex: 1 1 auto !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: center !important;
        }
        [data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > style) {
            display: none !important;
        }
        @media (max-width: 860px) {
            [data-testid="stMainBlockContainer"],
            .block-container {
                min-height: auto !important;
                justify-content: flex-start !important;
                padding: 1.5rem 1.25rem 2.5rem !important;
            }
            [data-testid="stMainBlockContainer"] > div {
                flex: 0 0 auto !important;
                justify-content: flex-start !important;
            }
        }
        </style>
        """
    )

    brief_col, form_col = st.columns([1.18, 0.88], gap="large", vertical_alignment="center")

    with brief_col:
        st.html(
            f"""
            <div class="disp-login-shell">
                <div class="disp-login-editorial">
                    <div class="disp-brand-row">
                        {PHARMACY_EMBLEM_SVG}
                        <h1 class="disp-hero-title" style="margin: 0;">{title_safe}</h1>
                    </div>
                    <p class="disp-hero-lead">
                        Tu asistente de atención farmacéutica para consultar medicamentos,
                        orientar el cuidado en mostrador, organizar citas de consultorio
                        y dar seguimiento diario a la operación de la farmacia.
                    </p>
                    <div class="disp-pillar-list">
                        <div class="disp-pillar-item">
                            <span class="disp-pillar-icon">{ICON_CLINICAL_SVG}</span>
                            <div>
                                <p class="disp-pillar-title">Medicamentos y orientación</p>
                                <p class="disp-pillar-copy">
                                    Consulta presentaciones, precios vigentes, existencias por sucursal y recomendaciones de cuidado.
                                </p>
                            </div>
                        </div>
                        <div class="disp-pillar-item">
                            <span class="disp-pillar-icon">{ICON_CALENDAR_SVG}</span>
                            <div>
                                <p class="disp-pillar-title">Servicios de consultorio</p>
                                <p class="disp-pillar-copy">
                                    Revisa disponibilidad de horarios, programa atenciones clínicas y lleva el control de citas.
                                </p>
                            </div>
                        </div>
                        <div class="disp-pillar-item">
                            <span class="disp-pillar-icon">{ICON_ANALYTICS_SVG}</span>
                            <div>
                                <p class="disp-pillar-title">Seguimiento comercial</p>
                                <p class="disp-pillar-copy">
                                    Accede a reportes operativos, hábitos de compra y políticas de atención en un solo lugar.
                                </p>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
            """
        )

    with form_col:
        with st.container(key="login_card"):
            st.html(
                """
                <h2 class="disp-credential-title">Iniciar sesión</h2>
                <p class="disp-credential-sub">
                    Ingresa tus datos de cuenta para acceder al asistente.
                </p>
                """
            )

            with st.form("robotin_login_form", clear_on_submit=False, border=False):
                username = st.text_input(
                    "Usuario",
                    placeholder="Nombre de usuario",
                )
                password = st.text_input(
                    "Contraseña",
                    type="password",
                    placeholder="Ingresa tu contraseña",
                )
                submitted = st.form_submit_button(
                    "Ingresar",
                    type="primary",
                    width="stretch",
                )

            if submitted:
                if not username.strip() or not password:
                    st.error("Ingresa tu usuario y tu contraseña para continuar.")
                else:
                    try:
                        session = auth_service.authenticate(username=username, password=password)
                    except AuthBackendError as exc:
                        st.error(f"No fue posible conectar con la base de datos de autenticación: {exc}")
                        return False
                    if session is None:
                        logger.log(
                            role="anonimo",
                            message=f"Intento fallido de inicio de sesión para '{username.strip()}'",
                            error="Credenciales inválidas",
                        )
                        st.error("No pudimos validar tus datos. Verifica tu usuario y contraseña e inténtalo de nuevo.")
                    else:
                        logger.log(
                            role=session.user.rol,
                            message=f"Sesión iniciada por '{session.user.usuario}'",
                        )
                        st.session_state["auth_session"] = session
                        return True

    return False
