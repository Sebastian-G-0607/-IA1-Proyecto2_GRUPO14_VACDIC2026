"""Pruebas unitarias para normalizacion de nombres de laboratorios y productos."""

from __future__ import annotations

import pandas as pd

from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.normalizacion import normalizar_nombres_tablas


def test_normaliza_laboratorios_por_sufijos_tipografia_y_similitud(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    tablas["laboratorio"] = pd.DataFrame(
        [
            {"laboratorio_id": 1, "nombre": "BioSalud", "tipo": "marca"},
            {"laboratorio_id": 2, "nombre": "BIOSALUD S.A.", "tipo": "marca"},
            {"laboratorio_id": 3, "nombre": "Lab. BioSaludd", "tipo": "marca"},
            {"laboratorio_id": 4, "nombre": "FarmaNorte", "tipo": "generico"},
        ]
    )
    tablas["producto"] = pd.DataFrame(
        [
            {
                "producto_id": 1,
                "nombre": "Aliviol",
                "principio_activo": "paracetamol",
                "laboratorio_id": 2,
                "presentacion": "tabletas 500 mg x 20",
                "categoria": "analgesico",
                "precio_venta": 25.0,
                "costo": 10.0,
                "requiere_receta": False,
            },
            {
                "producto_id": 2,
                "nombre": "Respiran",
                "principio_activo": "loratadina",
                "laboratorio_id": 3,
                "presentacion": "tabletas 10 mg x 10",
                "categoria": "antialergico",
                "precio_venta": 18.0,
                "costo": 7.0,
                "requiere_receta": False,
            },
            {
                "producto_id": 3,
                "nombre": "Gastronorm",
                "principio_activo": "omeprazol",
                "laboratorio_id": 4,
                "presentacion": "capsulas 20 mg x 14",
                "categoria": "gastrointestinal",
                "precio_venta": 40.0,
                "costo": 15.0,
                "requiere_receta": True,
            },
        ]
    )

    limpias, resumenes, mapeos = normalizar_nombres_tablas(tablas)

    assert len(limpias["laboratorio"]) == 2
    assert set(limpias["laboratorio"]["nombre"]) == {"BioSalud", "FarmaNorte"}
    assert mapeos["laboratorio"] == {2: 1, 3: 1}
    assert list(limpias["producto"]["laboratorio_id"]) == [1, 1, 4]
    assert resumenes["laboratorio"].nombres_homologados == 2
    assert resumenes["laboratorio"].entidades_fusionadas == 2


def test_normaliza_productos_sin_fusionar_distintos_o_de_otro_laboratorio(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    tablas["producto"] = pd.DataFrame(
        [
            {
                "producto_id": 1,
                "nombre": "Acetaminofén",
                "principio_activo": "paracetamol",
                "laboratorio_id": 1,
                "presentacion": "tabletas 500 mg x 20",
                "categoria": "analgesico",
                "precio_venta": 12.0,
                "costo": 5.0,
                "requiere_receta": False,
            },
            # Variante sin tilde y con presentacion sin espacios: debe fusionarse
            {
                "producto_id": 2,
                "nombre": "ACETAMINOFEN",
                "principio_activo": "paracetamol",
                "laboratorio_id": 1,
                "presentacion": "tabletas 500mg x20",
                "categoria": "analgesico",
                "precio_venta": 12.0,
                "costo": 5.0,
                "requiere_receta": False,
            },
            # Error tipografico leve en el mismo laboratorio y presentacion: debe fusionarse
            {
                "producto_id": 3,
                "nombre": "Acetaminofenn",
                "principio_activo": "paracetamol",
                "laboratorio_id": 1,
                "presentacion": "tabletas 500 mg x 20",
                "categoria": "analgesico",
                "precio_venta": 12.0,
                "costo": 5.0,
                "requiere_receta": False,
            },
            # Mismo principio activo pero marca y laboratorio distintos: NO debe fusionarse
            {
                "producto_id": 4,
                "nombre": "Dolorina",
                "principio_activo": "paracetamol",
                "laboratorio_id": 2,
                "presentacion": "tabletas 500 mg x 20",
                "categoria": "analgesico",
                "precio_venta": 28.0,
                "costo": 12.0,
                "requiere_receta": False,
            },
            # Mismo nombre pero presentacion distinta: NO debe fusionarse
            {
                "producto_id": 5,
                "nombre": "Acetaminofén",
                "principio_activo": "paracetamol",
                "laboratorio_id": 1,
                "presentacion": "jarabe 120 ml",
                "categoria": "analgesico",
                "precio_venta": 30.0,
                "costo": 14.0,
                "requiere_receta": False,
            },
        ]
    )
    tablas["detalle_venta"] = pd.DataFrame(
        [
            {"detalle_id": 1, "venta_id": 101, "producto_id": 2, "cantidad": 1, "precio_unitario": 12.0, "descuento": 0.0},
            {"detalle_id": 2, "venta_id": 102, "producto_id": 3, "cantidad": 2, "precio_unitario": 12.0, "descuento": 0.0},
            {"detalle_id": 3, "venta_id": 103, "producto_id": 4, "cantidad": 1, "precio_unitario": 28.0, "descuento": 0.0},
        ]
    )

    limpias, resumenes, mapeos = normalizar_nombres_tablas(tablas)

    assert len(limpias["producto"]) == 3
    assert set(limpias["producto"]["producto_id"]) == {1, 4, 5}
    assert mapeos["producto"] == {2: 1, 3: 1}
    assert list(limpias["detalle_venta"]["producto_id"]) == [1, 1, 4]
    assert resumenes["producto"].nombres_homologados == 2


def test_equivalencias_explicitas_de_configuracion(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["laboratorio"].loc[0, "nombre"] = "BS Pharma"
    cfg = ConfiguracionLimpieza(
        equivalencias_laboratorios={"BS Pharma": "BioSalud"},
        equivalencias_productos={"Aliviol": "Aliviol Forte"},
    )

    limpias, resumenes, _ = normalizar_nombres_tablas(tablas, cfg)

    assert limpias["laboratorio"].loc[0, "nombre"] == "BioSalud"
    assert limpias["producto"].loc[0, "nombre"] == "Aliviol Forte"
    assert resumenes["laboratorio"].mapeo_nombres["BS Pharma"] == "BioSalud"
    assert resumenes["producto"].mapeo_nombres["Aliviol"] == "Aliviol Forte"


def test_normalizacion_encadenada_laboratorio_y_producto_remapea_detalles(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["laboratorio"] = pd.DataFrame(
        [
            {"laboratorio_id": 1, "nombre": "BioSalud", "tipo": "marca"},
            {"laboratorio_id": 2, "nombre": "BIOSALUD S.A.", "tipo": "marca"},
        ]
    )
    tablas["producto"] = pd.DataFrame(
        [
            {
                "producto_id": 1,
                "nombre": "Aliviol",
                "principio_activo": "paracetamol",
                "laboratorio_id": 1,
                "presentacion": "tabletas 500 mg x 20",
                "categoria": "analgesico",
                "precio_venta": 25.0,
                "costo": 10.0,
                "requiere_receta": False,
            },
            {
                "producto_id": 2,
                "nombre": "Alivioll",
                "principio_activo": "paracetamol",
                "laboratorio_id": 2,
                "presentacion": "tabletas 500mg x20",
                "categoria": "analgesico",
                "precio_venta": 25.0,
                "costo": 10.0,
                "requiere_receta": False,
            },
        ]
    )
    tablas["detalle_venta"] = pd.DataFrame(
        [
            {"detalle_id": 1, "venta_id": 101, "producto_id": 2, "cantidad": 2, "precio_unitario": 25.0, "descuento": 0.0}
        ]
    )

    limpias, _, mapeos = normalizar_nombres_tablas(tablas)

    assert len(limpias["laboratorio"]) == 1
    assert len(limpias["producto"]) == 1
    assert mapeos["laboratorio"] == {2: 1}
    assert mapeos["producto"] == {2: 1}
    assert int(limpias["detalle_venta"].loc[0, "producto_id"]) == 1


def test_no_fusiona_productos_similares_con_calificador_o_principio_activo_distinto(
    tablas_limpias_base,
):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["producto"] = pd.DataFrame(
        [
            {
                "producto_id": 1,
                "nombre": "Vitamina A",
                "principio_activo": "retinol",
                "laboratorio_id": 1,
                "presentacion": "capsulas x 30",
                "categoria": "vitaminas",
                "precio_venta": 35.0,
                "costo": 15.0,
                "requiere_receta": False,
            },
            {
                "producto_id": 2,
                "nombre": "Vitamina C",
                "principio_activo": "acido ascorbico",
                "laboratorio_id": 1,
                "presentacion": "capsulas x 30",
                "categoria": "vitaminas",
                "precio_venta": 38.0,
                "costo": 16.0,
                "requiere_receta": False,
            },
            {
                "producto_id": 3,
                "nombre": "Complejo B1",
                "principio_activo": "tiamina",
                "laboratorio_id": 1,
                "presentacion": "tabletas x 20",
                "categoria": "vitaminas",
                "precio_venta": 40.0,
                "costo": 18.0,
                "requiere_receta": False,
            },
            {
                "producto_id": 4,
                "nombre": "Complejo B6",
                "principio_activo": "piridoxina",
                "laboratorio_id": 1,
                "presentacion": "tabletas x 20",
                "categoria": "vitaminas",
                "precio_venta": 42.0,
                "costo": 19.0,
                "requiere_receta": False,
            },
        ]
    )

    limpias, resumenes, mapeos = normalizar_nombres_tablas(tablas)

    assert len(limpias["producto"]) == 4
    assert "producto" not in mapeos
    assert resumenes["producto"].entidades_fusionadas == 0
