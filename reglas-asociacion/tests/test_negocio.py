from __future__ import annotations

import pandas as pd
import pytest

from reglas_asociacion.negocio import (
    ADVERTENCIA_COMERCIAL_CLIENTE,
    analizar_asociacion_no_evidente,
    generar_propuestas_comerciales,
    recomendar_productos,
)


def _catalogo_prueba() -> list[dict]:
    return [
        {
            "producto_id": 1,
            "nombre": "Antigripal",
            "presentacion": "sobres x 10",
            "categoria": "antigripal",
            "principio_activo": "paracetamol + fenilefrina",
            "precio_venta": 35.0,
            "costo": 16.0,
            "margen_contribucion": 19.0,
            "margen_pct": 54.29,
            "requiere_receta": False,
            "existencias_abiertas": 50,
            "disponible": True,
        },
        {
            "producto_id": 2,
            "nombre": "Pañuelos desechables",
            "presentacion": "caja x 100",
            "categoria": "cuidado personal",
            "principio_activo": "no aplica",
            "precio_venta": 14.0,
            "costo": 6.0,
            "margen_contribucion": 8.0,
            "margen_pct": 57.14,
            "requiere_receta": False,
            "existencias_abiertas": 40,
            "disponible": True,
        },
        {
            "producto_id": 3,
            "nombre": "Amoxicilina",
            "presentacion": "cápsulas x 21",
            "categoria": "antibiótico",
            "principio_activo": "amoxicilina",
            "precio_venta": 55.0,
            "costo": 20.0,
            "margen_contribucion": 35.0,
            "margen_pct": 63.64,
            "requiere_receta": True,
            "existencias_abiertas": 30,
            "disponible": True,
        },
        {
            "producto_id": 4,
            "nombre": "Jarabe agotado",
            "presentacion": "frasco 120 ml",
            "categoria": "antigripal",
            "principio_activo": "dextrometorfano",
            "precio_venta": 45.0,
            "costo": 22.0,
            "margen_contribucion": 23.0,
            "margen_pct": 51.11,
            "requiere_receta": False,
            "existencias_abiertas": 0,
            "disponible": False,
        },
        {
            "producto_id": 5,
            "nombre": "Vitamina C",
            "presentacion": "x10",
            "categoria": "vitaminas",
            "principio_activo": "ácido ascórbico",
            "precio_venta": 38.0,
            "costo": 17.0,
            "margen_contribucion": 21.0,
            "margen_pct": 55.26,
            "requiere_receta": False,
            "existencias_abiertas": 60,
            "disponible": True,
        },
        {
            "producto_id": 6,
            "nombre": "Vibranium-C",
            "presentacion": "x10",
            "categoria": "vitaminas",
            "principio_activo": "ácido ascórbico + vibranio",
            "precio_venta": 45.0,
            "costo": 20.0,
            "margen_contribucion": 25.0,
            "margen_pct": 55.56,
            "requiere_receta": False,
            "existencias_abiertas": 60,
            "disponible": True,
        },
        {
            "producto_id": 7,
            "nombre": "Suero oral",
            "presentacion": "1 L",
            "categoria": "gastrointestinal",
            "principio_activo": "sales",
            "precio_venta": 9.0,
            "costo": 3.5,
            "margen_contribucion": 5.5,
            "margen_pct": 61.11,
            "requiere_receta": False,
            "existencias_abiertas": 50,
            "disponible": True,
        },
        {
            "producto_id": 8,
            "nombre": "Multiversina",
            "presentacion": "x12",
            "categoria": "gastrointestinal",
            "principio_activo": "dimenhidrinato",
            "precio_venta": 25.0,
            "costo": 9.0,
            "margen_contribucion": 16.0,
            "margen_pct": 64.0,
            "requiere_receta": False,
            "existencias_abiertas": 50,
            "disponible": True,
        },
    ]


