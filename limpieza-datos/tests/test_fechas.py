"""Pruebas unitarias para estandarizacion y validacion de fechas."""

from __future__ import annotations

from datetime import date

import pandas as pd

from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.fechas import estandarizar_fechas_tablas, parsear_valor_fecha


def test_parseo_formatos_diversos_y_deteccion_imposibles():
    ts1, corr1, rech1 = parsear_valor_fecha("15/03/2025", solo_fecha=True)
    assert ts1 == pd.Timestamp("2025-03-15") and corr1 is True and rech1 is False

    ts2, corr2, rech2 = parsear_valor_fecha("15 de marzo de 2025", solo_fecha=True)
    assert ts2 == pd.Timestamp("2025-03-15") and corr2 is True and rech2 is False

    ts3, corr3, rech3 = parsear_valor_fecha("2025-03-15", solo_fecha=True)
    assert ts3 == pd.Timestamp("2025-03-15") and corr3 is False and rech3 is False

    ts4, corr4, rech4 = parsear_valor_fecha("2025-03-15T14:30:00Z", solo_fecha=False)
    assert ts4 == pd.Timestamp("2025-03-15 14:30:00") and corr4 is True and rech4 is False

    # Fechas imposibles de calendario
    for invalida in ("2025-02-30", "31/04/2025", "2025-13-01", "no_es_fecha"):
        ts, _, rech = parsear_valor_fecha(invalida, solo_fecha=True)
        assert ts is None and rech is True


def test_estandariza_y_rechaza_fechas_imposibles_o_incoherentes(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["sucursal"].loc[0, "fecha_apertura"] = "15/01/2018"
    tablas["venta"] = pd.concat(
        [
            tablas["venta"],
            pd.DataFrame(
                [
                    {
                        "venta_id": 500,
                        "fecha": "12/01/2025 08:45:00",
                        "sucursal_id": 1,
                        "cliente_id": 1,
                        "total": 25.0,
                    },
                    {
                        "venta_id": 501,
                        "fecha": "2025-02-30 10:00:00",
                        "sucursal_id": 1,
                        "cliente_id": 1,
                        "total": 25.0,
                    },
                    {
                        "venta_id": 502,
                        "fecha": "2099-01-01 10:00:00",
                        "sucursal_id": 1,
                        "cliente_id": 1,
                        "total": 25.0,
                    },
                ]
            ),
        ],
        ignore_index=True,
    )
    # Fecha de entrega anterior a fecha de pedido
    tablas["abastecimiento"].loc[0, "fecha_entrega"] = "2024-12-20"
    # Fecha de nacimiento futura
    tablas["cliente"].loc[0, "fecha_nacimiento"] = "2035-05-01"
    # Promocion con fecha_fin anterior a fecha_inicio
    tablas["promocion"].loc[0, "fecha_fin"] = "2024-12-01"

    cfg = ConfiguracionLimpieza(fecha_maxima_nacimiento=date(2026, 12, 31))
    limpias, resumenes, _ = estandarizar_fechas_tablas(tablas, cfg)

    assert limpias["sucursal"].loc[0, "fecha_apertura"] == pd.Timestamp("2018-01-15")
    assert resumenes["sucursal"].fechas_corregidas_total == 1

    ids_venta = set(limpias["venta"]["venta_id"])
    assert 500 in ids_venta
    assert 501 not in ids_venta and 502 not in ids_venta
    assert resumenes["venta"].fechas_corregidas_total == 1
    assert resumenes["venta"].fechas_rechazadas_total == 2

    assert pd.isna(limpias["abastecimiento"].loc[0, "fecha_entrega"])
    assert resumenes["abastecimiento"].fechas_rechazadas_total == 1

    assert pd.isna(limpias["cliente"].loc[0, "fecha_nacimiento"])
    assert resumenes["cliente"].fechas_rechazadas_total == 1

    assert len(limpias["promocion"]) == 0
    assert resumenes["promocion"].fechas_rechazadas_total == 1
