"""Servidor FastMCP de Medicina (Tools, Resources y Prompts) sobre Streamable HTTP."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.types import ASGIApp

from .auth import ALLOWED_MEDICINA_ROLES, JWTAuthMiddleware
from .config import Settings
from .db_client import InventoryProvider, InventoryRecord, InventoryServiceError, PharmacyDBClient
from .prolog_engine import PrologEngine, normalize_med_or_diag

_READONLY_TOOL = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

_MEDICAL_DISCLAIMER = (
    "Aviso clínico: esta orientación se basa en la base de conocimiento farmacológica académica "
    "y existencias reportadas; no sustituye la evaluación ni la prescripción de un profesional de la salud."
)


def _format_inventory_rows(rows: list[InventoryRecord]) -> list[dict[str, Any]]:
    return [
        {
            "producto": r.producto,
            "principio_activo": r.principio_activo,
            "presentacion": r.presentacion,
            "sucursal": r.sucursal,
            "existencias": r.existencias,
            "fecha_actualizacion": r.fecha,
            "requiere_receta": r.requiere_receta,
            "precio_venta_q": r.precio_venta,
        }
        for r in rows
    ]


def create_mcp_server(engine: PrologEngine, inventory: InventoryProvider) -> FastMCP:
    """Construye la instancia FastMCP con las 5 tools, 3 resources y 2 prompts de Medicina."""
    mcp = FastMCP(
        name="medicina-mcp",
        instructions=(
            "Sistema experto farmacéutico respaldado por SWI-Prolog y consultas de existencias vía MCP. "
            "Prioriza seguridad clínica: verifica contraindicaciones, alergias, interacciones y signos de alarma "
            "antes de recomendar medicamentos y nunca inventa dosis."
        ),
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool(
        name="diagnosticar",
        description=(
            "Evalúa síntomas del paciente contra la base de conocimiento clínica en Prolog, "
            "considerando edad, peso, embarazo, alergias y medicamentos actuales. "
            "Detecta signos de alarma y determina si requiere referencia médica o a emergencias."
        ),
        annotations=_READONLY_TOOL,
    )
    async def diagnosticar(
        sintomas: list[str],
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> dict[str, Any]:
        resultado = await asyncio.to_thread(
            engine.diagnosticar,
            sintomas,
            edad,
            peso_kg,
            embarazo,
            alergias or [],
            medicamentos_actuales or [],
        )
        resultado["aviso"] = _MEDICAL_DISCLAIMER
        return resultado

    @mcp.tool(
        name="recomendar_medicamento",
        description=(
            "Devuelve medicamentos seguros para un diagnóstico según el perfil del paciente "
            "(edad, peso, embarazo, alergias y medicamentos actuales) con su dosis de referencia "
            "del catálogo y los descartados con su motivo. Si hay signos de alarma, no recomienda y refiere."
        ),
        annotations=_READONLY_TOOL,
    )
    async def recomendar_medicamento(
        diagnostico: str,
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
        sintomas: list[str] | None = None,
    ) -> dict[str, Any]:
        resultado = await asyncio.to_thread(
            engine.recomendar_medicamento,
            diagnostico,
            edad,
            peso_kg,
            embarazo,
            alergias or [],
            medicamentos_actuales or [],
            sintomas or [],
        )
        resultado["aviso"] = _MEDICAL_DISCLAIMER
        return resultado

    @mcp.tool(
        name="verificar_interacciones",
        description=(
            "Verifica en Prolog todos los pares de medicamentos proporcionados para detectar "
            "interacciones farmacológicas conocidas, su gravedad y explicación clínica."
        ),
        annotations=_READONLY_TOOL,
    )
    async def verificar_interacciones(medicamentos: list[str]) -> dict[str, Any]:
        if not medicamentos:
            return {"ok": False, "error": "Debe proporcionar al menos un medicamento para verificar interacciones."}
        resultado = await asyncio.to_thread(engine.verificar_interacciones, medicamentos)
        resultado["aviso"] = _MEDICAL_DISCLAIMER
        return resultado

    @mcp.tool(
        name="revisar_existencias",
        description=(
            "Consulta en el servidor MCP de Base de datos las unidades disponibles de un medicamento "
            "en la sucursal indicada o en todas las sucursales con existencias."
        ),
        annotations=_READONLY_TOOL,
    )
    async def revisar_existencias(medicamento: str, sucursal: str | None = None) -> dict[str, Any]:
        if not medicamento or not medicamento.strip():
            return {"ok": False, "error": "Debe indicar el nombre o principio activo del medicamento."}

        resolved = await asyncio.to_thread(engine.resolver_medicamento, medicamento)
        nombre_canon = resolved.get("nombre") if resolved.get("encontrado") else medicamento.strip()
        pa_resolved = resolved.get("principio_activo") if resolved.get("encontrado") else None
        # Solo filtrar también por principio activo cuando el usuario consultó por principio activo
        pa_query = (
            pa_resolved
            if resolved.get("encontrado") and (pa_resolved == normalize_med_or_diag(medicamento))
            else None
        )

        try:
            records = await inventory.get_inventory(
                medicamento=nombre_canon or medicamento.strip(),
                principio_activo=pa_query,
                sucursal=sucursal,
            )
        except InventoryServiceError as exc:
            return {
                "ok": False,
                "medicamento_consultado": medicamento,
                "sucursal_consultada": sucursal,
                "error": str(exc),
            }

        if sucursal and sucursal.strip():
            filtrados = records
            disponible = any(r.existencias > 0 for r in filtrados)
        else:
            filtrados = [r for r in records if r.existencias > 0]
            disponible = len(filtrados) > 0

        return {
            "ok": True,
            "medicamento_consultado": medicamento,
            "principio_activo_resuelto": pa_resolved,
            "sucursal_consultada": sucursal,
            "disponible": disponible,
            "total_unidades": sum(r.existencias for r in filtrados),
            "existencias": _format_inventory_rows(filtrados),
        }

    @mcp.tool(
        name="sugerir_alternativa",
        description=(
            "Propone medicamentos equivalentes (mismo principio activo, genérico o alternativa terapéutica) "
            "que sean seguros para el paciente según Prolog y que tengan existencias en la sucursal."
        ),
        annotations=_READONLY_TOOL,
    )
    async def sugerir_alternativa(
        medicamento: str,
        sucursal: str,
        edad: int = 30,
        peso_kg: float = 70.0,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> dict[str, Any]:
        if not sucursal or not sucursal.strip():
            return {"ok": False, "error": "Debe especificar la sucursal donde buscar alternativas disponibles."}

        prolog_alts = await asyncio.to_thread(
            engine.alternativas_seguras,
            medicamento,
            edad,
            peso_kg,
            embarazo,
            alergias or [],
            medicamentos_actuales or [],
        )
        if not prolog_alts.get("ok"):
            return prolog_alts

        alternativas_con_stock: list[dict[str, Any]] = []
        sin_stock: list[dict[str, Any]] = []
        errores_bd: list[str] = []

        for alt in prolog_alts.get("alternativas", []):
            try:
                stock_rows = await inventory.get_inventory(
                    medicamento=alt["nombre"],
                    principio_activo=None,
                    sucursal=sucursal,
                )
            except InventoryServiceError as exc:
                errores_bd.append(str(exc))
                continue

            con_unidades = [r for r in stock_rows if r.existencias > 0]
            if con_unidades:
                alternativas_con_stock.append(
                    {
                        **alt,
                        "sucursal": con_unidades[0].sucursal,
                        "existencias": sum(r.existencias for r in con_unidades),
                        "precio_venta_q": con_unidades[0].precio_venta,
                    }
                )
            else:
                sin_stock.append({"nombre": alt["nombre"], "principio_activo": alt["principio_activo"]})

        if errores_bd and not alternativas_con_stock and not sin_stock:
            return {
                "ok": False,
                "medicamento_original": prolog_alts["medicamento_original"],
                "sucursal": sucursal,
                "error": errores_bd[0],
            }

        return {
            "ok": True,
            "medicamento_original": prolog_alts["medicamento_original"],
            "principio_activo_original": prolog_alts["principio_activo_original"],
            "sucursal": sucursal,
            "alternativas_disponibles": alternativas_con_stock,
            "alternativas_seguras_sin_existencia": sin_stock,
            "aviso": _MEDICAL_DISCLAIMER,
        }

    @mcp.resource(
        "medicina://enfermedades",
        name="Enfermedades de la base de conocimiento",
        description="Enfermedades registradas en Prolog con sus criterios diagnósticos y de exclusión.",
        mime_type="application/json",
    )
    async def resource_enfermedades() -> str:
        enfermedades = await asyncio.to_thread(engine.listar_enfermedades)
        return json.dumps({"enfermedades": enfermedades}, ensure_ascii=False, indent=2)

    @mcp.resource(
        "medicina://medicamentos/{principio_activo}",
        name="Ficha de medicamento",
        description="Ficha farmacológica de un medicamento o principio activo (use 'all' para todo el catálogo).",
        mime_type="application/json",
    )
    async def resource_medicamento(principio_activo: str) -> str:
        fichas = await asyncio.to_thread(engine.ficha_medicamento, principio_activo)
        return json.dumps(
            {
                "consulta": principio_activo,
                "encontrado": len(fichas) > 0,
                "medicamentos": fichas,
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.resource(
        "medicina://signos-alarma",
        name="Signos de alarma clínica",
        description="Signos de alarma y nivel de referencia obligatorio (médico o emergencias).",
        mime_type="application/json",
    )
    async def resource_signos_alarma() -> str:
        alarmas = await asyncio.to_thread(engine.listar_signos_alarma)
        return json.dumps({"signos_alarma": alarmas}, ensure_ascii=False, indent=2)

    @mcp.prompt(
        name="consulta_paciente",
        description="Guía clínica paso a paso para diagnosticar, verificar seguridad y revisar existencias en sucursal.",
    )
    def prompt_consulta_paciente(sintomas: str, edad: str, sucursal: str) -> str:
        return (
            f"Atiende al paciente de {edad} años que presenta: {sintomas}, consultando disponibilidad en '{sucursal}'.\n"
            "Sigue estrictamente este flujo de herramientas sin omitir validaciones:\n"
            "1. Llama a `diagnosticar` con la lista de síntomas y datos del paciente (si falta peso o alergias, indícalo o usa valores explícitos aclarados).\n"
            "2. Si hay signos de alarma, detén cualquier recomendación farmacológica y refiere de inmediato al destino indicado.\n"
            "3. Llama a `recomendar_medicamento` para el diagnóstico más probable y verifica que no existan contraindicaciones ni alergias.\n"
            "4. Llama a `revisar_existencias` para los medicamentos seguros en la sucursal solicitada.\n"
            "5. Si no hay existencias en esa sucursal, llama a `sugerir_alternativa` para proponer un equivalente seguro disponible.\n"
            "6. Cierra siempre recordando que esta orientación farmacéutica no sustituye la evaluación de un médico profesional."
        )

    @mcp.prompt(
        name="revisar_tratamiento",
        description="Guía para analizar interacciones farmacológicas en el tratamiento actual de un paciente.",
    )
    def prompt_revisar_tratamiento(medicamentos_actuales: str) -> str:
        return (
            f"Analiza el tratamiento actual del paciente: {medicamentos_actuales}.\n"
            "1. Llama a `verificar_interacciones` pasando la lista exacta de medicamentos.\n"
            "2. Explica claramente cada par con interacción detectada, su nivel de gravedad (grave/moderada) y el mecanismo de riesgo.\n"
            "3. Si existen interacciones graves, recomienda consultar con el médico tratante antes de modificar o suspender dosis."
        )

    return mcp


def create_asgi_app(
    settings: Settings | None = None,
    inventory_provider: InventoryProvider | None = None,
    engine: PrologEngine | None = None,
) -> ASGIApp:
    """Construye la aplicación ASGI completa con Streamable HTTP y middleware de autenticación."""
    cfg = settings or Settings()
    prolog_engine = engine or PrologEngine(cfg.prolog_main_path)
    inv_provider = inventory_provider or PharmacyDBClient(cfg)

    mcp_server = create_mcp_server(prolog_engine, inv_provider)
    starlette_app = mcp_server.streamable_http_app()

    return JWTAuthMiddleware(
        app=starlette_app,
        verification_key=cfg.resolve_public_key(),
        algorithm=cfg.jwt_algorithm,
        allowed_origins=cfg.parsed_allowed_origins(),
        issuer=cfg.jwt_issuer,
        audience=cfg.jwt_audience,
        allowed_roles=ALLOWED_MEDICINA_ROLES,
    )
