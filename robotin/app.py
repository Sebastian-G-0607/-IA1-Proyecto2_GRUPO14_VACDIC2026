from __future__ import annotations

import json
import sys
import time
import urllib.parse
import uuid
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent
_REPO_DIR = _APP_DIR.parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _APP_DIR]
if str(_REPO_DIR) not in sys.path:
    sys.path.insert(0, str(_REPO_DIR))

import streamlit as st
import streamlit.components.v1 as components
from langgraph.checkpoint.memory import MemorySaver

from robotin.agent.graph import build_robotin_graph
from robotin.auth.service import AuthService, AuthSession, get_auth_service
from robotin.config.llm_factory import LLMFactory
from robotin.config.settings import get_settings
from robotin.mcp.client import RobotinMCPClient
from robotin.ui.catalog import SVG_ICON_STYLES, humanize_model_name
from robotin.ui.chat import render_chat_panel, render_workspace_header
from robotin.ui.login import render_login_screen
from robotin.ui.logout_modal import render_logout_modal
from robotin.ui.sidebar import render_sidebar
from robotin.ui.traces import render_session_audit_panel, render_traces_panel
from robotin.utils.logger import get_logger

DISPENSARY_STYLES = """
<style>
:root {
    --disp-canvas: #F4F7F5;
    --disp-rail: #EAF0ED;
    --disp-surface: #FFFFFF;
    --disp-tint: #EDF3F0;
    --disp-tint-strong: #DFECE6;
    --disp-ink: #122620;
    --disp-slate: #435A52;
    --disp-border: #D5E1DC;
    --disp-viridian: #0B6B53;
    --disp-viridian-deep: #08503E;
    --disp-viridian-soft: #E3F0EB;
    --disp-amber-bg: #FEF7EE;
    --disp-amber-border: #E5C194;
    --disp-amber-ink: #7A3B06;
    --disp-crimson-bg: #FDF3F3;
    --disp-crimson-border: #E5B7B8;
    --disp-crimson-ink: #8E2122;
    --disp-shadow-card: 0 12px 30px -10px rgba(14, 42, 33, 0.09), 0 4px 10px -4px rgba(14, 42, 33, 0.05);
    --disp-shadow-lift: 0 16px 34px -10px rgba(11, 107, 83, 0.14), 0 6px 14px -4px rgba(14, 42, 33, 0.06);
    --disp-ease: cubic-bezier(0.22, 1, 0.36, 1);
    --disp-serif: 'Newsreader', Georgia, serif;
    --disp-sans: 'Atkinson Hyperlegible', -apple-system, BlinkMacSystemFont, sans-serif;
    --disp-mono: 'IBM Plex Mono', monospace;
}

::selection {
    background-color: rgba(11, 107, 83, 0.16);
    color: var(--disp-ink);
}

html, body {
    scrollbar-width: thin;
    scrollbar-color: #B8CBC3 transparent;
}

input, textarea {
    caret-color: var(--disp-viridian);
}

[data-testid="InputInstructions"] {
    display: none !important;
}

[data-testid="stElementContainer"]:has(> iframe[height="0"]) {
    display: none !important;
}

header[data-testid="stHeader"] {
    background: transparent;
}

.block-container {
    max-width: 1180px;
    padding-top: 1.5rem;
    padding-bottom: 2.25rem;
}

button:focus-visible,
input:focus-visible,
textarea:focus-visible,
summary:focus-visible,
[role="tab"]:focus-visible {
    outline: 2px solid var(--disp-viridian) !important;
    outline-offset: 2px !important;
}

h1, h2, h3 {
    text-wrap: balance;
}

p, li {
    text-wrap: pretty;
}

.disp-login-shell {
    padding-top: 0;
}

.disp-brand-row {
    display: inline-flex;
    align-items: center;
    gap: 0.85rem;
    margin-bottom: 1.5rem;
}

.disp-brand-name {
    font-family: var(--disp-sans);
    font-size: 0.95rem;
    font-weight: 700;
    color: var(--disp-viridian);
    letter-spacing: -0.01em;
}

.disp-login-editorial {
    padding: 0 1.75rem 0 0;
}

.disp-hero-title {
    font-family: var(--disp-serif);
    font-size: 3.15rem;
    font-weight: 600;
    line-height: 1.08;
    letter-spacing: -0.025em;
    color: var(--disp-ink);
    margin: 0 0 1rem 0;
}

.disp-hero-lead {
    font-family: var(--disp-sans);
    font-size: 1.12rem;
    line-height: 1.62;
    color: var(--disp-slate);
    max-width: 54ch;
    margin: 0 0 2.25rem 0;
}

.disp-pillar-list {
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    max-width: 54ch;
    border-top: 1px solid var(--disp-border);
    padding-top: 1.65rem;
}

.disp-pillar-item {
    display: flex;
    align-items: flex-start;
    gap: 1rem;
}

.disp-pillar-icon {
    width: 42px;
    height: 42px;
    border-radius: 11px;
    background-color: var(--disp-viridian-soft);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}

.disp-pillar-title {
    font-family: var(--disp-sans);
    font-size: 1rem;
    font-weight: 700;
    color: var(--disp-ink);
    margin: 0 0 0.2rem 0;
}

.disp-pillar-copy {
    font-family: var(--disp-sans);
    font-size: 0.92rem;
    line-height: 1.52;
    color: var(--disp-slate);
    margin: 0;
}

.st-key-login_card {
    background-color: var(--disp-surface);
    border-radius: 16px;
    padding: 2.5rem 2.4rem 2.35rem 2.4rem;
    box-shadow: var(--disp-shadow-card);
    margin-top: 0;
}

.disp-credential-title {
    font-family: var(--disp-serif);
    font-size: 1.85rem;
    font-weight: 600;
    color: var(--disp-ink);
    margin: 0 0 0.35rem 0;
}

.disp-credential-sub {
    font-family: var(--disp-sans);
    font-size: 0.96rem;
    line-height: 1.5;
    color: var(--disp-slate);
    margin: 0 0 1.45rem 0;
}

.disp-rail-profile {
    background-color: var(--disp-surface);
    border-radius: 14px;
    padding: 0.95rem 1rem;
    box-shadow: 0 6px 18px -8px rgba(14, 42, 33, 0.08);
    display: flex;
    align-items: center;
    gap: 0.75rem;
    margin-bottom: 0.75rem;
}

.disp-rail-operator {
    font-family: var(--disp-sans);
    font-size: 0.98rem;
    font-weight: 700;
    color: var(--disp-ink);
    line-height: 1.25;
}

.disp-rail-role {
    font-family: var(--disp-sans);
    font-size: 0.82rem;
    color: var(--disp-slate);
    margin-top: 0.15rem;
}

.disp-rail-section-label {
    font-family: var(--disp-sans);
    font-size: 0.84rem;
    font-weight: 700;
    color: var(--disp-ink);
    margin: 1.15rem 0 0.5rem 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
}

.disp-rail-count {
    font-size: 0.76rem;
    font-weight: 700;
    color: var(--disp-viridian);
    background-color: var(--disp-viridian-soft);
    padding: 0.12rem 0.5rem;
    border-radius: 999px;
    font-variant-numeric: tabular-nums;
}

.disp-area-list {
    display: flex;
    flex-direction: column;
    gap: 0.38rem;
    margin-bottom: 0.85rem;
}

.disp-area-pill {
    background-color: rgba(255, 255, 255, 0.72);
    border: 1px solid var(--disp-border);
    border-radius: 10px;
    padding: 0.48rem 0.7rem;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 0.86rem;
}

.disp-area-left {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    font-weight: 700;
    color: var(--disp-ink);
}

.disp-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
    flex-shrink: 0;
}

.disp-dot-live {
    background-color: var(--disp-viridian);
}

.disp-dot-warn {
    background-color: #D97706;
}

.disp-dot-error {
    background-color: #C62828;
}

.disp-area-state {
    font-size: 0.76rem;
    color: var(--disp-slate);
}

.disp-doc-preview {
    background-color: var(--disp-surface);
    border: 1px solid var(--disp-border);
    border-radius: 12px;
    padding: 0.75rem 0.85rem;
    margin: 0.5rem 0 0.75rem 0;
}

.disp-doc-preview-title {
    font-size: 0.84rem;
    font-weight: 700;
    color: var(--disp-ink);
    margin-bottom: 0.35rem;
}

.disp-doc-preview-body {
    font-size: 0.83rem;
    line-height: 1.5;
    color: var(--disp-slate);
    white-space: pre-wrap;
    max-height: 200px;
    overflow-y: auto;
}

.disp-rail-footer {
    margin-top: 1.1rem;
    padding-top: 0.85rem;
    border-top: 1px solid #CDDCD5;
}

.disp-header-card {
    background-color: var(--disp-surface);
    border-radius: 16px;
    padding: 1.15rem 1.45rem;
    box-shadow: var(--disp-shadow-card);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1.25rem;
    flex-wrap: wrap;
    margin-bottom: 1rem;
}

.disp-header-left {
    display: flex;
    align-items: center;
    gap: 0.95rem;
    max-width: 64ch;
}

.disp-header-title {
    font-family: var(--disp-serif);
    font-size: 1.55rem;
    font-weight: 600;
    line-height: 1.15;
    letter-spacing: -0.015em;
    color: var(--disp-ink);
    margin: 0 0 0.18rem 0;
}

.disp-header-purpose {
    font-family: var(--disp-sans);
    font-size: 0.9rem;
    line-height: 1.45;
    color: var(--disp-slate);
    margin: 0;
}

.disp-header-badges {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    flex-wrap: wrap;
}

.disp-pill-badge {
    display: inline-flex;
    align-items: center;
    gap: 0.42rem;
    padding: 0.36rem 0.78rem;
    border-radius: 999px;
    font-family: var(--disp-sans);
    font-size: 0.82rem;
    font-weight: 700;
    background-color: var(--disp-tint);
    color: var(--disp-ink);
}

.disp-pill-badge-accent {
    background-color: var(--disp-viridian-soft);
    color: var(--disp-viridian-deep);
}

div[data-testid="stTabs"] button[role="tab"] {
    font-family: var(--disp-sans);
    font-weight: 700;
    font-size: 0.92rem;
    padding: 0.55rem 0.95rem;
    transition: color 180ms var(--disp-ease);
}

.st-key-chat_stage {
    background-color: var(--disp-surface);
    border-radius: 16px;
    padding: 1.35rem 1.5rem 1.25rem 1.5rem;
    box-shadow: var(--disp-shadow-card);
    margin-top: 0.35rem;
}

.disp-welcome-box {
    padding: 1.35rem 0.5rem 1rem 0.5rem;
    max-width: 60ch;
}

.disp-welcome-title {
    font-family: var(--disp-serif);
    font-size: 1.55rem;
    font-weight: 600;
    color: var(--disp-ink);
    margin: 0 0 0.35rem 0;
}

.disp-welcome-sub {
    font-family: var(--disp-sans);
    font-size: 0.94rem;
    line-height: 1.55;
    color: var(--disp-slate);
    margin: 0 0 0.85rem 0;
}

.st-key-starter_grid button {
    text-align: left !important;
    justify-content: flex-start !important;
    min-height: 3.35rem;
    border-radius: 12px !important;
    background-color: var(--disp-canvas) !important;
    border: 1px solid var(--disp-border) !important;
    transition: transform 180ms var(--disp-ease), box-shadow 180ms var(--disp-ease), border-color 180ms var(--disp-ease) !important;
}

.st-key-starter_grid button:hover {
    transform: translateY(-2px);
    border-color: var(--disp-viridian) !important;
    box-shadow: var(--disp-shadow-lift) !important;
}

.disp-msg-user-row {
    display: flex;
    justify-content: flex-end;
    margin: 0.75rem 0 1rem 0;
}

.disp-msg-user-bubble {
    background-color: var(--disp-viridian-soft);
    color: var(--disp-ink);
    border-radius: 16px 16px 4px 16px;
    padding: 0.75rem 1.05rem;
    max-width: 64ch;
    font-family: var(--disp-sans);
    font-size: 0.95rem;
    line-height: 1.54;
}

.disp-msg-bot-head {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0.55rem 0 0.3rem 0;
}

.disp-msg-bot-name {
    font-family: var(--disp-sans);
    font-size: 0.88rem;
    font-weight: 700;
    color: var(--disp-viridian-deep);
}

.disp-turn-sep {
    border-bottom: 1px solid var(--disp-tint-strong);
    margin: 0.9rem 0;
}

.disp-confirm-card {
    background-color: var(--disp-amber-bg);
    border: 1px solid var(--disp-amber-border);
    border-radius: 14px;
    padding: 1rem 1.15rem;
    margin: 0.85rem 0 0.75rem 0;
}

.disp-confirm-head {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    font-family: var(--disp-sans);
    font-size: 0.84rem;
    font-weight: 700;
    color: var(--disp-amber-ink);
    margin-bottom: 0.35rem;
}

.disp-confirm-question {
    font-family: var(--disp-serif);
    font-size: 1.18rem;
    font-weight: 600;
    color: var(--disp-ink);
    line-height: 1.35;
    margin-bottom: 0.6rem;
}

.disp-confirm-details {
    display: flex;
    flex-wrap: wrap;
    gap: 0.45rem;
}

.disp-confirm-chip {
    background-color: rgba(255, 255, 255, 0.82);
    border: 1px solid var(--disp-amber-border);
    border-radius: 8px;
    padding: 0.25rem 0.6rem;
    font-family: var(--disp-sans);
    font-size: 0.82rem;
    color: var(--disp-ink);
}

.disp-attach-bar {
    background-color: var(--disp-tint);
    border-radius: 10px;
    padding: 0.45rem 0.75rem;
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.84rem;
    color: var(--disp-ink);
    margin-bottom: 0.4rem;
}

.disp-composer-divider {
    border-top: 1px solid var(--disp-border);
    margin: 0.65rem 0 0.85rem 0;
}

.st-key-chat_composer_bar,
.st-key-chat_composer_bar_error {
    margin-top: -0.25rem;
}

.st-key-chat_model_popover button[data-testid="stPopoverButton"] {
    border-radius: 999px !important;
    min-height: 2rem !important;
    padding: 0.2rem 0.85rem !important;
    background-color: var(--disp-tint) !important;
    border: 1px solid var(--disp-border) !important;
    color: var(--disp-ink) !important;
    font-family: var(--disp-sans) !important;
    font-size: 0.82rem !important;
    font-weight: 700 !important;
    transition: background-color 160ms var(--disp-ease), border-color 160ms var(--disp-ease), color 160ms var(--disp-ease) !important;
}

.st-key-chat_model_popover button[data-testid="stPopoverButton"]:hover {
    background-color: var(--disp-viridian-soft) !important;
    border-color: var(--disp-viridian) !important;
    color: var(--disp-viridian-deep) !important;
}

.st-key-chat_composer_bar_error .st-key-chat_model_popover button[data-testid="stPopoverButton"] {
    background-color: var(--disp-crimson-bg) !important;
    border-color: var(--disp-crimson-border) !important;
    color: var(--disp-crimson-ink) !important;
}

.disp-model-pop-title {
    font-family: var(--disp-sans);
    font-size: 0.92rem;
    font-weight: 700;
    color: var(--disp-ink);
    margin: 0 0 0.15rem 0;
}

.disp-model-pop-sub {
    font-family: var(--disp-sans);
    font-size: 0.8rem;
    line-height: 1.45;
    color: var(--disp-slate);
    margin: 0 0 0.65rem 0;
}

.disp-inspector-intro {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.75rem;
    margin: 0.45rem 0 1rem 0;
}

.disp-inspector-title {
    font-family: var(--disp-serif);
    font-size: 1.25rem;
    font-weight: 600;
    color: var(--disp-ink);
    margin: 0;
}

.disp-inspector-sub {
    font-family: var(--disp-sans);
    font-size: 0.88rem;
    color: var(--disp-slate);
    margin: 0.15rem 0 0 0;
}

.disp-empty-card {
    background-color: var(--disp-surface);
    border-radius: 14px;
    padding: 1.75rem 1.5rem;
    box-shadow: var(--disp-shadow-card);
    color: var(--disp-slate);
    font-size: 0.92rem;
    line-height: 1.55;
}

.disp-turn-group-heading {
    font-family: var(--disp-sans);
    font-size: 0.88rem;
    font-weight: 700;
    color: var(--disp-slate);
    margin: 1.1rem 0 0.55rem 0;
    font-variant-numeric: tabular-nums;
}

.disp-activity-card {
    background-color: var(--disp-surface);
    border-radius: 14px;
    padding: 1rem 1.2rem;
    box-shadow: var(--disp-shadow-card);
    margin-bottom: 0.75rem;
}

.disp-activity-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    flex-wrap: wrap;
    margin-bottom: 0.45rem;
}

.disp-activity-title {
    font-family: var(--disp-sans);
    font-size: 0.98rem;
    font-weight: 700;
    color: var(--disp-ink);
}

.disp-activity-area {
    font-size: 0.8rem;
    font-weight: 700;
    color: var(--disp-viridian-deep);
    background-color: var(--disp-viridian-soft);
    padding: 0.16rem 0.58rem;
    border-radius: 999px;
    margin-left: 0.45rem;
}

.disp-status-pill {
    font-family: var(--disp-sans);
    font-size: 0.78rem;
    font-weight: 700;
    padding: 0.2rem 0.65rem;
    border-radius: 999px;
    font-variant-numeric: tabular-nums;
}

.disp-status-ok {
    background-color: var(--disp-viridian-soft);
    color: var(--disp-viridian-deep);
}

.disp-status-warn {
    background-color: var(--disp-amber-bg);
    border: 1px solid var(--disp-amber-border);
    color: var(--disp-amber-ink);
}

.disp-status-err {
    background-color: var(--disp-crimson-bg);
    border: 1px solid var(--disp-crimson-border);
    color: var(--disp-crimson-ink);
}

.disp-activity-row {
    font-family: var(--disp-sans);
    font-size: 0.88rem;
    line-height: 1.5;
    color: var(--disp-slate);
    margin-top: 0.25rem;
}

.disp-activity-row strong {
    color: var(--disp-ink);
}

.disp-session-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 0.85rem;
    margin: 0.5rem 0 1.25rem 0;
}

.disp-session-tile {
    background-color: var(--disp-surface);
    border-radius: 14px;
    padding: 0.95rem 1.1rem;
    box-shadow: var(--disp-shadow-card);
}

.disp-session-tile-label {
    font-size: 0.78rem;
    font-weight: 700;
    color: var(--disp-slate);
    margin-bottom: 0.22rem;
}

.disp-session-tile-value {
    font-size: 0.96rem;
    font-weight: 700;
    color: var(--disp-ink);
    line-height: 1.35;
}

[data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] li {
    max-width: 70ch;
    line-height: 1.58;
}

@media (max-width: 860px) {
    .disp-hero-title {
        font-size: 2.15rem;
    }
    .st-key-login_card {
        padding: 1.4rem 1.25rem;
    }
    .disp-header-card {
        padding: 1rem 1.1rem;
    }
    .st-key-chat_stage {
        padding: 1rem 1rem;
    }
}

@media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
        animation-duration: 0.01ms !important;
        transition-duration: 0.01ms !important;
        scroll-behavior: auto !important;
    }
}
</style>
"""