def _reglas_prueba() -> list[dict]:
    return [
        {
            "antecedents": [{"producto_id": 1, "nombre": "Antigripal", "presentacion": "sobres x 10"}],
            "consequents": [{"producto_id": 3, "nombre": "Amoxicilina", "presentacion": "cápsulas x 21"}],
            "support": 0.05,
            "confidence": 0.5,
            "lift": 5.0,
        },
        {
            "antecedents": [{"producto_id": 1, "nombre": "Antigripal", "presentacion": "sobres x 10"}],
            "consequents": [{"producto_id": 4, "nombre": "Jarabe agotado", "presentacion": "frasco 120 ml"}],
            "support": 0.05,
            "confidence": 0.5,
            "lift": 4.5,
        },
        {
            "antecedents": [{"producto_id": 1, "nombre": "Antigripal", "presentacion": "sobres x 10"}],
            "consequents": [{"producto_id": 2, "nombre": "Pañuelos desechables", "presentacion": "caja x 100"}],
            "support": 0.12,
            "confidence": 0.6,
            "lift": 4.2,
        },
        {
            "antecedents": [{"producto_id": 6, "nombre": "Vibranium-C", "presentacion": "x10"}],
            "consequents": [{"producto_id": 5, "nombre": "Vitamina C", "presentacion": "x10"}],
            "support": 0.03,
            "confidence": 0.75,
            "lift": 6.8,
        },
        {
            "antecedents": [{"producto_id": 8, "nombre": "Multiversina", "presentacion": "x12"}],
            "consequents": [{"producto_id": 7, "nombre": "Suero oral", "presentacion": "1 L"}],
            "support": 0.03,
            "confidence": 0.76,
            "lift": 8.0,
        },
    ]


def test_recomendar_cliente_fail_closed() -> None:
    reglas = _reglas_prueba()
    with pytest.raises(ValueError, match="fail-closed"):
        recomendar_productos("Antigripal", reglas, None, rol="cliente")

    res = recomendar_productos("  antigrípal  ", reglas, _catalogo_prueba(), rol="cliente", n=5)
    assert res["advertencia"] == ADVERTENCIA_COMERCIAL_CLIENTE
    assert res["excluidos_por_politica_cliente"] == 2
    assert [r["nombre"] for r in res["recomendaciones"]] == ["Pañuelos desechables"]

    res_gerente = recomendar_productos("Antigripal", reglas, _catalogo_prueba(), rol="gerente", n=5)
    assert res_gerente["advertencia"] is None
    assert len(res_gerente["recomendaciones"]) == 3


def test_propuestas_comerciales_excluyen_rx_y_detectan_duplicidad() -> None:
    propuestas = generar_propuestas_comerciales(_reglas_prueba(), _catalogo_prueba(), min_propuestas=3)
    assert len(propuestas) == 3
    ids_incluidos = {p["producto_id"] for prop in propuestas for p in prop["productos"]}
    assert 3 not in ids_incluidos  # Amoxicilina (receta) excluida
    assert 4 not in ids_incluidos  # Jarabe agotado excluido

    dup = [p for p in propuestas if p["alerta_duplicidad_principio_activo"]]
    assert len(dup) == 1
    assert dup[0]["descuento_sugerido_pct"] == 0.0
    assert dup[0]["tipo"] == "reacomodo_con_alerta_farmaceutica"


def test_analisis_causal_detecta_duplicidad_y_descarta_promo() -> None:
    catalogo_df = pd.DataFrame(_catalogo_prueba())
    venta = pd.DataFrame(
        {
            "venta_id": list(range(1, 21)),
            "fecha": pd.date_range("2026-01-05", periods=20, freq="10D"),
        }
    )
    detalle = pd.DataFrame(
        {
            "venta_id": [vid for vid in range(1, 21) for _ in (0, 1)],
            "producto_id": [5 if i % 2 == 0 else 6 for i in range(40)],
        }
    )
    promo = pd.DataFrame(
        {
            "producto_id": [5],
            "categoria": [None],
            "fecha_inicio": pd.to_datetime(["2026-06-01"]),
            "fecha_fin": pd.to_datetime(["2026-06-21"]),
        }
    )
    ab = pd.DataFrame(
        {
            "producto_id": [1],
            "fecha_pedido": pd.to_datetime(["2026-03-13"]),
            "estado": ["no_surtido"],
        }
    )
    causal = analizar_asociacion_no_evidente(
        _reglas_prueba(),
        {
            "producto": catalogo_df,
            "venta": venta,
            "detalle_venta": detalle,
            "promocion": promo,
            "abastecimiento": ab,
        },
    )
    assert causal is not None
    assert causal["duplicidad_principio_activo"] == ["acido ascorbico"]
    assert causal["evidencia_promocion"]["explica_la_regla"] is False
    assert causal["evidencia_desabasto"]["pedidos_fallidos_relacionados"] == 0
