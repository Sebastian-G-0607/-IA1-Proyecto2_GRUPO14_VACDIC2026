"""Definicion estructural del esquema de la base de datos de farmacia."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LlaveForanea:
    """Relacion de llave foranea entre una tabla hija y su tabla padre."""

    columna: str
    tabla_padre: str
    columna_padre: str
    permite_nulo: bool = False


@dataclass(frozen=True, slots=True)
class DefinicionTabla:
    """Metadatos de esquema, restricciones y tipos de una tabla de farmacia."""

    nombre: str
    columnas: tuple[str, ...]
    llave_primaria: tuple[str, ...]
    columnas_no_nulas: tuple[str, ...]
    columnas_enteras: tuple[str, ...] = ()
    columnas_decimales: tuple[str, ...] = ()
    columnas_booleanas: tuple[str, ...] = ()
    columnas_fecha: tuple[str, ...] = ()
    columnas_timestamp: tuple[str, ...] = ()
    columnas_texto: tuple[str, ...] = ()
    llaves_foraneas: tuple[LlaveForanea, ...] = ()
    claves_unicas: tuple[tuple[str, ...], ...] = ()
    valores_permitidos: tuple[tuple[str, tuple[str, ...]], ...] = ()


ORDEN_TOPOLOGICO_TABLAS: tuple[str, ...] = (
    "laboratorio",
    "sucursal",
    "cliente",
    "enfermedad",
    "reporte_epidemiologico",
    "producto",
    "producto_enfermedad",
    "usuario_app",
    "evento_sucursal",
    "promocion",
    "inventario",
    "abastecimiento",
    "venta",
    "detalle_venta",
)

TABLAS_ANALITICAS: tuple[str, ...] = tuple(
    tabla for tabla in ORDEN_TOPOLOGICO_TABLAS if tabla != "usuario_app"
)


DEFINICION_TABLAS: dict[str, DefinicionTabla] = {
    "laboratorio": DefinicionTabla(
        nombre="laboratorio",
        columnas=("laboratorio_id", "nombre", "tipo"),
        llave_primaria=("laboratorio_id",),
        columnas_no_nulas=("laboratorio_id", "nombre", "tipo"),
        columnas_enteras=("laboratorio_id",),
        columnas_texto=("nombre", "tipo"),
        claves_unicas=(("nombre",),),
        valores_permitidos=(("tipo", ("marca", "generico")),),
    ),
    "producto": DefinicionTabla(
        nombre="producto",
        columnas=(
            "producto_id",
            "nombre",
            "principio_activo",
            "laboratorio_id",
            "presentacion",
            "categoria",
            "precio_venta",
            "costo",
            "requiere_receta",
        ),
        llave_primaria=("producto_id",),
        columnas_no_nulas=(
            "producto_id",
            "nombre",
            "principio_activo",
            "laboratorio_id",
            "presentacion",
            "categoria",
            "precio_venta",
            "costo",
            "requiere_receta",
        ),
        columnas_enteras=("producto_id", "laboratorio_id"),
        columnas_decimales=("precio_venta", "costo"),
        columnas_booleanas=("requiere_receta",),
        columnas_texto=("nombre", "principio_activo", "presentacion", "categoria"),
        llaves_foraneas=(
            LlaveForanea("laboratorio_id", "laboratorio", "laboratorio_id", False),
        ),
        claves_unicas=(("nombre", "presentacion"),),
    ),
    "sucursal": DefinicionTabla(
        nombre="sucursal",
        columnas=("sucursal_id", "nombre", "region", "fecha_apertura", "estado"),
        llave_primaria=("sucursal_id",),
        columnas_no_nulas=("sucursal_id", "nombre", "region", "fecha_apertura", "estado"),
        columnas_enteras=("sucursal_id",),
        columnas_fecha=("fecha_apertura",),
        columnas_texto=("nombre", "region", "estado"),
        claves_unicas=(("nombre",),),
        valores_permitidos=(("estado", ("abierta", "cerrada")),),
    ),
    "inventario": DefinicionTabla(
        nombre="inventario",
        columnas=("inventario_id", "producto_id", "sucursal_id", "fecha", "existencias"),
        llave_primaria=("inventario_id",),
        columnas_no_nulas=(
            "inventario_id",
            "producto_id",
            "sucursal_id",
            "fecha",
            "existencias",
        ),
        columnas_enteras=("inventario_id", "producto_id", "sucursal_id", "existencias"),
        columnas_fecha=("fecha",),
        llaves_foraneas=(
            LlaveForanea("producto_id", "producto", "producto_id", False),
            LlaveForanea("sucursal_id", "sucursal", "sucursal_id", False),
        ),
        claves_unicas=(("producto_id", "sucursal_id", "fecha"),),
    ),
    "cliente": DefinicionTabla(
        nombre="cliente",
        columnas=(
            "cliente_id",
            "nombre",
            "genero",
            "fecha_nacimiento",
            "correo",
            "municipio",
            "afiliado_lealtad",
            "fecha_registro",
        ),
        llave_primaria=("cliente_id",),
        columnas_no_nulas=("cliente_id", "nombre", "afiliado_lealtad", "fecha_registro"),
        columnas_enteras=("cliente_id",),
        columnas_booleanas=("afiliado_lealtad",),
        columnas_fecha=("fecha_nacimiento", "fecha_registro"),
        columnas_texto=("nombre", "genero", "correo", "municipio"),
        claves_unicas=(("correo",),),
        valores_permitidos=(("genero", ("F", "M", "O")),),
    ),
    "venta": DefinicionTabla(
        nombre="venta",
        columnas=("venta_id", "fecha", "sucursal_id", "cliente_id", "total"),
        llave_primaria=("venta_id",),
        columnas_no_nulas=("venta_id", "fecha", "sucursal_id", "total"),
        columnas_enteras=("venta_id", "sucursal_id", "cliente_id"),
        columnas_decimales=("total",),
        columnas_timestamp=("fecha",),
        llaves_foraneas=(
            LlaveForanea("sucursal_id", "sucursal", "sucursal_id", False),
            LlaveForanea("cliente_id", "cliente", "cliente_id", True),
        ),
    ),
    "detalle_venta": DefinicionTabla(
        nombre="detalle_venta",
        columnas=(
            "detalle_id",
            "venta_id",
            "producto_id",
            "cantidad",
            "precio_unitario",
            "descuento",
        ),
        llave_primaria=("detalle_id",),
        columnas_no_nulas=(
            "detalle_id",
            "venta_id",
            "producto_id",
            "cantidad",
            "precio_unitario",
            "descuento",
        ),
        columnas_enteras=("detalle_id", "venta_id", "producto_id", "cantidad"),
        columnas_decimales=("precio_unitario", "descuento"),
        llaves_foraneas=(
            LlaveForanea("venta_id", "venta", "venta_id", False),
            LlaveForanea("producto_id", "producto", "producto_id", False),
        ),
    ),
    "evento_sucursal": DefinicionTabla(
        nombre="evento_sucursal",
        columnas=(
            "evento_id",
            "sucursal_id",
            "tipo",
            "fecha_inicio",
            "fecha_fin",
            "descripcion",
        ),
        llave_primaria=("evento_id",),
        columnas_no_nulas=("evento_id", "sucursal_id", "tipo", "fecha_inicio"),
        columnas_enteras=("evento_id", "sucursal_id"),
        columnas_fecha=("fecha_inicio", "fecha_fin"),
        columnas_texto=("tipo", "descripcion"),
        llaves_foraneas=(
            LlaveForanea("sucursal_id", "sucursal", "sucursal_id", False),
        ),
        valores_permitidos=(
            ("tipo", ("apertura", "cierre_temporal", "remodelacion", "cambio_horario")),
        ),
    ),
    "abastecimiento": DefinicionTabla(
        nombre="abastecimiento",
        columnas=(
            "abastecimiento_id",
            "laboratorio_id",
            "producto_id",
            "sucursal_id",
            "fecha_pedido",
            "fecha_entrega",
            "cantidad_pedida",
            "cantidad_entregada",
            "estado",
        ),
        llave_primaria=("abastecimiento_id",),
        columnas_no_nulas=(
            "abastecimiento_id",
            "laboratorio_id",
            "producto_id",
            "sucursal_id",
            "fecha_pedido",
            "cantidad_pedida",
            "cantidad_entregada",
            "estado",
        ),
        columnas_enteras=(
            "abastecimiento_id",
            "laboratorio_id",
            "producto_id",
            "sucursal_id",
            "cantidad_pedida",
            "cantidad_entregada",
        ),
        columnas_fecha=("fecha_pedido", "fecha_entrega"),
        columnas_texto=("estado",),
        llaves_foraneas=(
            LlaveForanea("laboratorio_id", "laboratorio", "laboratorio_id", False),
            LlaveForanea("producto_id", "producto", "producto_id", False),
            LlaveForanea("sucursal_id", "sucursal", "sucursal_id", False),
        ),
        valores_permitidos=(("estado", ("entregado", "parcial", "no_surtido")),),
    ),
    "promocion": DefinicionTabla(
        nombre="promocion",
        columnas=(
            "promocion_id",
            "nombre",
            "producto_id",
            "categoria",
            "sucursal_id",
            "fecha_inicio",
            "fecha_fin",
            "descuento_pct",
        ),
        llave_primaria=("promocion_id",),
        columnas_no_nulas=(
            "promocion_id",
            "nombre",
            "fecha_inicio",
            "fecha_fin",
            "descuento_pct",
        ),
        columnas_enteras=("promocion_id", "producto_id", "sucursal_id"),
        columnas_decimales=("descuento_pct",),
        columnas_fecha=("fecha_inicio", "fecha_fin"),
        columnas_texto=("nombre", "categoria"),
        llaves_foraneas=(
            LlaveForanea("producto_id", "producto", "producto_id", True),
            LlaveForanea("sucursal_id", "sucursal", "sucursal_id", True),
        ),
    ),
    "reporte_epidemiologico": DefinicionTabla(
        nombre="reporte_epidemiologico",
        columnas=("reporte_id", "region", "semana_inicio", "casos_ira"),
        llave_primaria=("reporte_id",),
        columnas_no_nulas=("reporte_id", "region", "semana_inicio", "casos_ira"),
        columnas_enteras=("reporte_id", "casos_ira"),
        columnas_fecha=("semana_inicio",),
        columnas_texto=("region",),
        claves_unicas=(("region", "semana_inicio"),),
    ),
    "enfermedad": DefinicionTabla(
        nombre="enfermedad",
        columnas=("enfermedad_id", "nombre", "origen", "sintomas", "gravedad"),
        llave_primaria=("enfermedad_id",),
        columnas_no_nulas=("enfermedad_id", "nombre", "origen", "sintomas", "gravedad"),
        columnas_enteras=("enfermedad_id",),
        columnas_texto=("nombre", "origen", "sintomas", "gravedad"),
        claves_unicas=(("nombre",),),
        valores_permitidos=(
            ("origen", ("comun", "ficticia")),
            ("gravedad", ("leve", "moderada", "grave")),
        ),
    ),
    "producto_enfermedad": DefinicionTabla(
        nombre="producto_enfermedad",
        columnas=("producto_id", "enfermedad_id"),
        llave_primaria=("producto_id", "enfermedad_id"),
        columnas_no_nulas=("producto_id", "enfermedad_id"),
        columnas_enteras=("producto_id", "enfermedad_id"),
        llaves_foraneas=(
            LlaveForanea("producto_id", "producto", "producto_id", False),
            LlaveForanea("enfermedad_id", "enfermedad", "enfermedad_id", False),
        ),
    ),
    "usuario_app": DefinicionTabla(
        nombre="usuario_app",
        columnas=(
            "usuario_id",
            "usuario",
            "hash_contrasena",
            "rol",
            "cliente_id",
            "sucursal_id",
        ),
        llave_primaria=("usuario_id",),
        columnas_no_nulas=("usuario_id", "usuario", "hash_contrasena", "rol"),
        columnas_enteras=("usuario_id", "cliente_id", "sucursal_id"),
        columnas_texto=("usuario", "hash_contrasena", "rol"),
        llaves_foraneas=(
            LlaveForanea("cliente_id", "cliente", "cliente_id", True),
            LlaveForanea("sucursal_id", "sucursal", "sucursal_id", True),
        ),
        claves_unicas=(("usuario",),),
        valores_permitidos=(("rol", ("cliente", "farmaceutico", "gerente")),),
    ),
}
