from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import json
import time
from typing import Annotated, Any, Literal, TypedDict

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt

from robotin.agent.prompts import build_system_prompt
from robotin.auth.service import AuthSession
from robotin.mcp.client import RobotinMCPClient, run_async_sync
from robotin.utils.logger import get_logger


def _merge_traces(
    existing: list[dict[str, Any]] | None,
    new_items: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    combined = list(existing or [])
    if new_items:
        combined.extend(new_items)
    return combined


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    turn_id: int
    role: str
    traces: Annotated[list[dict[str, Any]], _merge_traces]


def _format_confirmation_question(actions: list[dict[str, Any]]) -> str:
    if len(actions) == 1:
        action = actions[0]
        tool_name = action["tool"]
        if tool_name == "agendar_cita":
            args = action.get("args", {})
            servicio = args.get("servicio", "servicio clínico")
            sucursal = args.get("sucursal", "")
            inicio = args.get("inicio", "")
            if not inicio:
                fecha = args.get("fecha", "")
                hora = args.get("hora", "")
                if fecha and hora:
                    inicio = f"{fecha} a las {hora}"
                else:
                    inicio = fecha or hora
            if inicio and sucursal:
                return f"¿Confirmas agendar la cita de {servicio} en la sucursal {sucursal} para {inicio}?"
            if inicio:
                return f"¿Confirmas agendar la cita de {servicio} para {inicio}?"
            if sucursal:
                return f"¿Confirmas agendar la cita de {servicio} en la sucursal {sucursal}?"
            return f"¿Confirmas agendar la cita de {servicio}?"
        if tool_name == "cancelar_cita":
            folio = action.get("args", {}).get("cita_id", "")
            return f"¿Confirmas cancelar la cita con folio {folio}?"
        if tool_name == "registrar_asistencia":
            folio = action.get("args", {}).get("cita_id", "")
            return f"¿Confirmas registrar la asistencia para la cita {folio}?"
        if tool_name == "reindexar_catalogo":
            return "¿Confirmas ejecutar la reindexación completa del catálogo de soporte?"
        return f"¿Confirmas ejecutar la herramienta {tool_name} en la tarjeta {action['tarjeta']}?"
    names = ", ".join(a["tool"] for a in actions)
    return f"¿Confirmas ejecutar las siguientes operaciones que modifican datos ({names})?"


def _stringify_tool_output(raw_output: Any) -> str:
    if isinstance(raw_output, str):
        return raw_output
    if isinstance(raw_output, (dict, list)):
        return json.dumps(raw_output, ensure_ascii=False)
    return str(raw_output)


def _is_timeout_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (TimeoutError, FuturesTimeoutError, httpx.TimeoutException)):
            return True
        name = type(current).__name__.lower()
        if "timeout" in name or "deadlineexceeded" in name:
            return True
        current = current.__cause__ or current.__context__
    return False


def _invoke_with_timeout(runnable: Any, payload: Any, timeout_seconds: float | None) -> Any:
    if timeout_seconds is None or timeout_seconds <= 0:
        return runnable.invoke(payload)
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(runnable.invoke, payload)
    try:
        return future.result(timeout=timeout_seconds)
    finally:
        # Avoid blocking the caller if the underlying SDK ignores cancellation on timeout.
        executor.shutdown(wait=False, cancel_futures=True)


