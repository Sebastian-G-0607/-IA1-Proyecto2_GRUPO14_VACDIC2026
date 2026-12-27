"""Carga y normalización defensiva de tablas de farmacia (PostgreSQL, SQL COPY o CSV)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

TABLAS_REQUERIDAS = ("venta", "detalle_venta", "producto")
TABLAS_OPCIONALES = (
    "inventario",
    "sucursal",
    "promocion",
    "abastecimiento",
    "enfermedad",
    "producto_enfermedad",
)
TODAS_LAS_TABLAS = TABLAS_REQUERIDAS + TABLAS_OPCIONALES

_PATRON_ESQUEMA = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_PATRON_COPY = re.compile(
    r"^COPY\s+(?:(?P<esquema>[a-zA-Z_]\w*)\.)?(?P<tabla>[a-zA-Z_]\w*)\s*"
    r"\((?P<columnas>[^)]+)\)\s+FROM\s+stdin;\s*$",
    re.IGNORECASE,
)

_VALORES_TRUE = {"t", "true", "1", "si", "sí", "yes", "y", "verdadero"}
_VALORES_FALSE = {"f", "false", "0", "no", "n", "falso", ""}


def convertir_booleano(valor: Any, *, defecto: bool = False) -> bool:
    """Convierte valores heterogéneos (bool, int, 't'/'f', 'sí'/'no') a bool estricto."""
    if isinstance(valor, bool):
        return valor
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return defecto
    if isinstance(valor, (int, float)):
        return bool(int(valor))
    texto = str(valor).strip().lower()
    if texto in _VALORES_TRUE:
        return True
    if texto in _VALORES_FALSE:
        return False
    raise ValueError(f"Valor booleano no reconocido: {valor!r}")


def _validar_esquema(esquema: str) -> str:
    limpio = esquema.strip()
    if not _PATRON_ESQUEMA.fullmatch(limpio):
        raise ValueError(f"Nombre de esquema PostgreSQL inválido: {esquema!r}")
    return limpio


def _decodificar_campo_copy(campo: str) -> str | None:
    if campo == r"\N":
        return None
    if "\\" not in campo:
        return campo
    return (
        campo.replace(r"\t", "\t")
        .replace(r"\n", "\n")
        .replace(r"\r", "\r")
        .replace(r"\\", "\\")
    )


def cargar_tablas_sql_copy(
    ruta_sql: Path,
    esquema: str = "farmacia",
    tablas: tuple[str, ...] = TODAS_LAS_TABLAS,
) -> dict[str, pd.DataFrame]:
    """Parsea bloques COPY ... FROM stdin de un dump SQL de PostgreSQL (utf-8)."""
    ruta = Path(ruta_sql)
    if not ruta.is_file():
        raise FileNotFoundError(f"No se encontró el archivo SQL: {ruta}")

    esquema_val = _validar_esquema(esquema).lower()
    objetivo = {t.lower() for t in tablas}
    contenido = ruta.read_text(encoding="utf-8")
    lineas = contenido.splitlines()

    resultado: dict[str, pd.DataFrame] = {}
    i = 0
    total = len(lineas)
    while i < total:
        match = _PATRON_COPY.match(lineas[i].strip())
        if not match:
            i += 1
            continue

        esq_bloque = (match.group("esquema") or esquema_val).lower()
        nombre_tabla = match.group("tabla").lower()
        columnas = [c.strip().strip('"') for c in match.group("columnas").split(",")]
        i += 1

        filas: list[list[str | None]] = []
        while i < total and lineas[i] != r"\.":
            filas.append([_decodificar_campo_copy(c) for c in lineas[i].split("\t")])
            i += 1
        i += 1

        if esq_bloque == esquema_val and nombre_tabla in objetivo:
            resultado[nombre_tabla] = pd.DataFrame(filas, columns=columnas)

    return normalizar_tablas(resultado)


def cargar_tablas_csv(
    directorio: Path,
    tablas: tuple[str, ...] = TODAS_LAS_TABLAS,
) -> dict[str, pd.DataFrame]:
    """Carga tablas CSV UTF-8 desde un directorio (omite opcionales ausentes)."""
    carpeta = Path(directorio)
    if not carpeta.is_dir():
        raise FileNotFoundError(f"No se encontró el directorio CSV: {carpeta}")

    datos: dict[str, pd.DataFrame] = {}
    for tabla in tablas:
        archivo = carpeta / f"{tabla}.csv"
        if archivo.is_file():
            datos[tabla] = pd.read_csv(archivo, encoding="utf-8")

    return normalizar_tablas(datos)


def cargar_tablas_postgres(
    dsn: str,
    esquema: str = "farmacia",
    tablas: tuple[str, ...] = TODAS_LAS_TABLAS,
    fecha_corte: str | None = None,
    timeout_segundos: int = 15,
) -> dict[str, pd.DataFrame]:
    """Carga tablas desde PostgreSQL en transacción de solo lectura."""
    import psycopg
    from psycopg import sql

    if not dsn or not dsn.strip():
        raise ValueError("La cadena de conexión PostgreSQL (DSN) no puede estar vacía.")
    if timeout_segundos <= 0:
        raise ValueError("timeout_segundos debe ser mayor que 0.")

    esquema_val = _validar_esquema(esquema)
    datos: dict[str, pd.DataFrame] = {}

    with psycopg.connect(dsn, connect_timeout=timeout_segundos) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            for tabla in tablas:
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM information_schema.tables
                        WHERE table_schema = %s AND table_name = %s
                    )
                    """,
                    (esquema_val, tabla),
                )
                existe = bool(cur.fetchone()[0])
                if not existe:
                    if tabla in TABLAS_REQUERIDAS:
                        raise ValueError(
                            f"Tabla requerida no encontrada en PostgreSQL: {esquema_val}.{tabla}"
                        )
                    continue

                if tabla in TABLAS_OPCIONALES:
                    cur.execute(
                        "SELECT has_table_privilege(current_user, %s, 'SELECT')",
                        (f"{esquema_val}.{tabla}",),
                    )
                    if not bool(cur.fetchone()[0]):
                        continue

                if fecha_corte and tabla == "venta":
                    stmt = sql.SQL("SELECT * FROM {}.{} WHERE fecha::date <= %s").format(
                        sql.Identifier(esquema_val),
                        sql.Identifier(tabla),
                    )
                    cur.execute(stmt, (fecha_corte,))
                elif fecha_corte and tabla in ("inventario",):
                    stmt = sql.SQL("SELECT * FROM {}.{} WHERE fecha <= %s").format(
                        sql.Identifier(esquema_val),
                        sql.Identifier(tabla),
                    )
                    cur.execute(stmt, (fecha_corte,))
                elif fecha_corte and tabla == "abastecimiento":
                    stmt = sql.SQL("SELECT * FROM {}.{} WHERE fecha_pedido <= %s").format(
                        sql.Identifier(esquema_val),
                        sql.Identifier(tabla),
                    )
                    cur.execute(stmt, (fecha_corte,))
                else:
                    stmt = sql.SQL("SELECT * FROM {}.{}").format(
                        sql.Identifier(esquema_val),
                        sql.Identifier(tabla),
                    )
                    cur.execute(stmt)

                columnas = [desc.name for desc in cur.description]
                filas = cur.fetchall()
                datos[tabla] = pd.DataFrame(filas, columns=columnas)

    return normalizar_tablas(datos)