def _ensure_session_defaults() -> None:
    settings = get_settings()
    if "checkpointer" not in st.session_state:
        st.session_state["checkpointer"] = MemorySaver()
    if "thread_id" not in st.session_state:
        st.session_state["thread_id"] = str(uuid.uuid4())
    if "turn_counter" not in st.session_state:
        st.session_state["turn_counter"] = 0
    if "llm_provider" not in st.session_state:
        st.session_state["llm_provider"] = settings.llm_provider
    if "llm_model" not in st.session_state:
        default_model = {
            "openrouter": settings.openrouter_model,
            "bedrock": settings.bedrock_model,
        }.get(settings.llm_provider, settings.ollama_model)
        st.session_state["llm_model"] = default_model
    if "attached_resources" not in st.session_state:
        st.session_state["attached_resources"] = []


def _reset_conversation_thread() -> None:
    st.session_state["checkpointer"] = MemorySaver()
    st.session_state["thread_id"] = str(uuid.uuid4())
    st.session_state["turn_counter"] = 0
    st.session_state["attached_resources"] = []
    st.session_state.pop("opened_resource", None)
    st.session_state.pop("queued_prompt", None)


SESSION_COOKIE_NAME = "robotin_access_token"

# programa el guardado del token JWT en una cookie del navegador tras el siguiente render
def _schedule_session_cookie_set(auth_session: AuthSession) -> None:
    exp_ts = int(auth_session.claims.get("exp", 0))
    max_age = max(0, exp_ts - int(time.time()))
    st.session_state["pending_cookie_action"] = ("set", auth_session.access_token, max_age)
    st.session_state["skip_cookie_restore"] = False


