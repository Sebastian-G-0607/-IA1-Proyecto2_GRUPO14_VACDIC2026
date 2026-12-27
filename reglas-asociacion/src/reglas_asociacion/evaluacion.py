"""Evaluación temporal sin fuga de futuro frente a la línea base de más vendidos."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

import pandas as pd

from reglas_asociacion.canastas import construir_canastas
from reglas_asociacion.mineria import AlgoritmoMineria, minar_reglas


def _indexar_reglas_por_antecedente(reglas: list[dict[str, Any]]) -> dict[int, list[int]]:
    """Indexa consecuentes ordenados: reglas nivel 1 antes que nivel 2, luego lift/conf/sup."""
    ordenadas = sorted(
        reglas,
        key=lambda r: (
            0 if len(r["antecedents"]) == 1 else 1,
            -float(r["lift"]),
            -float(r["confidence"]),
            -float(r["support"]),
        ),
    )
    mapa: dict[int, list[int]] = defaultdict(list)
    for regla in ordenadas:
        for ant in regla["antecedents"]:
            aid = int(ant["producto_id"])
            for cons in regla["consequents"]:
                cid = int(cons["producto_id"])
                if cid != aid and cid not in mapa[aid]:
                    mapa[aid].append(cid)
    return mapa


def _calcular_metricas_estrategia(
    canastas_test: list[set[int]],
    ranking_reglas: dict[int, list[int]],
    populares: list[int],
    *,
    estrategia: str,
    k: int,
    permitidos: set[int] | None = None,
    catalogo_por_id: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    hits_por_k = {1: 0, 2: 0, 3: 0, k: 0}
    precision_sum = 0.0
    recall_sum = 0.0
    mrr_sum = 0.0
    total_consultas = 0
    consultas_cubiertas = 0
    hits_k_cubiertas = 0
    rx_recomendados = 0
    sin_stock_recomendados = 0

    for canasta in canastas_test:
        for semilla in sorted(canasta):
            objetivos = canasta - {semilla}
            if not objetivos:
                continue

            if estrategia == "baseline":
                recs = [p for p in populares if p != semilla and (permitidos is None or p in permitidos)][:k]
                tiene_regla = False
            elif estrategia == "reglas_puras":
                recs = [
                    p
                    for p in ranking_reglas.get(semilla, [])
                    if p != semilla and (permitidos is None or p in permitidos)
                ][:k]
                tiene_regla = bool(recs)
            else:
                recs = [
                    p
                    for p in ranking_reglas.get(semilla, [])
                    if p != semilla and (permitidos is None or p in permitidos)
                ][:k]
                tiene_regla = bool(recs)
                for p in populares:
                    if len(recs) >= k:
                        break
                    if p != semilla and p not in recs and (permitidos is None or p in permitidos):
                        recs.append(p)

            if catalogo_por_id is not None:
                for pid in recs:
                    item = catalogo_por_id.get(pid)
                    if item is None or bool(item.get("requiere_receta", True)):
                        rx_recomendados += 1
                    if (
                        item is None
                        or not bool(item.get("disponible", False))
                        or int(item.get("existencias_abiertas", 0)) <= 0
                    ):
                        sin_stock_recomendados += 1

            for corte_k in hits_por_k:
                if objetivos.intersection(recs[:corte_k]):
                    hits_por_k[corte_k] += 1

            aciertos_k = len(objetivos.intersection(recs[:k]))
            precision_sum += aciertos_k / float(k)
            recall_sum += aciertos_k / float(len(objetivos))

            for pos, rec in enumerate(recs[:k], start=1):
                if rec in objetivos:
                    mrr_sum += 1.0 / float(pos)
                    break

            total_consultas += 1
            if tiene_regla:
                consultas_cubiertas += 1
                if aciertos_k > 0:
                    hits_k_cubiertas += 1

    if total_consultas == 0:
        return {
            "total_consultas": 0,
            "hit_rate_at_1": 0.0,
            "hit_rate_at_2": 0.0,
            "hit_rate_at_3": 0.0,
            f"hit_rate_at_{k}": 0.0,
            f"precision_at_{k}": 0.0,
            f"recall_at_{k}": 0.0,
            f"mrr_at_{k}": 0.0,
            "cobertura_consultas": 0.0,
            "consultas_cubiertas": 0,
            f"hit_rate_at_{k}_en_cubiertas": 0.0,
            "productos_receta_recomendados": 0,
            "productos_sin_stock_recomendados": 0,
        }

    return {
        "total_consultas": total_consultas,
        "hit_rate_at_1": round(hits_por_k[1] / total_consultas, 4),
        "hit_rate_at_2": round(hits_por_k[2] / total_consultas, 4),
        "hit_rate_at_3": round(hits_por_k[3] / total_consultas, 4),
        f"hit_rate_at_{k}": round(hits_por_k[k] / total_consultas, 4),
        f"precision_at_{k}": round(precision_sum / total_consultas, 4),
        f"recall_at_{k}": round(recall_sum / total_consultas, 4),
        f"mrr_at_{k}": round(mrr_sum / total_consultas, 4),
        "cobertura_consultas": round(consultas_cubiertas / total_consultas, 4),
        "consultas_cubiertas": consultas_cubiertas,
        f"hit_rate_at_{k}_en_cubiertas": round(hits_k_cubiertas / consultas_cubiertas, 4)
        if consultas_cubiertas
        else 0.0,
        "productos_receta_recomendados": rx_recomendados,
        "productos_sin_stock_recomendados": sin_stock_recomendados,
    }


def _mejora_relativa_pct(valor: float, base: float) -> float | None:
    if base <= 0.0:
        return None
    return round((valor - base) / base * 100.0, 2)


def evaluar_temporal(
    venta: pd.DataFrame,
    detalle_venta: pd.DataFrame,
    producto: pd.DataFrame,
    catalogo_vivo: list[dict[str, Any]],
    *,
    algoritmo: AlgoritmoMineria = "fpgrowth",
    min_support: float = 0.01,
    min_confidence: float = 0.2,
    min_lift: float = 1.0,
    max_len: int | None = 3,
    semanas_test: int = 8,
    k: int = 5,
) -> dict[str, Any]:
    """Entrena con ventas pasadas y evalúa Hit@k, P@k, R@k y MRR@k sobre semanas recientes."""
    if semanas_test < 1:
        raise ValueError("semanas_test debe ser >= 1.")
    if k < 1:
        raise ValueError("k debe ser >= 1.")

    if venta.empty or detalle_venta.empty:
        return {
            "evaluado": False,
            "motivo": "No hay ventas suficientes para realizar validación temporal.",
        }

    fecha_max = pd.Timestamp(venta["fecha"].max()).normalize()
    fecha_split = fecha_max - timedelta(days=semanas_test * 7)

    venta_norm = venta["fecha"].dt.normalize()
    venta_train = venta[venta_norm <= fecha_split].copy()
    venta_test = venta[venta_norm > fecha_split].copy()

    if venta_train.empty or venta_test.empty:
        return {
            "evaluado": False,
            "motivo": (
                f"Partición temporal vacía con semanas_test={semanas_test} "
                f"(split={fecha_split.strftime('%Y-%m-%d')})."
            ),
        }

    # Verificación explícita de no fuga temporal.
    assert venta_train["fecha"].max().normalize() <= fecha_split < venta_test["fecha"].min().normalize()

    canastas_train_res = construir_canastas(venta_train, detalle_venta, producto, nivel="producto")
    mineria_train = minar_reglas(
        canastas_train_res.matriz,
        producto,
        algoritmo=algoritmo,
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
        max_len=max_len,
    )
    ranking_reglas = _indexar_reglas_por_antecedente(mineria_train.reglas)

    # Ranking de popularidad solo con datos de entrenamiento.
    conteo_items: Counter[int] = Counter()
    if not canastas_train_res.matriz.empty:
        sumas = canastas_train_res.matriz.sum(axis=0)
        for pid, total in sumas.items():
            conteo_items[int(pid)] = int(total)
    populares = [pid for pid, _ in sorted(conteo_items.items(), key=lambda kv: (-kv[1], kv[0]))]

    # Canastas de prueba (solo >= 2 productos distintos para medir co-ocurrencia).
    ids_test = set(venta_test["venta_id"].tolist())
    ids_prod_validos = set(producto["producto_id"].tolist())
    det_test = detalle_venta[
        detalle_venta["venta_id"].isin(ids_test) & detalle_venta["producto_id"].isin(ids_prod_validos)
    ]
    canastas_test_multilinea = [
        set(int(pid) for pid in grupo)
        for grupo in det_test.groupby("venta_id")["producto_id"].unique()
        if len(set(int(pid) for pid in grupo)) >= 2
    ]

    catalogo_por_id = {int(item["producto_id"]): item for item in catalogo_vivo}
    permitidos_cliente = {
        int(item["producto_id"])
        for item in catalogo_vivo
        if not bool(item["requiere_receta"])
        and bool(item["disponible"])
        and int(item["existencias_abiertas"]) > 0
    }

    base = _calcular_metricas_estrategia(
        canastas_test_multilinea, ranking_reglas, populares, estrategia="baseline", k=k
    )
    puras = _calcular_metricas_estrategia(
        canastas_test_multilinea, ranking_reglas, populares, estrategia="reglas_puras", k=k
    )
    hibrido = _calcular_metricas_estrategia(
        canastas_test_multilinea, ranking_reglas, populares, estrategia="hibrido", k=k
    )

    # Evaluación específica bajo política del rol cliente (0 receta, 0 agotados).
    base_cliente = _calcular_metricas_estrategia(
        canastas_test_multilinea,
        ranking_reglas,
        populares,
        estrategia="baseline",
        k=k,
        permitidos=permitidos_cliente,
        catalogo_por_id=catalogo_por_id,
    )
    hibrido_cliente = _calcular_metricas_estrategia(
        canastas_test_multilinea,
        ranking_reglas,
        populares,
        estrategia="hibrido",
        k=k,
        permitidos=permitidos_cliente,
        catalogo_por_id=catalogo_por_id,
    )

    clave_hit = f"hit_rate_at_{k}"
    clave_mrr = f"mrr_at_{k}"
    mejora_hit_k = _mejora_relativa_pct(hibrido[clave_hit], base[clave_hit])
    mejora_hit_1 = _mejora_relativa_pct(hibrido["hit_rate_at_1"], base["hit_rate_at_1"])
    mejora_mrr_k = _mejora_relativa_pct(hibrido[clave_mrr], base[clave_mrr])

    # Baseline medido sobre exactamente las consultas donde sí disparó alguna regla.
    canastas_cubiertas_queries: list[tuple[int, set[int]]] = []
    for canasta in canastas_test_multilinea:
        for semilla in sorted(canasta):
            if ranking_reglas.get(semilla):
                canastas_cubiertas_queries.append((semilla, canasta - {semilla}))

    base_en_cubiertas = 0.0
    if canastas_cubiertas_queries:
        hits_bc = sum(
            1
            for semilla, objetivos in canastas_cubiertas_queries
            if objetivos.intersection([p for p in populares if p != semilla][:k])
        )
        base_en_cubiertas = round(hits_bc / len(canastas_cubiertas_queries), 4)

    return {
        "evaluado": True,
        "semanas_test": semanas_test,
        "k": k,
        "fecha_corte_train": fecha_split.strftime("%Y-%m-%d"),
        "fecha_inicio_test": venta_test["fecha"].min().strftime("%Y-%m-%d"),
        "fecha_fin_test": venta_test["fecha"].max().strftime("%Y-%m-%d"),
        "transacciones_train": int(canastas_train_res.total_transacciones),
        "transacciones_test_total": int(venta_test["venta_id"].nunique()),
        "canastas_test_multilinea": len(canastas_test_multilinea),
        "reglas_entrenadas": len(mineria_train.reglas),
        "linea_base_mas_vendidos": base,
        "reglas_puras": puras,
        "recomendador_hibrido": hibrido,
        "comparacion_en_consultas_cubiertas": {
            "consultas_cubiertas": len(canastas_cubiertas_queries),
            f"hit_rate_at_{k}_baseline": base_en_cubiertas,
            f"hit_rate_at_{k}_reglas_puras": puras[f"hit_rate_at_{k}_en_cubiertas"],
            "mejora_relativa_pct": _mejora_relativa_pct(
                puras[f"hit_rate_at_{k}_en_cubiertas"], base_en_cubiertas
            ),
        },
        "comparacion_hibrido_vs_baseline": {
            f"delta_hit_rate_at_{k}_abs": round(hibrido[clave_hit] - base[clave_hit], 4),
            f"mejora_hit_rate_at_{k}_pct": mejora_hit_k,
            "mejora_hit_rate_at_1_pct": mejora_hit_1,
            f"mejora_mrr_at_{k}_pct": mejora_mrr_k,
            "supera_linea_base": bool(hibrido[clave_hit] > base[clave_hit]),
            "supera_20pct_en_hit_k": bool(
                mejora_hit_k >= 20.0 if mejora_hit_k is not None else hibrido[clave_hit] > 0.0
            ),
            "nota_techo_metrico": (
                f"Con solo {len(producto)} productos en catálogo y baseline Hit@{k}={base[clave_hit]:.4f}, "
                + (
                    f"el techo matemático es 1.0000 (+{_mejora_relativa_pct(1.0, base[clave_hit]):.1f}% máximo posible)."
                    if base[clave_hit] > 0.0
                    else "la línea base no acertó ninguna consulta."
                )
            ),
        },
        "validacion_seguridad_cliente": {
            "baseline_cliente": base_cliente,
            "hibrido_cliente": hibrido_cliente,
            "productos_receta_recomendados": hibrido_cliente["productos_receta_recomendados"],
            "productos_sin_stock_recomendados": hibrido_cliente["productos_sin_stock_recomendados"],
            "cumple_cero_inseguros": bool(
                hibrido_cliente["productos_receta_recomendados"] == 0
                and hibrido_cliente["productos_sin_stock_recomendados"] == 0
            ),
        },
    }