def normalizar_tablas(tablas: Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Valida columnas requeridas y normaliza tipos sin mutar los DataFrames de entrada."""
    faltantes = [t for t in TABLAS_REQUERIDAS if t not in tablas]
    if faltantes:
        raise ValueError(f"Faltan tablas requeridas: {', '.join(faltantes)}")

    out: dict[str, pd.DataFrame] = {}

    venta = tablas["venta"].copy()
    _exigir_columnas(venta, ("venta_id", "fecha"), "venta")
    venta["venta_id"] = pd.to_numeric(venta["venta_id"], errors="coerce")
    venta["fecha"] = pd.to_datetime(venta["fecha"], errors="coerce")
    venta = venta.dropna(subset=["venta_id", "fecha"]).copy()
    venta["venta_id"] = venta["venta_id"].astype("int64")
    if "sucursal_id" in venta.columns:
        venta["sucursal_id"] = pd.to_numeric(venta["sucursal_id"], errors="coerce")
    out["venta"] = venta.reset_index(drop=True)

    detalle = tablas["detalle_venta"].copy()
    _exigir_columnas(detalle, ("venta_id", "producto_id"), "detalle_venta")
    detalle["venta_id"] = pd.to_numeric(detalle["venta_id"], errors="coerce")
    detalle["producto_id"] = pd.to_numeric(detalle["producto_id"], errors="coerce")
    detalle = detalle.dropna(subset=["venta_id", "producto_id"]).copy()
    detalle["venta_id"] = detalle["venta_id"].astype("int64")
    detalle["producto_id"] = detalle["producto_id"].astype("int64")
    if "cantidad" in detalle.columns:
        detalle["cantidad"] = pd.to_numeric(detalle["cantidad"], errors="coerce").fillna(1).astype(int)
        detalle = detalle[detalle["cantidad"] > 0].copy()
    if "precio_unitario" in detalle.columns:
        detalle["precio_unitario"] = pd.to_numeric(detalle["precio_unitario"], errors="coerce").fillna(0.0)
    if "descuento" in detalle.columns:
        detalle["descuento"] = pd.to_numeric(detalle["descuento"], errors="coerce").fillna(0.0)
    out["detalle_venta"] = detalle.reset_index(drop=True)

    producto = tablas["producto"].copy()
    _exigir_columnas(producto, ("producto_id", "nombre"), "producto")
    producto["producto_id"] = pd.to_numeric(producto["producto_id"], errors="coerce")
    producto = producto.dropna(subset=["producto_id"]).copy()
    producto["producto_id"] = producto["producto_id"].astype("int64")
    producto["nombre"] = producto["nombre"].astype(str).str.strip()
    producto = producto[producto["nombre"] != ""].drop_duplicates(subset=["producto_id"], keep="first").copy()
    if "presentacion" in producto.columns:
        producto["presentacion"] = producto["presentacion"].where(producto["presentacion"].notna(), "").astype(str).str.strip()
    else:
        producto["presentacion"] = ""
    for col_txt in ("categoria", "principio_activo"):
        if col_txt in producto.columns:
            producto[col_txt] = producto[col_txt].where(producto[col_txt].notna(), "").astype(str).str.strip()
        else:
            producto[col_txt] = ""
    for col_num in ("precio_venta", "costo"):
        if col_num in producto.columns:
            producto[col_num] = pd.to_numeric(producto[col_num], errors="coerce").fillna(0.0).astype(float)
        else:
            producto[col_num] = 0.0
    if "requiere_receta" in producto.columns:
        producto["requiere_receta"] = producto["requiere_receta"].map(convertir_booleano).astype(bool)
    else:
        producto["requiere_receta"] = False
    out["producto"] = producto.reset_index(drop=True)

    if "sucursal" in tablas and not tablas["sucursal"].empty:
        sucursal = tablas["sucursal"].copy()
        sucursal["sucursal_id"] = pd.to_numeric(sucursal["sucursal_id"], errors="coerce")
        sucursal = sucursal.dropna(subset=["sucursal_id"]).copy()
        sucursal["sucursal_id"] = sucursal["sucursal_id"].astype("int64")
        if "estado" in sucursal.columns:
            sucursal["estado"] = sucursal["estado"].astype(str).str.strip().str.lower()
        else:
            sucursal["estado"] = "abierta"
        out["sucursal"] = sucursal.reset_index(drop=True)

    if "inventario" in tablas and not tablas["inventario"].empty:
        inv = tablas["inventario"].copy()
        inv["producto_id"] = pd.to_numeric(inv["producto_id"], errors="coerce")
        inv["sucursal_id"] = pd.to_numeric(inv["sucursal_id"], errors="coerce")
        inv["fecha"] = pd.to_datetime(inv["fecha"], errors="coerce")
        inv["existencias"] = pd.to_numeric(inv["existencias"], errors="coerce").fillna(0).astype(int)
        inv = inv.dropna(subset=["producto_id", "sucursal_id", "fecha"]).copy()
        inv["producto_id"] = inv["producto_id"].astype("int64")
        inv["sucursal_id"] = inv["sucursal_id"].astype("int64")
        out["inventario"] = inv.reset_index(drop=True)

    if "promocion" in tablas and not tablas["promocion"].empty:
        promo = tablas["promocion"].copy()
        for col in ("fecha_inicio", "fecha_fin"):
            if col in promo.columns:
                promo[col] = pd.to_datetime(promo[col], errors="coerce")
        if "producto_id" in promo.columns:
            promo["producto_id"] = pd.to_numeric(promo["producto_id"], errors="coerce")
        if "descuento_pct" in promo.columns:
            promo["descuento_pct"] = pd.to_numeric(promo["descuento_pct"], errors="coerce").fillna(0.0)
        out["promocion"] = promo.reset_index(drop=True)

    if "abastecimiento" in tablas and not tablas["abastecimiento"].empty:
        ab = tablas["abastecimiento"].copy()
        ab["producto_id"] = pd.to_numeric(ab["producto_id"], errors="coerce")
        if "fecha_pedido" in ab.columns:
            ab["fecha_pedido"] = pd.to_datetime(ab["fecha_pedido"], errors="coerce")
        if "estado" in ab.columns:
            ab["estado"] = ab["estado"].astype(str).str.strip().str.lower()
        ab = ab.dropna(subset=["producto_id"]).copy()
        ab["producto_id"] = ab["producto_id"].astype("int64")
        out["abastecimiento"] = ab.reset_index(drop=True)

    for extra in ("enfermedad", "producto_enfermedad"):
        if extra in tablas and not tablas[extra].empty:
            out[extra] = tablas[extra].copy().reset_index(drop=True)

    return out


def _exigir_columnas(df: pd.DataFrame, columnas: tuple[str, ...], tabla: str) -> None:
    faltantes = [c for c in columnas if c not in df.columns]
    if faltantes:
        raise ValueError(f"La tabla '{tabla}' no contiene columnas requeridas: {', '.join(faltantes)}")


def filtrar_hasta_fecha_corte(
    tablas: Mapping[str, pd.DataFrame],
    fecha_corte: str | date | None,
) -> tuple[dict[str, pd.DataFrame], str]:
    """Recorta las tablas temporales hasta fecha_corte (inclusive) para evitar fuga del futuro."""
    venta = tablas["venta"]
    if venta.empty:
        corte_ts = pd.Timestamp(fecha_corte) if fecha_corte else pd.Timestamp.today().normalize()
    elif fecha_corte is None or str(fecha_corte).strip() == "":
        corte_ts = pd.Timestamp(venta["fecha"].max()).normalize()
    else:
        corte_ts = pd.Timestamp(fecha_corte).normalize()

    corte_str = corte_ts.strftime("%Y-%m-%d")
    resultado: dict[str, pd.DataFrame] = {}

    venta_filtrada = venta[venta["fecha"].dt.normalize() <= corte_ts].copy().reset_index(drop=True)
    resultado["venta"] = venta_filtrada

    ids_validos = set(venta_filtrada["venta_id"].tolist())
    detalle = tablas["detalle_venta"]
    resultado["detalle_venta"] = detalle[detalle["venta_id"].isin(ids_validos)].copy().reset_index(drop=True)

    resultado["producto"] = tablas["producto"].copy().reset_index(drop=True)

    if "inventario" in tablas:
        inv = tablas["inventario"]
        resultado["inventario"] = inv[inv["fecha"].dt.normalize() <= corte_ts].copy().reset_index(drop=True)
    if "sucursal" in tablas:
        resultado["sucursal"] = tablas["sucursal"].copy().reset_index(drop=True)
    if "promocion" in tablas:
        promo = tablas["promocion"]
        if "fecha_inicio" in promo.columns:
            resultado["promocion"] = promo[promo["fecha_inicio"].dt.normalize() <= corte_ts].copy().reset_index(drop=True)
        else:
            resultado["promocion"] = promo.copy().reset_index(drop=True)
    if "abastecimiento" in tablas:
        ab = tablas["abastecimiento"]
        if "fecha_pedido" in ab.columns:
            resultado["abastecimiento"] = ab[ab["fecha_pedido"].dt.normalize() <= corte_ts].copy().reset_index(drop=True)
        else:
            resultado["abastecimiento"] = ab.copy().reset_index(drop=True)
    for extra in ("enfermedad", "producto_enfermedad"):
        if extra in tablas:
            resultado[extra] = tablas[extra].copy().reset_index(drop=True)

    return resultado, corte_str


def construir_catalogo_vivo(
    tablas: Mapping[str, pd.DataFrame],
    fecha_corte: str | date | None = None,
) -> list[dict[str, Any]]:
    """Replica el cálculo de existencias en sucursales abiertas de marketing-mcp."""
    productos = tablas["producto"]
    sucursales = tablas.get("sucursal")
    inventario = tablas.get("inventario")

    existencias_por_producto: dict[int, int] = {}
    tiene_inventario = inventario is not None and not inventario.empty

    if tiene_inventario:
        inv = inventario.copy()
        if fecha_corte:
            corte_ts = pd.Timestamp(fecha_corte).normalize()
            inv = inv[inv["fecha"].dt.normalize() <= corte_ts]
        inv_actual = (
            inv.sort_values("fecha")
            .drop_duplicates(subset=["producto_id", "sucursal_id"], keep="last")
        )
        if sucursales is not None and not sucursales.empty:
            abiertas = set(
                sucursales.loc[sucursales["estado"] == "abierta", "sucursal_id"].tolist()
            )
            inv_actual = inv_actual[inv_actual["sucursal_id"].isin(abiertas)]
        agrupado = inv_actual.groupby("producto_id")["existencias"].sum()
        existencias_por_producto = {int(pid): int(ex) for pid, ex in agrupado.items()}

    catalogo: list[dict[str, Any]] = []
    for row in productos.sort_values("producto_id").itertuples(index=False):
        pid = int(row.producto_id)
        precio = float(row.precio_venta)
        costo = float(row.costo)
        margen_abs = round(precio - costo, 2)
        margen_pct = round((precio - costo) / precio * 100.0, 2) if precio > 0 else 0.0
        stock = existencias_por_producto.get(pid, 0) if tiene_inventario else 0
        catalogo.append(
            {
                "producto_id": pid,
                "nombre": str(row.nombre),
                "presentacion": str(row.presentacion),
                "categoria": str(row.categoria),
                "principio_activo": str(row.principio_activo),
                "precio_venta": round(precio, 2),
                "costo": round(costo, 2),
                "margen_contribucion": margen_abs,
                "margen_pct": margen_pct,
                "requiere_receta": bool(row.requiere_receta),
                "existencias_abiertas": stock,
                "disponible": stock > 0,
            }
        )
    return catalogo
