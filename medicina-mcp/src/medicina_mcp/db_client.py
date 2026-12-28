"""Cliente MCP Streamable HTTP hacia base-datos-mcp para existencias y catálogo."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import time
from typing import Any, Protocol
import uuid

import httpx
import jwt
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .auth import get_current_claims
from .config import Settings
from .prolog_engine import strip_accents


class InventoryServiceError(RuntimeError):
    """Error al consultar existencias o catálogo en base-datos-mcp."""


@dataclass(frozen=True)
class InventoryRecord:
    """Registro normalizado de existencias de un producto en una sucursal."""

    producto: str
    principio_activo: str
    presentacion: str
    sucursal: str
    existencias: int
    fecha: str | None = None
    requiere_receta: bool | None = None
    precio_venta: float | None = None


@dataclass(frozen=True)
class CatalogSyncPayload:
    """Datos sincronizables desde base-datos-mcp para actualizar hechos Prolog."""

    productos: list[dict[str, Any]]
    enfermedades: list[dict[str, Any]]


class InventoryProvider(Protocol):
    """Puerto de acceso a inventario y catálogo desacoplado de la BD directa."""

    async def get_inventory(
        self,
        medicamento: str,
        principio_activo: str | None = None,
        sucursal: str | None = None,
    ) -> list[InventoryRecord]:
        """Obtiene las existencias actuales de un medicamento por sucursal."""

    async def fetch_catalog_sync(self) -> CatalogSyncPayload:
        """Obtiene productos y enfermedades desde vistas visibles para farmacéutico."""


def _norm_match(value: str) -> str:
    return re.sub(r"\s+", " ", strip_accents(value).lower().strip())


def _parse_sucursal_id(value: str) -> int | None:
    """Extrae un ID entero positivo si el parámetro sucursal es numérico o 'Sucursal N'."""
    match = re.fullmatch(r"(?:sucursal[\s_#-]*|id[\s_#-]*)?(\d+)", value.strip(), re.IGNORECASE)
    if not match:
        return None
    suc_id = int(match.group(1))
    return suc_id if suc_id > 0 else None


def _escape_sql_like(value: str, wildcard_spaces: bool = False) -> str:
    sanitized = value.replace("\x00", "").replace("'", "''")
    sanitized = sanitized.replace("%", "").strip()
    if wildcard_spaces:
        sanitized = re.sub(r"[_\s+]+", "%", sanitized).strip("%")
    else:
        sanitized = sanitized.replace("_", " ").strip()
    return sanitized


def _quote_ident(name: str) -> str:
    cleaned = name.strip().strip('"')
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", cleaned):
        raise InventoryServiceError(f"Nombre de vista o columna inesperado: {name}")
    parts = [f'"{part}"' for part in cleaned.split(".")]
    return ".".join(parts)


def parse_tool_rows(result: Any) -> list[dict[str, Any]]:
    """Extrae filas tabulares desde CallToolResult (JSON, structuredContent o tabla Markdown)."""
    if getattr(result, "isError", False):
        texts = [getattr(item, "text", "") for item in getattr(result, "content", [])]
        raise InventoryServiceError(" ".join(t for t in texts if t) or "Error al consultar base-datos-mcp.")

    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        rows = _rows_from_obj(structured)
        if rows is not None:
            return rows

    for item in getattr(result, "content", []):
        text = getattr(item, "text", None)
        if not text:
            continue
        stripped = text.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                parsed = None
            if parsed is not None:
                rows = _rows_from_obj(parsed)
                if rows is not None:
                    return rows
        md_rows = _parse_markdown_table(stripped)
        if md_rows is not None:
            return md_rows
    return []


def _rows_from_obj(obj: Any) -> list[dict[str, Any]] | None:
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)]
    if not isinstance(obj, dict):
        return None
    for key in ("filas", "rows", "resultados", "vistas", "views", "data", "columnas_info", "columnas", "columns"):
        val = obj.get(key)
        if isinstance(val, list):
            if val and isinstance(val[0], dict):
                return val
            if val and isinstance(val[0], str) and key in ("vistas", "views"):
                return [{"nombre": item} for item in val]
            if val and isinstance(val[0], str) and key in ("columnas", "columns") and "filas" not in obj and "rows" not in obj:
                return [{"columna": item} for item in val]
            if val and isinstance(val[0], list):
                cols = obj.get("columnas") or obj.get("columns") or []
                if cols:
                    return [dict(zip(cols, row)) for row in val]
            if not val and key not in ("columnas", "columns"):
                return []
    cols = obj.get("columnas") or obj.get("columns")
    if isinstance(cols, list):
        return []
    return None


def _parse_markdown_table(text: str) -> list[dict[str, Any]] | None:
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith("|") and line.strip().endswith("|")]
    if len(lines) < 2:
        return None
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    if len(headers) == 0:
        return None
    start_idx = 1
    if len(lines) >= 2 and all(set(cell.strip()) <= {"-", ":"} for cell in lines[1].strip("|").split("|")):
        start_idx = 2
    rows: list[dict[str, Any]] = []
    for line in lines[start_idx:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != len(headers):
            continue
        rows.append(dict(zip(headers, cells)))
    return rows


def _to_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    try:
        return int(float(str(val).strip()))
    except ValueError:
        return default


def _to_optional_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(str(val).strip())
    except ValueError:
        return None


def _to_optional_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    low = str(val).strip().lower()
    if low in {"true", "t", "1", "si", "sí"}:
        return True
    if low in {"false", "f", "0", "no"}:
        return False
    return None


class PharmacyDBClient:
    """Cliente MCP Streamable HTTP autenticado para consultar a base-datos-mcp."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cached_schema: dict[str, Any] | None = None
        self._cache_expires_at: float = 0.0

    def _get_service_token(self) -> str:
        if self._settings.db_mcp_service_token and self._settings.db_mcp_service_token.strip():
            return self._settings.db_mcp_service_token.strip()

        private_key = self._settings.resolve_private_key()
        if not private_key:
            raise InventoryServiceError(
                "No hay DB_MCP_SERVICE_TOKEN, SERVICE_JWT_PRIVATE_KEY, SERVICE_JWT_PRIVATE_KEY_PATH "
                "ni JWT_PRIVATE_KEY_PATH configurados para autenticar ante base-datos-mcp."
            )

        caller = get_current_claims()
        iat_ts = int(datetime.now(timezone.utc).timestamp())
        payload = {
            "sub": caller.sub if caller else "svc-medicina",
            "username": caller.username if caller else "svc.medicina",
            "role": "farmaceutico",
            "cliente_id": None,
            "sucursal_id": None,
            "iss": self._settings.resolve_service_issuer(),
            "aud": self._settings.service_jwt_audience,
            "iat": iat_ts,
            "nbf": iat_ts,
            "exp": iat_ts + self._settings.service_jwt_ttl_seconds,
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(
            payload,
            private_key,
            algorithm=self._settings.jwt_algorithm,
            headers={
                "alg": self._settings.jwt_algorithm,
                "typ": "JWT",
                "kid": self._settings.service_jwt_kid,
            },
        )

    async def _call_db_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        token = self._get_service_token()
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(headers=headers, timeout=self._settings.db_mcp_timeout_seconds) as http_client:
                async with streamable_http_client(self._settings.db_mcp_url, http_client=http_client) as (
                    read_stream,
                    write_stream,
                    _,
                ):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        return await session.call_tool(tool_name, arguments)
        except InventoryServiceError:
            raise
        except Exception as exc:
            raise InventoryServiceError(
                f"No fue posible comunicarse con base-datos-mcp ({self._settings.db_mcp_url}): {exc}"
            ) from exc

    async def _discover_views(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cached_schema and now < self._cache_expires_at:
            return self._cached_schema

        views_res = await self._call_db_tool("listar_vistas", {})
        view_rows = parse_tool_rows(views_res)
        view_names: list[str] = []
        for row in view_rows:
            for key in ("nombre", "vista", "view_name", "table_name", "name"):
                if key in row and row[key]:
                    view_names.append(str(row[key]))
                    break

        view_columns: dict[str, set[str]] = {}
        for vname in view_names:
            low = vname.lower()
            if any(tok in low for tok in ("invent", "exist", "product", "sucurs", "enferm", "medic")):
                desc_res = await self._call_db_tool("describir_vista", {"nombre": vname})
                cols = set()
                for crow in parse_tool_rows(desc_res):
                    for ckey in ("columna", "column_name", "nombre", "name", "campo"):
                        if ckey in crow and crow[ckey]:
                            cols.add(str(crow[ckey]).lower())
                            break
                view_columns[vname] = cols

        schema = {
            "view_names": view_names,
            "view_columns": view_columns,
        }
        self._cached_schema = schema
        self._cache_expires_at = now + 300.0
        return schema

    def _build_inventory_sql(
        self,
        schema: dict[str, Any],
        medicamento: str,
        principio_activo: str | None,
        sucursal: str | None,
    ) -> str:
        view_names: list[str] = schema["view_names"]
        view_cols: dict[str, set[str]] = schema["view_columns"]

        # 1. Vista explícita o denormalizada (contiene producto, sucursal y existencias)
        inv_override = self._settings.db_view_inventario
        if inv_override and inv_override in view_cols:
            cols = view_cols[inv_override]
            if {"existencias"} <= cols and ({"producto"} <= cols or {"nombre"} <= cols) and (
                {"sucursal"} <= cols or {"sucursal_nombre"} <= cols
            ):
                return self._sql_single_inventory_view(inv_override, cols, medicamento, principio_activo, sucursal)

        for vname, cols in view_cols.items():
            has_stock = "existencias" in cols or "stock" in cols
            has_prod = "producto" in cols or "producto_nombre" in cols or "nombre" in cols
            has_suc = "sucursal" in cols or "sucursal_nombre" in cols
            if has_stock and has_prod and has_suc:
                return self._sql_single_inventory_view(vname, cols, medicamento, principio_activo, sucursal)

        # 2. Vistas normalizadas separadas (inventario + producto + sucursal)
        inv_view = self._find_view(self._settings.db_view_inventario, view_names, view_cols, ("invent", "exist"))
        prod_view = self._find_view(self._settings.db_view_producto, view_names, view_cols, ("product", "catalog"))
        suc_view = self._find_view(self._settings.db_view_sucursal, view_names, view_cols, ("sucurs",))

        if inv_view and prod_view and suc_view:
            return self._sql_joined_inventory(
                inv_view,
                prod_view,
                suc_view,
                view_cols.get(inv_view, set()),
                view_cols.get(prod_view, set()),
                view_cols.get(suc_view, set()),
                medicamento,
                principio_activo,
                sucursal,
            )

        raise InventoryServiceError(
            "No se encontraron vistas de inventario/producto/sucursal compatibles en base-datos-mcp."
        )

    def _find_view(
        self,
        override: str | None,
        view_names: list[str],
        view_cols: dict[str, set[str]],
        keywords: tuple[str, ...],
    ) -> str | None:
        if override:
            return override
        for vname in view_names:
            low = vname.lower()
            if any(k in low for k in keywords):
                return vname
        for vname in view_cols:
            low = vname.lower()
            if any(k in low for k in keywords):
                return vname
        return None

    def _sql_single_inventory_view(
        self,
        view_name: str,
        cols: set[str],
        medicamento: str,
        principio_activo: str | None,
        sucursal: str | None,
    ) -> str:
        prod_col = "producto" if "producto" in cols else ("producto_nombre" if "producto_nombre" in cols else "nombre")
        suc_col = "sucursal" if "sucursal" in cols else "sucursal_nombre"
        stock_col = "existencias" if "existencias" in cols else "stock"
        pa_col = "principio_activo" if "principio_activo" in cols else None
        pres_col = "presentacion" if "presentacion" in cols else None
        rec_col = "requiere_receta" if "requiere_receta" in cols else None
        precio_col = "precio_venta" if "precio_venta" in cols else None
        fecha_col = "fecha" if "fecha" in cols else None

        select_parts = [
            f"{_quote_ident(prod_col)} AS producto",
            f"{_quote_ident(suc_col)} AS sucursal",
            f"{_quote_ident(stock_col)} AS existencias",
            f"{_quote_ident(pa_col)} AS principio_activo" if pa_col else "'' AS principio_activo",
            f"{_quote_ident(pres_col)} AS presentacion" if pres_col else "'' AS presentacion",
            f"{_quote_ident(rec_col)} AS requiere_receta" if rec_col else "NULL AS requiere_receta",
            f"{_quote_ident(precio_col)} AS precio_venta" if precio_col else "NULL AS precio_venta",
            f"{_quote_ident(fecha_col)}::text AS fecha" if fecha_col else "NULL AS fecha",
        ]

        suc_id_col = _quote_ident("sucursal_id") if "sucursal_id" in cols else None
        filters = self._build_where_clauses(
            prod_col,
            pa_col,
            suc_col,
            medicamento,
            principio_activo,
            sucursal,
            suc_id_expr=suc_id_col,
        )
        where_sql = f" WHERE {' AND '.join(filters)}" if filters else ""
        if fecha_col:
            distinct_prefix = f"DISTINCT ON ({_quote_ident(prod_col)}, {_quote_ident(suc_col)}) "
            order_sql = f" ORDER BY {_quote_ident(prod_col)}, {_quote_ident(suc_col)}, {_quote_ident(fecha_col)} DESC"
        else:
            distinct_prefix = ""
            order_sql = f" ORDER BY {_quote_ident(prod_col)}, {_quote_ident(suc_col)}"

        return f"SELECT {distinct_prefix}{', '.join(select_parts)} FROM {_quote_ident(view_name)}{where_sql}{order_sql}"

    def _sql_joined_inventory(
        self,
        inv_view: str,
        prod_view: str,
        suc_view: str,
        inv_cols: set[str],
        prod_cols: set[str],
        suc_cols: set[str],
        medicamento: str,
        principio_activo: str | None,
        sucursal: str | None,
    ) -> str:
        has_fecha = "fecha" in inv_cols or not inv_cols
        prod_name_col = "nombre" if ("nombre" in prod_cols or not prod_cols) else "producto"
        suc_name_col = "nombre" if ("nombre" in suc_cols or not suc_cols) else "sucursal"
        pa_col = "p.principio_activo" if ("principio_activo" in prod_cols or not prod_cols) else "''"
        pres_col = "p.presentacion" if ("presentacion" in prod_cols or not prod_cols) else "''"
        rec_col = "p.requiere_receta" if ("requiere_receta" in prod_cols or not prod_cols) else "NULL"
        precio_col = "p.precio_venta" if ("precio_venta" in prod_cols or not prod_cols) else "NULL"

        filters = self._build_where_clauses(
            f"p.{prod_name_col}",
            "p.principio_activo" if ("principio_activo" in prod_cols or not prod_cols) else None,
            f"s.{suc_name_col}",
            medicamento,
            principio_activo,
            sucursal,
            suc_id_expr="s.sucursal_id",
        )
        where_sql = f" WHERE {' AND '.join(filters)}" if filters else ""
        if has_fecha:
            distinct_sql = "DISTINCT ON (p.producto_id, s.sucursal_id) "
            fecha_expr = "i.fecha::text AS fecha"
            order_sql = " ORDER BY p.producto_id, s.sucursal_id, i.fecha DESC"
        else:
            distinct_sql = ""
            fecha_expr = "NULL AS fecha"
            order_sql = f" ORDER BY p.{prod_name_col}, s.{suc_name_col}"

        return (
            f"SELECT {distinct_sql}"
            f"p.{prod_name_col} AS producto, "
            f"{pa_col} AS principio_activo, "
            f"{pres_col} AS presentacion, "
            f"s.{suc_name_col} AS sucursal, "
            f"i.existencias AS existencias, "
            f"{rec_col} AS requiere_receta, "
            f"{precio_col} AS precio_venta, "
            f"{fecha_expr} "
            f"FROM {_quote_ident(inv_view)} i "
            f"JOIN {_quote_ident(prod_view)} p ON p.producto_id = i.producto_id "
            f"JOIN {_quote_ident(suc_view)} s ON s.sucursal_id = i.sucursal_id"
            f"{where_sql}{order_sql}"
        )

    def _build_where_clauses(
        self,
        prod_expr: str,
        pa_expr: str | None,
        suc_expr: str,
        medicamento: str,
        principio_activo: str | None,
        sucursal: str | None,
        *,
        suc_id_expr: str | None = None,
    ) -> list[str]:
        filters: list[str] = []
        med_clean = _escape_sql_like(medicamento)
        pa_clean = _escape_sql_like(principio_activo or "", wildcard_spaces=True)
        terms: list[str] = []
        if med_clean:
            terms.append(f"LOWER({prod_expr}) LIKE LOWER('%{med_clean}%')")
            if pa_expr and not pa_clean:
                terms.append(f"LOWER({pa_expr}) LIKE LOWER('%{med_clean}%')")
        if pa_clean and pa_clean.lower() != "no%aplica":
            terms.append(f"LOWER({prod_expr}) LIKE LOWER('%{pa_clean}%')")
            if pa_expr:
                terms.append(f"LOWER({pa_expr}) LIKE LOWER('%{pa_clean}%')")
        if terms:
            filters.append("(" + " OR ".join(dict.fromkeys(terms)) + ")")

        if sucursal and sucursal.strip():
            suc_id = _parse_sucursal_id(sucursal)
            if suc_id is not None and suc_id_expr:
                filters.append(f"{suc_id_expr} = {suc_id}")
            else:
                suc_clean = _escape_sql_like(sucursal)
                if suc_clean:
                    filters.append(f"LOWER({suc_expr}) LIKE LOWER('%{suc_clean}%')")
        return filters

    async def get_inventory(
        self,
        medicamento: str,
        principio_activo: str | None = None,
        sucursal: str | None = None,
    ) -> list[InventoryRecord]:
        """Consulta existencias reales en base-datos-mcp sin leer PostgreSQL directo."""
        schema = await self._discover_views()
        sql = self._build_inventory_sql(schema, medicamento, principio_activo, sucursal)
        res = await self._call_db_tool("consultar", {"sql": sql, "limite": 200})
        rows = parse_tool_rows(res)

        # Respaldo si el término llevaba acentos que no empataron con ILIKE en BD
        if not rows and strip_accents(medicamento) != medicamento:
            sql_ascii = self._build_inventory_sql(
                schema,
                strip_accents(medicamento),
                strip_accents(principio_activo) if principio_activo else None,
                strip_accents(sucursal) if sucursal else None,
            )
            res = await self._call_db_tool("consultar", {"sql": sql_ascii, "limite": 200})
            rows = parse_tool_rows(res)

        records: list[InventoryRecord] = []
        for row in rows:
            prod = str(row.get("producto") or row.get("nombre") or "").strip()
            suc = str(row.get("sucursal") or row.get("sucursal_nombre") or "").strip()
            if not prod or not suc:
                continue
            records.append(
                InventoryRecord(
                    producto=prod,
                    principio_activo=str(row.get("principio_activo") or "").strip(),
                    presentacion=str(row.get("presentacion") or "").strip(),
                    sucursal=suc,
                    existencias=_to_int(row.get("existencias") or row.get("stock")),
                    fecha=str(row["fecha"]) if row.get("fecha") else None,
                    requiere_receta=_to_optional_bool(row.get("requiere_receta")),
                    precio_venta=_to_optional_float(row.get("precio_venta")),
                )
            )
        return records

    async def fetch_catalog_sync(self) -> CatalogSyncPayload:
        """Recupera productos y enfermedades si hay vistas visibles para sincronizar Prolog."""
        schema = await self._discover_views()
        view_names: list[str] = schema["view_names"]
        view_cols: dict[str, set[str]] = schema["view_columns"]

        prod_view = self._find_view(self._settings.db_view_producto, view_names, view_cols, ("product", "catalog"))
        enf_view = self._find_view(self._settings.db_view_enfermedad, view_names, view_cols, ("enferm",))

        productos: list[dict[str, Any]] = []
        enfermedades: list[dict[str, Any]] = []

        if prod_view:
            res = await self._call_db_tool(
                "consultar",
                {"sql": f"SELECT * FROM {_quote_ident(prod_view)}", "limite": 200},
            )
            productos = parse_tool_rows(res)

        if enf_view:
            res = await self._call_db_tool(
                "consultar",
                {"sql": f"SELECT * FROM {_quote_ident(enf_view)}", "limite": 200},
            )
            enfermedades = parse_tool_rows(res)

        return CatalogSyncPayload(productos=productos, enfermedades=enfermedades)