# programa la eliminación de la cookie de sesión y evita restaurarla en el rerun inmediato
def _schedule_session_cookie_clear() -> None:
    st.session_state["pending_cookie_action"] = ("clear", "", 0)
    st.session_state["skip_cookie_restore"] = True


# ejecuta en el navegador la acción pendiente de escribir o borrar la cookie de sesión
def _flush_session_cookie_action() -> None:
    action = st.session_state.pop("pending_cookie_action", None)
    if not action:
        return
    mode, token, max_age = action
    cookie_name_js = json.dumps(SESSION_COOKIE_NAME)
    if mode == "set":
        cookie_val_js = json.dumps(urllib.parse.quote(token, safe=""))
        script = f"""
        <script>
        (function() {{
            var secure = window.location.protocol === "https:" ? "; Secure" : "";
            var value = {cookie_name_js} + "=" + {cookie_val_js} + "; path=/; max-age={int(max_age)}; SameSite=Lax" + secure;
            try {{ window.parent.document.cookie = value; }} catch (e) {{ document.cookie = value; }}
        }})();
        </script>
        """
    else:
        script = f"""
        <script>
        (function() {{
            var secure = window.location.protocol === "https:" ? "; Secure" : "";
            var value = {cookie_name_js} + "=; path=/; max-age=0; SameSite=Lax" + secure;
            try {{ window.parent.document.cookie = value; }} catch (e) {{ document.cookie = value; }}
        }})();
        </script>
        """
    components.html(script, height=0, width=0)


