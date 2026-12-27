from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from reglas_asociacion.cli import ejecutar_pipeline_reglas, main


def test_pipeline_csv_y_recorte_fecha_corte(tmp_path: Path) -> None:
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()

    pd.DataFrame(
        {
            "producto_id": [1, 2, 3],
            "nombre": ["Antigripal", "Pañuelos", "Vitamina C"],
            "presentacion": ["x10", "x100", "x10"],
            "categoria": ["antigripal", "cuidado personal", "vitaminas"],
            "principio_activo": ["p1", "no aplica", "acido ascorbico"],
            "precio_venta": [35.0, 14.0, 38.0],
            "costo": [16.0, 6.0, 17.0],
            "requiere_receta": ["f", "f", "f"],
        }
    ).to_csv(csv_dir / "producto.csv", index=False)

    pd.DataFrame({"sucursal_id": [1], "estado": ["abierta"]}).to_csv(
        csv_dir / "sucursal.csv", index=False
    )
    pd.DataFrame(
        {
            "producto_id": [1, 2, 3],
            "sucursal_id": [1, 1, 1],
            "fecha": ["2026-06-01", "2026-06-01", "2026-06-01"],
            "existencias": [10, 10, 10],
        }
    ).to_csv(csv_dir / "inventario.csv", index=False)

    ventas = []
    detalles = []
    vid = 1
    for i in range(40):
        fecha = "2026-06-15" if i < 20 else "2026-12-15"
        ventas.append({"venta_id": vid, "fecha": fecha})
        detalles.append({"venta_id": vid, "producto_id": 1, "cantidad": 1})
        detalles.append({"venta_id": vid, "producto_id": 2, "cantidad": 1})
        vid += 1
    for i in range(20):
        ventas.append({"venta_id": vid, "fecha": "2026-06-15"})
        detalles.append({"venta_id": vid, "producto_id": 3, "cantidad": 1})
        vid += 1

    pd.DataFrame(ventas).to_csv(csv_dir / "venta.csv", index=False)
    pd.DataFrame(detalles).to_csv(csv_dir / "detalle_venta.csv", index=False)

    salida = tmp_path / "out"
    rc = main(
        [
            "--csv-dir",
            str(csv_dir),
            "--fecha-corte",
            "2026-06-30",
            "--min-support",
            "0.1",
            "--min-confidence",
            "0.5",
            "--semanas-test",
            "1",
            "--salida",
            str(salida),
        ]
    )
    assert rc == 0

    metrics = json.loads((salida / "metrics.json").read_text(encoding="utf-8"))
    rules = json.loads((salida / "rules.json").read_text(encoding="utf-8"))
    # Las 20 ventas del 2026-12-15 deben quedar fuera por fecha_corte.
    assert metrics["total_transacciones"] == 40
    assert metrics["fecha_corte"] == "2026-06-30"
    assert len(rules["reglas"]) == 2


def test_ejecutar_pipeline_desde_sql_copy(tmp_path: Path) -> None:
    sql_file = tmp_path / "dump.sql"
    sql_file.write_text(
        "\n".join(
            [
                "COPY farmacia.producto (producto_id, nombre, principio_activo, presentacion, categoria, precio_venta, costo, requiere_receta) FROM stdin;",
                "1\tProd A\tpa1\tx1\tc1\t20.00\t10.00\tf",
                "2\tProd B\tpa2\tx2\tc2\t30.00\t12.00\tf",
                "3\tProd C\tpa3\tx3\tc3\t15.00\t5.00\tf",
                r"\.",
                "COPY farmacia.venta (venta_id, fecha, sucursal_id) FROM stdin;",
                "1\t2026-01-01 10:00:00\t1",
                "2\t2026-01-02 10:00:00\t1",
                "3\t2026-01-03 10:00:00\t1",
                "4\t2026-01-04 10:00:00\t1",
                r"\.",
                "COPY farmacia.detalle_venta (venta_id, producto_id, cantidad) FROM stdin;",
                "1\t1\t1",
                "1\t2\t1",
                "2\t1\t1",
                "2\t2\t1",
                "3\t3\t1",
                "4\t3\t1",
                r"\.",
            ]
        ),
        encoding="utf-8",
    )
    res = ejecutar_pipeline_reglas(
        sql_path=sql_file,
        min_support=0.25,
        min_confidence=0.5,
        semanas_test=1,
    )
    assert res["metrics"]["total_transacciones"] == 4
    assert res["metrics"]["total_reglas"] == 2
