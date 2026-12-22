"""Pruebas unitarias para eliminacion de duplicados exactos y deteccion de duplicados logicos."""

from __future__ import annotations

import pandas as pd

from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.duplicados import eliminar_duplicados_tablas


def test_elimina_duplicados_exactos_y_conflictos_pk(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    # Fila exactamente duplicada en inventario
    tablas["inventario"] = pd.concat(
        [tablas["inventario"], tablas["inventario"].iloc[[0]]], ignore_index=True
    )
    # Conflicto de PK en cliente donde una fila tiene mas nulos
    fila_incompleta = tablas["cliente"].iloc[[0]].copy()
    fila_incompleta["municipio"] = None
    tablas["cliente"] = pd.concat([fila_incompleta, tablas["cliente"]], ignore_index=True)

    limpias, resumenes, _, _ = eliminar_duplicados_tablas(tablas)

    assert len(limpias["inventario"]) == 3
    assert resumenes["inventario"].duplicados_exactos_eliminados == 1
    assert len(limpias["cliente"]) == 2
    assert limpias["cliente"].loc[limpias["cliente"]["cliente_id"] == 1, "municipio"].iloc[0] == "Ciudad"
    assert resumenes["cliente"].duplicados_logicos_eliminados == 1


def test_duplicados_logicos_en_venta_conserva_transacciones_legitimas(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    tablas["venta"] = pd.DataFrame(
        [
            # Venta original de cliente 1
            {"venta_id": 201, "fecha": "2025-03-01 10:00:00", "sucursal_id": 1, "cliente_id": 1, "total": 25.0},
            # Duplicado logico: mismo cliente, misma sucursal, misma canasta, 20 seg despues
            {"venta_id": 202, "fecha": "2025-03-01 10:00:20", "sucursal_id": 1, "cliente_id": 1, "total": 25.0},
            # Legitima: mismo cliente y mismo total, pero diferente producto (otra canasta)
            {"venta_id": 203, "fecha": "2025-03-01 10:00:45", "sucursal_id": 1, "cliente_id": 1, "total": 25.0},
            # Legitima: mismo cliente y misma canasta, pero horas despues
            {"venta_id": 204, "fecha": "2025-03-01 15:00:00", "sucursal_id": 1, "cliente_id": 1, "total": 25.0},
            # Venta anonima original
            {"venta_id": 205, "fecha": "2025-03-01 11:00:00", "sucursal_id": 1, "cliente_id": None, "total": 18.0},
            # Duplicado logico anonimo: 2 seg despues y misma canasta exacta
            {"venta_id": 206, "fecha": "2025-03-01 11:00:02", "sucursal_id": 1, "cliente_id": None, "total": 18.0},
            # Legitima anonima: otro comprador de mostrador 45 seg despues
            {"venta_id": 207, "fecha": "2025-03-01 11:00:45", "sucursal_id": 1, "cliente_id": None, "total": 18.0},
        ]
    )
    tablas["detalle_venta"] = pd.DataFrame(
        [
            {"detalle_id": 1, "venta_id": 201, "producto_id": 1, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0},
            {"detalle_id": 2, "venta_id": 202, "producto_id": 1, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0},
            {"detalle_id": 3, "venta_id": 203, "producto_id": 2, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0},
            {"detalle_id": 4, "venta_id": 204, "producto_id": 1, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0},
            {"detalle_id": 5, "venta_id": 205, "producto_id": 2, "cantidad": 1, "precio_unitario": 18.0, "descuento": 0.0},
            {"detalle_id": 6, "venta_id": 206, "producto_id": 2, "cantidad": 1, "precio_unitario": 18.0, "descuento": 0.0},
            {"detalle_id": 7, "venta_id": 207, "producto_id": 2, "cantidad": 1, "precio_unitario": 18.0, "descuento": 0.0},
        ]
    )

    limpias, resumenes, logicos, _ = eliminar_duplicados_tablas(tablas)

    ids_restantes = set(limpias["venta"]["venta_id"])
    assert ids_restantes == {201, 203, 204, 205, 207}
    assert set(limpias["detalle_venta"]["venta_id"]) == {201, 203, 204, 205, 207}
    assert resumenes["venta"].duplicados_logicos_detectados == 2
    assert resumenes["venta"].duplicados_logicos_eliminados == 2
    assert set(logicos["venta"]["venta_id_duplicada"]) == {202, 206}


def test_duplicados_logicos_en_venta_modo_solo_deteccion(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["venta"] = pd.DataFrame(
        [
            {"venta_id": 301, "fecha": "2025-03-01 10:00:00", "sucursal_id": 1, "cliente_id": 1, "total": 25.0},
            {"venta_id": 302, "fecha": "2025-03-01 10:00:10", "sucursal_id": 1, "cliente_id": 1, "total": 25.0},
        ]
    )
    tablas["detalle_venta"] = pd.DataFrame(
        [
            {"detalle_id": 1, "venta_id": 301, "producto_id": 1, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0},
            {"detalle_id": 2, "venta_id": 302, "producto_id": 1, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0},
        ]
    )
    cfg = ConfiguracionLimpieza(eliminar_duplicados_logicos_venta=False)
    limpias, resumenes, logicos, _ = eliminar_duplicados_tablas(tablas, cfg)

    assert len(limpias["venta"]) == 2
    assert resumenes["venta"].duplicados_logicos_detectados == 1
    assert resumenes["venta"].duplicados_logicos_eliminados == 0
    assert len(logicos["venta"]) == 1


def test_duplicados_cliente_por_correo_remapean_ventas(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["cliente"] = pd.concat(
        [
            tablas["cliente"],
            pd.DataFrame(
                [
                    {
                        "cliente_id": 50,
                        "nombre": "Ana Morales Dup",
                        "genero": "F",
                        "fecha_nacimiento": "1990-04-12",
                        "correo": "ANA@EJEMPLO.ORG",
                        "municipio": "Ciudad",
                        "afiliado_lealtad": True,
                        "fecha_registro": "2024-02-01",
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    tablas["venta"].loc[0, "cliente_id"] = 50

    limpias, resumenes, _, mapeos = eliminar_duplicados_tablas(tablas)

    assert len(limpias["cliente"]) == 2
    assert mapeos["cliente"] == {50: 1}
    assert int(limpias["venta"].loc[0, "cliente_id"]) == 1
    assert resumenes["cliente"].duplicados_logicos_eliminados == 1


def test_ventas_anonimas_sin_detalle_en_segundos_distintos_se_conservan():
    tablas = {
        "venta": pd.DataFrame(
            [
                {"venta_id": 1, "fecha": "2025-03-01 10:00:00", "sucursal_id": 1, "cliente_id": None, "total": 10.0},
                {"venta_id": 2, "fecha": "2025-03-01 10:00:03", "sucursal_id": 1, "cliente_id": None, "total": 10.0},
                {"venta_id": 3, "fecha": "2025-03-01 10:00:03", "sucursal_id": 1, "cliente_id": None, "total": 10.0},
            ]
        )
    }

    limpias, resumenes, _, _ = eliminar_duplicados_tablas(tablas)

    # Venta 1 y 2 son en segundos distintos sin detalle -> legitimas; venta 3 en el mismo instante exacto -> duplicada
    assert list(limpias["venta"]["venta_id"]) == [1, 2]
    assert resumenes["venta"].duplicados_logicos_eliminados == 1