# restaura y valida la sesión de usuario desde la cookie del navegador al recargar la página
def _restore_session_from_cookie(auth_service: AuthService) -> AuthSession | None:
    if st.session_state.get("skip_cookie_restore"):
        return None
    raw_cookie = st.context.cookies.get(SESSION_COOKIE_NAME)
    if not raw_cookie:
        return None
    token = urllib.parse.unquote(str(raw_cookie))
    restored = auth_service.restore_session(token)
    if restored is None:
        _schedule_session_cookie_clear()
        return None
    st.session_state["auth_session"] = restored
    return restored


def _clear_authenticated_session() -> None:
    """Cierra la sesión activa, limpia el estado local y programa el borrado de la cookie."""
    auth_session: AuthSession | None = st.session_state.get("auth_session")
    if auth_session is not None:
        get_logger().log(
            role=auth_session.user.rol,
            message=f"Sesión cerrada por '{auth_session.user.usuario}'",
        )
    st.session_state.pop("auth_session", None)
    st.session_state.pop("mcp_client", None)
    st.session_state.pop("mcp_client_token", None)
    _schedule_session_cookie_clear()
    _reset_conversation_thread()


def main() -> None:
    st.set_page_config(
        page_title="Robotín — Asistente Farmacéutico",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.html(DISPENSARY_STYLES + f"<style>{SVG_ICON_STYLES}</style>")
    _ensure_session_defaults()

    settings = get_settings()
    try:
        auth_service = get_auth_service()
    except RuntimeError as exc:
        get_logger().log(
            role="sistema",
            message="Error de configuración al iniciar autenticación",
            error=str(exc),
        )
        st.error(f"Error de configuración del sistema: {exc}")
        return
    auth_session: AuthSession | None = st.session_state.get("auth_session")
    if auth_session is None:
        auth_session = _restore_session_from_cookie(auth_service)

    if auth_session is None:
        _flush_session_cookie_action()
        logged_in = render_login_screen(auth_service=auth_service, settings=settings)
        if logged_in:
            new_session: AuthSession | None = st.session_state.get("auth_session")
            if new_session is not None:
                _schedule_session_cookie_set(new_session)
            _reset_conversation_thread()
            st.rerun()
        return

    try:
        auth_service.verify_token(auth_session.access_token)
    except Exception:
        _clear_authenticated_session()
        st.warning("Tu sesión ha expirado. Inicia sesión nuevamente para continuar.")
        st.rerun()
        return

    _flush_session_cookie_action()

    if (
        "mcp_client" not in st.session_state
        or st.session_state.get("mcp_client_token") != auth_session.access_token
    ):
        st.session_state["mcp_client"] = RobotinMCPClient(auth_session=auth_session, settings=settings)
        st.session_state["mcp_client_token"] = auth_session.access_token

    mcp_client: RobotinMCPClient = st.session_state["mcp_client"]
    sidebar_events = render_sidebar(
        auth_session=auth_session,
        mcp_client=mcp_client,
    )

    if sidebar_events.get("logout"):
        render_logout_modal(
            auth_session=auth_session,
            on_confirm=_clear_authenticated_session,
        )

    if sidebar_events.get("reset_chat"):
        _reset_conversation_thread()
        st.rerun()
        return

    provider = st.session_state.get("llm_provider", settings.llm_provider)
    model_name = st.session_state.get("llm_model", settings.ollama_model)

    graph = None
    llm_error: str | None = None
    llm_label = humanize_model_name(provider, model_name)
    technical_llm_label = f"{provider.capitalize()} ({model_name})"

    try:
        llm, technical_llm_label = LLMFactory.create(
            provider=provider,
            model=model_name,
            settings=settings,
        )
        llm_label = humanize_model_name(provider, model_name)
        graph = build_robotin_graph(
            llm=llm,
            mcp_client=mcp_client,
            auth_session=auth_session,
            checkpointer=st.session_state["checkpointer"],
            llm_timeout=settings.get_llm_timeout(provider),
        )
    except Exception as exc:
        llm_error = str(exc)
        get_logger().log(
            role=auth_session.user.rol,
            message="Error al inicializar el asistente",
            error=llm_error,
        )

    card_states = mcp_client.get_card_states()
    render_workspace_header(
        auth_session=auth_session,
        card_states=card_states,
        settings=settings,
    )

    graph_config = {"configurable": {"thread_id": st.session_state["thread_id"]}}
    snapshot = graph.get_state(graph_config) if graph is not None else None
    traces_list = list(snapshot.values.get("traces", [])) if (snapshot and snapshot.values) else []
    activity_tab_label = f"Actividad ({len(traces_list)})" if traces_list else "Actividad"

    tab_chat, tab_activity, tab_session = st.tabs(
        ["Conversación", activity_tab_label, "Registro y sesión"]
    )

    with tab_chat:
        render_chat_panel(
            graph=graph,
            graph_config=graph_config,
            auth_session=auth_session,
            settings=settings,
            llm_label=llm_label,
            llm_error=llm_error,
        )

    with tab_activity:
        render_traces_panel(
            graph=graph,
            graph_config=graph_config,
            card_states=card_states,
        )

    with tab_session:
        render_session_audit_panel(
            auth_session=auth_session,
            card_states=card_states,
            llm_label=technical_llm_label,
        )


if __name__ == "__main__":
    main()