def build_robotin_graph(
    llm: BaseChatModel,
    mcp_client: RobotinMCPClient,
    auth_session: AuthSession,
    checkpointer: BaseCheckpointSaver | None = None,
    llm_timeout: float | None = None,
):
    logger = get_logger()
    role = auth_session.user.rol
    tools = mcp_client.get_tools()
    llm_with_tools = llm.bind_tools(tools) if tools else llm
    system_prompt = build_system_prompt(auth_session, mcp_client.get_card_states())

    def agent_node(state: AgentState) -> dict[str, Any]:
        input_messages: list[BaseMessage] = [SystemMessage(content=system_prompt), *state["messages"]]
        try:
            response = _invoke_with_timeout(llm_with_tools, input_messages, llm_timeout)
            tool_calls = getattr(response, "tool_calls", None) or []
            if tool_calls:
                requested = ", ".join(tc.get("name", "") for tc in tool_calls)
                logger.log(
                    role=role,
                    message=f"El modelo solicitó herramientas: {requested}",
                    tool=requested,
                )
            else:
                preview = str(response.content)[:140]
                logger.log(role=role, message=f"Respuesta generada: {preview}")
            return {"messages": [response]}
        except Exception as exc:
            err_text = str(exc) or type(exc).__name__
            if _is_timeout_error(exc):
                limit_label = f" ({int(llm_timeout)}s)" if llm_timeout else ""
                logger.log(
                    role=role,
                    message=f"Tiempo de espera agotado al invocar el modelo de lenguaje{limit_label}",
                    error=err_text,
                )
                timeout_msg = AIMessage(
                    content=(
                        f"El modelo de lenguaje excedió el tiempo máximo de espera{limit_label} sin responder. "
                        "Intenta enviar tu consulta nuevamente o cambia de proveedor en la barra lateral."
                    )
                )
                return {"messages": [timeout_msg]}
            logger.log(
                role=role,
                message="Fallo al invocar el modelo de lenguaje",
                error=err_text,
            )
            fallback_msg = AIMessage(
                content=(
                    "No fue posible obtener respuesta del modelo de lenguaje configurado. "
                )
            )
            return {"messages": [fallback_msg]}

    def route_after_agent(state: AgentState) -> Literal["end", "tools", "confirm"]:
        messages = state.get("messages", [])
        if not messages:
            return "end"
        last_message = messages[-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []
        if not tool_calls:
            return "end"
        for tc in tool_calls:
            if mcp_client.requires_confirmation(tc.get("name", "")):
                return "confirm"
        return "tools"

    def confirm_node(state: AgentState) -> Command[Literal["tools", "agent"]]:
        last_message = state["messages"][-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []
        turn_id = state.get("turn_id", 1)

        actions_payload: list[dict[str, Any]] = []
        write_actions: list[dict[str, Any]] = []
        for tc in tool_calls:
            t_name = tc.get("name", "")
            reg = mcp_client.get_registered_tool(t_name)
            item = {
                "id": tc.get("id", ""),
                "tool": t_name,
                "tarjeta": reg.tarjeta_label if reg else "Desconocida",
                "qualified_name": reg.qualified_name if reg else t_name,
                "args": tc.get("args", {}),
                "requires_confirmation": mcp_client.requires_confirmation(t_name),
            }
            actions_payload.append(item)
            if item["requires_confirmation"]:
                write_actions.append(item)

        target_for_prompt = write_actions or actions_payload
        interrupt_payload = {
            "question": _format_confirmation_question(target_for_prompt),
            "actions": target_for_prompt,
            "turn_id": turn_id,
        }

        decision = interrupt(interrupt_payload)
        approved = bool(decision.get("approved") if isinstance(decision, dict) else decision)

        if approved:
            approved_tools = ", ".join(a["qualified_name"] for a in target_for_prompt)
            logger.log(
                role=role,
                message="Operación confirmada por el usuario",
                tool=approved_tools,
            )
            return Command(goto="tools")

        cancelled_messages: list[ToolMessage] = []
        cancelled_traces: list[dict[str, Any]] = []
        for item in actions_payload:
            cancelled_messages.append(
                ToolMessage(
                    content="Operación cancelada por el usuario en el paso de confirmación.",
                    name=item["tool"],
                    tool_call_id=item["id"],
                )
            )
            cancelled_traces.append(
                {
                    "turn_id": turn_id,
                    "tarjeta": item["tarjeta"],
                    "tool": item["tool"],
                    "args": item["args"],
                    "output": "Cancelado por el usuario",
                    "elapsed_seconds": 0.0,
                    "status": "cancelado",
                    "mode": "confirmacion",
                }
            )
            logger.log(
                role=role,
                message="Operación cancelada por el usuario",
                tool=item["qualified_name"],
            )

        return Command(
            goto="agent",
            update={
                "messages": cancelled_messages,
                "traces": cancelled_traces,
            },
        )

    def tools_node(state: AgentState) -> dict[str, Any]:
        last_message = state["messages"][-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []
        turn_id = state.get("turn_id", 1)

        tool_messages: list[ToolMessage] = []
        step_traces: list[dict[str, Any]] = []

        for tc in tool_calls:
            t_name = tc.get("name", "")
            t_args = tc.get("args", {}) or {}
            t_id = tc.get("id", "")
            registered = mcp_client.get_registered_tool(t_name)

            if registered is None:
                err_msg = f"Herramienta '{t_name}' no autorizada para el rol '{role}'."
                logger.log(role=role, message="Intento de uso de herramienta no autorizada", tool=t_name, error=err_msg)
                tool_messages.append(ToolMessage(content=err_msg, name=t_name, tool_call_id=t_id))
                step_traces.append(
                    {
                        "turn_id": turn_id,
                        "tarjeta": "No autorizada",
                        "tool": t_name,
                        "args": t_args,
                        "output": err_msg,
                        "elapsed_seconds": 0.0,
                        "status": "error",
                        "mode": "bloqueado",
                    }
                )
                continue

            started = time.perf_counter()
            status = "ok"
            error_str = ""
            try:
                tool_obj = registered.tool
                if getattr(tool_obj, "coroutine", None) is not None:
                    raw_result = run_async_sync(tool_obj.ainvoke(t_args))
                else:
                    raw_result = tool_obj.invoke(t_args)
                output_text = _stringify_tool_output(raw_result)
            except Exception as exc:
                status = "error"
                error_str = str(exc)
                output_text = json.dumps({"error": error_str}, ensure_ascii=False)

            elapsed = round(time.perf_counter() - started, 3)
            logger.log(
                role=role,
                message=f"Ejecución de herramienta ({elapsed:.2f}s)",
                tool=registered.qualified_name,
                error=error_str,
            )

            tool_messages.append(
                ToolMessage(
                    content=output_text,
                    name=t_name,
                    tool_call_id=t_id,
                )
            )
            step_traces.append(
                {
                    "turn_id": turn_id,
                    "tarjeta": registered.tarjeta_label,
                    "tool": t_name,
                    "args": t_args,
                    "output": output_text,
                    "elapsed_seconds": elapsed,
                    "status": status,
                    "mode": registered.mode,
                }
            )

        return {
            "messages": tool_messages,
            "traces": step_traces,
        }

    builder = StateGraph(AgentState)
    builder.add_node("agent", agent_node)
    builder.add_node("confirm", confirm_node)
    builder.add_node("tools", tools_node)

    builder.add_edge(START, "agent")
    builder.add_conditional_edges(
        "agent",
        route_after_agent,
        {
            "end": END,
            "tools": "tools",
            "confirm": "confirm",
        },
    )
    builder.add_edge("tools", "agent")

    saver = checkpointer if checkpointer is not None else MemorySaver()
    return builder.compile(checkpointer=saver)
