"""Fixtures sinteticos reutilizables para la suite de pruebas de limpieza."""

from __future__ import annotations

import pandas as pd
import pytest


@pytest.fixture
def tablas_limpias_base() -> dict[str, pd.DataFrame]:
    """Conjunto sintetico valido que respeta integramente el esquema farmacia."""
    return {
        "laboratorio": pd.DataFrame(
            [
                {"laboratorio_id": 1, "nombre": "BioSalud", "tipo": "marca"},
                {"laboratorio_id": 2, "nombre": "FarmaNorte", "tipo": "generico"},
                {"laboratorio_id": 3, "nombre": "MedCore", "tipo": "marca"},
            ]
        ),
        "sucursal": pd.DataFrame(
            [
                {
                    "sucursal_id": 1,
                    "nombre": "Centro",
                    "region": "Central",
                    "fecha_apertura": "2018-01-15",
                    "estado": "abierta",
                },
                {
                    "sucursal_id": 2,
                    "nombre": "Norte",
                    "region": "Norte",
                    "fecha_apertura": "2020-05-10",
                    "estado": "abierta",
                },
            ]
        ),
        "cliente": pd.DataFrame(
            [
                {
                    "cliente_id": 1,
                    "nombre": "Ana Morales",
                    "genero": "F",
                    "fecha_nacimiento": "1990-04-12",
                    "correo": "ana@ejemplo.org",
                    "municipio": "Ciudad",
                    "afiliado_lealtad": True,
                    "fecha_registro": "2024-02-01",
                },
                {
                    "cliente_id": 2,
                    "nombre": "Luis Castillo",
                    "genero": "M",
                    "fecha_nacimiento": None,
                    "correo": None,
                    "municipio": "Antigua",
                    "afiliado_lealtad": False,
                    "fecha_registro": "2024-03-10",
                },
            ]
        ),
        "producto": pd.DataFrame(
            [
                {
                    "producto_id": 1,
                    "nombre": "Aliviol",
                    "principio_activo": "paracetamol",
                    "laboratorio_id": 1,
                    "presentacion": "tabletas 500 mg x 20",
                    "categoria": "analgesico",
                    "precio_venta": 25.00,
                    "costo": 10.00,
                    "requiere_receta": False,
                },
                {
                    "producto_id": 2,
                    "nombre": "Respiran",
                    "principio_activo": "loratadina",
                    "laboratorio_id": 2,
                    "presentacion": "tabletas 10 mg x 10",
                    "categoria": "antialergico",
                    "precio_venta": 18.00,
                    "costo": 7.00,
                    "requiere_receta": False,
                },
                {
                    "producto_id": 3,
                    "nombre": "Gastronorm",
                    "principio_activo": "omeprazol",
                    "laboratorio_id": 3,
                    "presentacion": "capsulas 20 mg x 14",
                    "categoria": "gastrointestinal",
                    "precio_venta": 40.00,
                    "costo": 15.00,
                    "requiere_receta": True,
                },
            ]
        ),
        "inventario": pd.DataFrame(
            [
                {
                    "inventario_id": 1,
                    "producto_id": 1,
                    "sucursal_id": 1,
                    "fecha": "2025-01-06",
                    "existencias": 50,
                },
                {
                    "inventario_id": 2,
                    "producto_id": 1,
                    "sucursal_id": 1,
                    "fecha": "2025-01-13",
                    "existencias": 45,
                },
                {
                    "inventario_id": 3,
                    "producto_id": 2,
                    "sucursal_id": 2,
                    "fecha": "2025-01-06",
                    "existencias": 30,
                },
            ]
        ),
        "venta": pd.DataFrame(
            [
                {
                    "venta_id": 101,
                    "fecha": "2025-01-10 09:15:00",
                    "sucursal_id": 1,
                    "cliente_id": 1,
                    "total": 50.00,
                },
                {
                    "venta_id": 102,
                    "fecha": "2025-01-10 10:30:00",
                    "sucursal_id": 1,
                    "cliente_id": None,
                    "total": 18.00,
                },
                {
                    "venta_id": 103,
                    "fecha": "2025-01-11 14:00:00",
                    "sucursal_id": 2,
                    "cliente_id": 2,
                    "total": 36.00,
                },
            ]
        ),
        "detalle_venta": pd.DataFrame(
            [
                {
                    "detalle_id": 1001,
                    "venta_id": 101,
                    "producto_id": 1,
                    "cantidad": 2,
                    "precio_unitario": 25.00,
                    "descuento": 0.00,
                },
                {
                    "detalle_id": 1002,
                    "venta_id": 102,
                    "producto_id": 2,
                    "cantidad": 1,
                    "precio_unitario": 18.00,
                    "descuento": 0.00,
                },
                {
                    "detalle_id": 1003,
                    "venta_id": 103,
                    "producto_id": 3,
                    "cantidad": 1,
                    "precio_unitario": 40.00,
                    "descuento": 10.00,
                },
            ]
        ),
        "evento_sucursal": pd.DataFrame(
            [
                {
                    "evento_id": 1,
                    "sucursal_id": 1,
                    "tipo": "remodelacion",
                    "fecha_inicio": "2025-02-01",
                    "fecha_fin": "2025-02-05",
                    "descripcion": "Mantenimiento programado",
                }
            ]
        ),
        "abastecimiento": pd.DataFrame(
            [
                {
                    "abastecimiento_id": 1,
                    "laboratorio_id": 1,
                    "producto_id": 1,
                    "sucursal_id": 1,
                    "fecha_pedido": "2025-01-02",
                    "fecha_entrega": "2025-01-05",
                    "cantidad_pedida": 80,
                    "cantidad_entregada": 80,
                    "estado": "entregado",
                },
                {
                    "abastecimiento_id": 2,
                    "laboratorio_id": 2,
                    "producto_id": 2,
                    "sucursal_id": 2,
                    "fecha_pedido": "2025-01-02",
                    "fecha_entrega": None,
                    "cantidad_pedida": 60,
                    "cantidad_entregada": 0,
                    "estado": "no_surtido",
                },
            ]
        ),
        "promocion": pd.DataFrame(
            [
                {
                    "promocion_id": 1,
                    "nombre": "Descuento preventivo",
                    "producto_id": 3,
                    "categoria": None,
                    "sucursal_id": None,
                    "fecha_inicio": "2025-01-01",
                    "fecha_fin": "2025-01-31",
                    "descuento_pct": 10.00,
                }
            ]
        ),
        "reporte_epidemiologico": pd.DataFrame(
            [
                {
                    "reporte_id": 1,
                    "region": "Central",
                    "semana_inicio": "2025-01-06",
                    "casos_ira": 240,
                },
                {
                    "reporte_id": 2,
                    "region": "Central",
                    "semana_inicio": "2025-01-13",
                    "casos_ira": 265,
                },
            ]
        ),
        "enfermedad": pd.DataFrame(
            [
                {
                    "enfermedad_id": 1,
                    "nombre": "Cefalea",
                    "origen": "comun",
                    "sintomas": "dolor de cabeza",
                    "gravedad": "leve",
                }
            ]
        ),
        "producto_enfermedad": pd.DataFrame(
            [{"producto_id": 1, "enfermedad_id": 1}]
        ),
        "usuario_app": pd.DataFrame(
            [
                {
                    "usuario_id": 1,
                    "usuario": "gerente_prueba",
                    "hash_contrasena": "$2a$06$hashficticio1",
                    "rol": "gerente",
                    "cliente_id": None,
                    "sucursal_id": None,
                },
                {
                    "usuario_id": 2,
                    "usuario": "cliente_prueba",
                    "hash_contrasena": "$2a$06$hashficticio2",
                    "rol": "cliente",
                    "cliente_id": 1,
                    "sucursal_id": None,
                },
            ]
        ),
    }
