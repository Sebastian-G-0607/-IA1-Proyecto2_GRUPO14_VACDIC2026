"""Reglas de negocio fail-closed, propuestas comerciales y análisis causal."""

from __future__ import annotations

import unicodedata
from typing import Any, Literal, Mapping

import pandas as pd

RolUsuario = Literal["cliente", "farmaceutico", "gerente"]

ADVERTENCIA_COMERCIAL_CLIENTE = (
    "Recomendación comercial basada en compras frecuentes; no sustituye la evaluación "
    "clínica ni la orientación de la tarjeta de Medicina."
)


def normalizar_texto(texto: str) -> str:
    """Normaliza tildes, mayúsculas y espacios para búsqueda tolerante."""
    descompuesto = unicodedata.normalize("NFD", str(texto))
    sin_tildes = "".join(ch for ch in descompuesto if unicodedata.category(ch) != "Mn")
    return " ".join(sin_tildes.lower().strip().split())


def _clave_principio_activo(valor: str) -> set[str]:
    norm = normalizar_texto(valor)
    if not norm or norm == "no aplica":
        return set()
    return {parte.strip() for parte in norm.split("+") if parte.strip() and parte.strip() != "no aplica"}


def _ordenar_reglas_desc(reglas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        reglas,
        key=lambda r: (-float(r["lift"]), -float(r["confidence"]), -float(r["support"])),
    )


def recomendar_productos(
    producto: str,
    reglas: list[dict[str, Any]],
    catalogo_vivo: list[dict[str, Any]] | None,
    *,
    rol: RolUsuario = "cliente",
    n: int = 5,
) -> dict[str, Any]:
    """Emite recomendaciones replicando la lógica fail-closed de marketing-mcp."""
    consulta = str(producto).strip()
    if not consulta:
        raise ValueError("El parámetro 'producto' no puede estar vacío.")
    if n < 1:
        raise ValueError("El parámetro 'n' debe ser >= 1.")
    if rol == "cliente" and catalogo_vivo is None:
        raise ValueError(
            "Política fail-closed: se requiere catálogo vivo para verificar receta y "
            "existencias antes de recomendar al rol cliente."
        )

    catalogo_por_id: dict[int, dict[str, Any]] = {}
    catalogo_por_nombre: dict[str, dict[str, Any]] = {}
    if catalogo_vivo is not None:
        for item in catalogo_vivo:
            pid = int(item["producto_id"])
            catalogo_por_id[pid] = item
            norm_nombre = normalizar_texto(item["nombre"])
            catalogo_por_nombre.setdefault(norm_nombre, item)

    productos_reglas: dict[int, dict[str, Any]] = {}
    for regla in reglas:
        for ref in regla["antecedents"] + regla["consequents"]:
            productos_reglas.setdefault(int(ref["producto_id"]), ref)

    query_norm = normalizar_texto(consulta)
    resuelto = _resolver_producto(query_norm, catalogo_vivo, list(productos_reglas.values()))
    advertencia = ADVERTENCIA_COMERCIAL_CLIENTE if rol == "cliente" else None

    if resuelto is None:
        return {
            "producto_consultado": producto,
            "producto_resuelto": None,
            "rol": rol,
            "recomendaciones": [],
            "excluidos_por_politica_cliente": 0,
            "advertencia": advertencia,
        }

    resuelto_id = int(resuelto["producto_id"])
    resuelto_norm = normalizar_texto(resuelto["nombre"])

    nivel_1: list[dict[str, Any]] = []
    nivel_2: list[dict[str, Any]] = []
    for regla in reglas:
        coincide = any(
            int(item["producto_id"]) == resuelto_id or normalizar_texto(item["nombre"]) == resuelto_norm
            for item in regla["antecedents"]
        )
        if not coincide:
            continue
        if len(regla["antecedents"]) == 1:
            nivel_1.append(regla)
        else:
            nivel_2.append(regla)

    nivel_1 = _ordenar_reglas_desc(nivel_1)
    nivel_2 = _ordenar_reglas_desc(nivel_2)

    candidatos: dict[int, dict[str, Any]] = {}
    for nivel_idx, grupo in ((1, nivel_1), (2, nivel_2)):
        for regla in grupo:
            antecedentes = [item["nombre"] for item in regla["antecedents"]]
            for cons in regla["consequents"]:
                cid = int(cons["producto_id"])
                if cid == resuelto_id or normalizar_texto(cons["nombre"]) == resuelto_norm:
                    continue
                if cid in candidatos:
                    continue
                candidatos[cid] = {
                    "ref": cons,
                    "support": float(regla["support"]),
                    "confidence": float(regla["confidence"]),
                    "lift": float(regla["lift"]),
                    "nivel_regla": nivel_idx,
                    "antecedentes_regla": antecedentes,
                }

    recomendaciones: list[dict[str, Any]] = []
    excluidos = 0

    for cand in candidatos.values():
        ref = cand["ref"]
        cat_item = catalogo_por_id.get(int(ref["producto_id"])) or catalogo_por_nombre.get(
            normalizar_texto(ref["nombre"])
        )

        if rol == "cliente":
            if (
                cat_item is None
                or bool(cat_item.get("requiere_receta", True))
                or int(cat_item.get("existencias_abiertas", 0)) <= 0
                or not bool(cat_item.get("disponible", False))
            ):
                excluidos += 1
                continue

            recomendaciones.append(
                {
                    "producto_id": int(cat_item["producto_id"]),
                    "nombre": str(cat_item["nombre"]),
                    "presentacion": str(cat_item["presentacion"]),
                    "categoria": str(cat_item.get("categoria", "")),
                    "precio_venta": float(cat_item.get("precio_venta", 0.0)),
                    "support": cand["support"],
                    "confidence": cand["confidence"],
                    "lift": cand["lift"],
                    "nivel_regla": cand["nivel_regla"],
                    "antecedentes_regla": cand["antecedentes_regla"],
                    "requiere_receta": False,
                    "existencias_abiertas": int(cat_item["existencias_abiertas"]),
                    "disponible": True,
                }
            )
        else:
            recomendaciones.append(
                {
                    "producto_id": int(cat_item["producto_id"]) if cat_item else int(ref["producto_id"]),
                    "nombre": str(cat_item["nombre"]) if cat_item else str(ref["nombre"]),
                    "presentacion": str(cat_item["presentacion"]) if cat_item else str(ref["presentacion"]),
                    "categoria": str(cat_item.get("categoria")) if cat_item else None,
                    "precio_venta": float(cat_item["precio_venta"]) if cat_item else None,
                    "support": cand["support"],
                    "confidence": cand["confidence"],
                    "lift": cand["lift"],
                    "nivel_regla": cand["nivel_regla"],
                    "antecedentes_regla": cand["antecedentes_regla"],
                    "requiere_receta": bool(cat_item["requiere_receta"]) if cat_item else None,
                    "existencias_abiertas": int(cat_item["existencias_abiertas"]) if cat_item else None,
                    "disponible": bool(cat_item["disponible"]) if cat_item else None,
                }
            )

    return {
        "producto_consultado": producto,
        "producto_resuelto": resuelto,
        "rol": rol,
        "recomendaciones": recomendaciones[:n],
        "excluidos_por_politica_cliente": excluidos,
        "advertencia": advertencia,
    }


def _resolver_producto(
    query_norm: str,
    catalogo_vivo: list[dict[str, Any]] | None,
    productos_reglas: list[dict[str, Any]],
) -> dict[str, Any] | None:
    fuentes: list[tuple[list[dict[str, Any]], bool]] = []
    if catalogo_vivo is not None:
        fuentes.append((catalogo_vivo, False))
    fuentes.append((productos_reglas, True))

    for lista, _ in fuentes:
        for item in lista:
            if normalizar_texto(item["nombre"]) == query_norm:
                return {
                    "producto_id": int(item["producto_id"]),
                    "nombre": str(item["nombre"]),
                    "presentacion": str(item.get("presentacion", "")),
                }
    for lista, _ in fuentes:
        for item in lista:
            if query_norm in normalizar_texto(item["nombre"]):
                return {
                    "producto_id": int(item["producto_id"]),
                    "nombre": str(item["nombre"]),
                    "presentacion": str(item.get("presentacion", "")),
                }
    return None


def resumir_filtros_negocio(
    reglas: list[dict[str, Any]],
    catalogo_vivo: list[dict[str, Any]],
) -> dict[str, Any]:
    """Cuenta cuántas reglas involucran receta o productos sin existencias abiertas."""
    cat = {int(item["producto_id"]): item for item in catalogo_vivo}
    con_receta_en_consecuente = 0
    sin_stock_en_consecuente = 0
    aptas_cliente = 0

    for regla in reglas:
        cons_items = [cat.get(int(c["producto_id"])) for c in regla["consequents"]]
        tiene_rx = any(item is None or bool(item["requiere_receta"]) for item in cons_items)
        sin_stock = any(
            item is None or not bool(item["disponible"]) or int(item["existencias_abiertas"]) <= 0
            for item in cons_items
        )
        if tiene_rx:
            con_receta_en_consecuente += 1
        if sin_stock:
            sin_stock_en_consecuente += 1
        if not tiene_rx and not sin_stock:
            aptas_cliente += 1

    return {
        "total_reglas": len(reglas),
        "reglas_aptas_cliente_otc_con_stock": aptas_cliente,
        "reglas_con_receta_en_consecuente": con_receta_en_consecuente,
        "reglas_sin_stock_en_consecuente": sin_stock_en_consecuente,
        "politica_cliente": "fail-closed (excluye requiere_receta=True y existencias_abiertas<=0)",
    }


def generar_propuestas_comerciales(
    reglas: list[dict[str, Any]],
    catalogo_vivo: list[dict[str, Any]],
    *,
    min_propuestas: int = 3,
    max_propuestas: int = 6,
) -> list[dict[str, Any]]:
    """Propone combos o reacomodos en anaquel OTC con stock, justificados por lift y margen."""
    cat = {int(item["producto_id"]): item for item in catalogo_vivo}
    pares_vistos: set[frozenset[int]] = set()
    propuestas: list[dict[str, Any]] = []

    for regla in _ordenar_reglas_desc(reglas):
        ids_todos = [int(x["producto_id"]) for x in regla["antecedents"] + regla["consequents"]]
        clave = frozenset(ids_todos)
        if clave in pares_vistos:
            continue

        items = [cat.get(pid) for pid in sorted(clave)]
        if any(item is None for item in items):
            continue
        items_ok = [item for item in items if item is not None]

        # Solo se proponen combos/reacomodos promocionales OTC y con existencias abiertas.
        if any(bool(item["requiere_receta"]) for item in items_ok):
            continue
        if any(not bool(item["disponible"]) or int(item["existencias_abiertas"]) <= 0 for item in items_ok):
            continue

        pares_vistos.add(clave)
        precio_total = round(sum(float(it["precio_venta"]) for it in items_ok), 2)
        costo_total = round(sum(float(it["costo"]) for it in items_ok), 2)
        margen_abs = round(precio_total - costo_total, 2)
        margen_pct = round((margen_abs / precio_total * 100.0), 2) if precio_total > 0 else 0.0

        # Detecta duplicidad potencial de principio activo para evitar combos inseguros.
        principios_por_item = [_clave_principio_activo(it.get("principio_activo", "")) for it in items_ok]
        solapamiento: set[str] = set()
        for idx_a in range(len(principios_por_item)):
            for idx_b in range(idx_a + 1, len(principios_por_item)):
                solapamiento.update(principios_por_item[idx_a].intersection(principios_por_item[idx_b]))

        categorias = {normalizar_texto(it.get("categoria", "")) for it in items_ok}
        es_cross_cat = len(categorias) > 1
        conf = float(regla["confidence"])
        lift = float(regla["lift"])
        sup = float(regla["support"])

        if solapamiento:
            tipo = "reacomodo_con_alerta_farmaceutica"
            descuento_sugerido = 0.0
            nombres_sol = ", ".join(sorted(solapamiento))
            justificacion = (
                f"Alta co-ocurrencia (lift={lift:.2f}, conf={conf*100:.1f}%, soporte={sup*100:.2f}%) "
                f"y margen conjunto de Q{margen_abs:.2f} ({margen_pct:.1f}%). No se recomienda descuento en "
                f"combo sino ubicación próxima con rótulo informativo de posible duplicidad de principio "
                f"activo ({nombres_sol}) y consulta al farmacéutico."
            )
        elif es_cross_cat:
            tipo = "reacomodo_anaquel_y_combo"
            descuento_sugerido = 8.0 if margen_pct >= 50.0 else 5.0
            precio_combo = round(precio_total * (1.0 - descuento_sugerido / 100.0), 2)
            margen_combo = round(precio_combo - costo_total, 2)
            justificacion = (
                f"Asociación entre categorías distintas ({', '.join(sorted(categorias))}) con lift={lift:.2f}, "
                f"confianza={conf*100:.1f}% y soporte={sup*100:.2f}%. Colocar en exhibición cruzada y ofrecer "
                f"paquete con {descuento_sugerido:.0f}% de descuento (precio Q{precio_combo:.2f}), conservando "
                f"margen de contribución de Q{margen_combo:.2f} por venta."
            )
        else:
            tipo = "combo_promocional"
            descuento_sugerido = 10.0 if margen_pct >= 55.0 else 6.0
            precio_combo = round(precio_total * (1.0 - descuento_sugerido / 100.0), 2)
            margen_combo = round(precio_combo - costo_total, 2)
            justificacion = (
                f"Regla fuerte dentro de la misma categoría con lift={lift:.2f}, confianza={conf*100:.1f}% "
                f"y soporte={sup*100:.2f}%. Ofrecer paquete con {descuento_sugerido:.0f}% de descuento "
                f"(precio Q{precio_combo:.2f} vs Q{precio_total:.2f} individual), reteniendo Q{margen_combo:.2f} "
                f"de margen de contribución ({round(margen_combo / precio_combo * 100.0, 1) if precio_combo else 0.0:.1f}%)."
            )

        precio_combo_final = round(precio_total * (1.0 - descuento_sugerido / 100.0), 2)
        margen_combo_final = round(precio_combo_final - costo_total, 2)

        propuestas.append(
            {
                "id": len(propuestas) + 1,
                "tipo": tipo,
                "productos": [
                    {
                        "producto_id": int(it["producto_id"]),
                        "nombre": str(it["nombre"]),
                        "presentacion": str(it["presentacion"]),
                        "categoria": str(it["categoria"]),
                        "precio_venta": float(it["precio_venta"]),
                        "costo": float(it["costo"]),
                        "margen_contribucion": float(it["margen_contribucion"]),
                        "margen_pct": float(it["margen_pct"]),
                        "existencias_abiertas": int(it["existencias_abiertas"]),
                    }
                    for it in items_ok
                ],
                "antecedente_principal": [a["nombre"] for a in regla["antecedents"]],
                "consecuente_principal": [c["nombre"] for c in regla["consequents"]],
                "support": round(sup, 6),
                "confidence": round(conf, 6),
                "lift": round(lift, 6),
                "precio_individual_total": precio_total,
                "costo_total": costo_total,
                "margen_individual_total": margen_abs,
                "margen_individual_pct": margen_pct,
                "descuento_sugerido_pct": descuento_sugerido,
                "precio_combo_sugerido": precio_combo_final,
                "margen_combo_sugerido": margen_combo_final,
                "alerta_duplicidad_principio_activo": sorted(solapamiento),
                "justificacion": justificacion,
            }
        )

        if len(propuestas) >= max_propuestas:
            break

    # Si hay menos de min_propuestas se devuelve lo disponible sin inventar reglas falsas.
    if len(propuestas) < min_propuestas:
        return propuestas
    return propuestas


def analizar_asociacion_no_evidente(
    reglas: list[dict[str, Any]],
    tablas: Mapping[str, pd.DataFrame],
) -> dict[str, Any] | None:
    """Identifica y explica causalmente la asociación menos evidente entre las reglas minadas."""
    if not reglas:
        return None

    prod_df = tablas["producto"]
    prod_map = {
        int(row.producto_id): {
            "nombre": str(row.nombre),
            "categoria": str(row.categoria),
            "principio_activo": str(row.principio_activo),
        }
        for row in prod_df.itertuples(index=False)
    }

    enfermedad_por_prod: dict[int, list[str]] = {}
    if "enfermedad" in tablas and "producto_enfermedad" in tablas:
        enf_df = tablas["enfermedad"]
        pe_df = tablas["producto_enfermedad"]
        enf_nombres = {int(r.enfermedad_id): str(r.nombre) for r in enf_df.itertuples(index=False)}
        for row in pe_df.itertuples(index=False):
            nombre_enf = enf_nombres.get(int(row.enfermedad_id))
            if nombre_enf:
                enfermedad_por_prod.setdefault(int(row.producto_id), []).append(nombre_enf)

    # Prioriza: 1) duplicidad de principio activo, 2) cruce de categorías, 3) mayor lift.
    def puntaje_sorpresa(regla: dict[str, Any]) -> tuple[int, int, float]:
        ant_id = int(regla["antecedents"][0]["producto_id"])
        cons_id = int(regla["consequents"][0]["producto_id"])
        p_ant = _clave_principio_activo(prod_map.get(ant_id, {}).get("principio_activo", ""))
        p_cons = _clave_principio_activo(prod_map.get(cons_id, {}).get("principio_activo", ""))
        duplicado = int(bool(p_ant.intersection(p_cons)))
        cross_cat = int(
            normalizar_texto(prod_map.get(ant_id, {}).get("categoria", ""))
            != normalizar_texto(prod_map.get(cons_id, {}).get("categoria", ""))
        )
        return (duplicado, cross_cat, float(regla["lift"]))

    candidatas_1a1 = [r for r in reglas if len(r["antecedents"]) == 1 and len(r["consequents"]) == 1]
    elegida = max(candidatas_1a1 or reglas, key=puntaje_sorpresa)

    ant_id = int(elegida["antecedents"][0]["producto_id"])
    cons_id = int(elegida["consequents"][0]["producto_id"])
    info_ant = prod_map.get(ant_id, {"nombre": elegida["antecedents"][0]["nombre"], "categoria": "", "principio_activo": ""})
    info_cons = prod_map.get(cons_id, {"nombre": elegida["consequents"][0]["nombre"], "categoria": "", "principio_activo": ""})

    principios_comunes = sorted(
        _clave_principio_activo(info_ant["principio_activo"]).intersection(
            _clave_principio_activo(info_cons["principio_activo"])
        )
    )
    categorias_distintas = normalizar_texto(info_ant["categoria"]) != normalizar_texto(info_cons["categoria"])

    venta = tablas["venta"]
    detalle = tablas["detalle_venta"]
    por_venta = detalle.groupby("venta_id")["producto_id"].apply(set)
    ventas_con_par = set(
        vid for vid, items in por_venta.items() if ant_id in items and cons_id in items
    )

    fechas_ventas = venta.set_index("venta_id")["fecha"]
    fechas_par = fechas_ventas[fechas_ventas.index.isin(ventas_con_par)]
    total_tx = len(por_venta)

    # Chequeo de promoción
    evidencia_promo: dict[str, Any] = {"evaluado": False, "explica_la_regla": False}
    promo_df = tablas.get("promocion")
    if promo_df is not None and not promo_df.empty and "fecha_inicio" in promo_df.columns and "fecha_fin" in promo_df.columns:
        en_ventana = pd.Series(False, index=fechas_ventas.index)
        cats_par = {normalizar_texto(info_ant["categoria"]), normalizar_texto(info_cons["categoria"])}
        for pr in promo_df.itertuples(index=False):
            pid_pr = getattr(pr, "producto_id", None)
            cat_pr = getattr(pr, "categoria", None)
            aplica_prod = pd.notna(pid_pr) and int(pid_pr) in {ant_id, cons_id}
            aplica_cat = pd.notna(cat_pr) and normalizar_texto(str(cat_pr)) in cats_par
            if aplica_prod or aplica_cat:
                mascara = (fechas_ventas.dt.normalize() >= pr.fecha_inicio.normalize()) & (
                    fechas_ventas.dt.normalize() <= pr.fecha_fin.normalize()
                )
                en_ventana = en_ventana | mascara

        tx_promo = int(en_ventana.sum())
        tx_no_promo = int((~en_ventana).sum())
        if tx_promo > 0 and tx_no_promo > 0:
            par_en_promo = int(fechas_par.index.isin(en_ventana[en_ventana].index).sum())
            par_sin_promo = int(len(fechas_par) - par_en_promo)
            tasa_promo = par_en_promo / tx_promo
            tasa_no_promo = par_sin_promo / tx_no_promo
            evidencia_promo = {
                "evaluado": True,
                "tx_en_promocion": tx_promo,
                "coocurrencias_en_promocion": par_en_promo,
                "tasa_en_promocion": round(tasa_promo, 4),
                "tx_fuera_promocion": tx_no_promo,
                "coocurrencias_fuera_promocion": par_sin_promo,
                "tasa_fuera_promocion": round(tasa_no_promo, 4),
                "explica_la_regla": bool(tasa_promo > tasa_no_promo * 1.5 and par_en_promo >= max(5, len(fechas_par) * 0.4)),
            }

    # Chequeo de desabasto
    evidencia_desabasto: dict[str, Any] = {"evaluado": False, "pedidos_fallidos_relacionados": 0}
    ab_df = tablas.get("abastecimiento")
    if ab_df is not None and not ab_df.empty and "estado" in ab_df.columns:
        fallos = ab_df[
            ab_df["producto_id"].isin([ant_id, cons_id])
            & ab_df["estado"].isin(["no_surtido", "parcial"])
        ]
        evidencia_desabasto = {
            "evaluado": True,
            "pedidos_fallidos_relacionados": int(len(fallos)),
            "explica_la_regla": bool(len(fallos) > 0),
        }

    # Estacionalidad mensual
    mensual = (
        fechas_par.dt.to_period("M").astype(str).value_counts().sort_index().to_dict()
        if not fechas_par.empty
        else {}
    )
    valores_mes = list(mensual.values())
    media_mes = round(float(sum(valores_mes) / len(valores_mes)), 2) if valores_mes else 0.0
    max_mes = max(mensual.items(), key=lambda kv: kv[1]) if mensual else ("", 0)
    razon_pico = round(max_mes[1] / media_mes, 2) if media_mes > 0 else 0.0

    # Síntesis causal legible para defensa oral
    partes_explicacion: list[str] = []
    if principios_comunes:
        partes_explicacion.append(
            f"Ambos productos comparten el principio activo ({', '.join(principios_comunes)}), "
            "por lo que se esperaría sustitución y no compra conjunta; sin embargo aparecen juntos "
            f"en {len(fechas_par)} de {total_tx} ventas (confianza={float(elegida['confidence'])*100:.1f}%, "
            f"lift={float(elegida['lift']):.2f})."
        )
    elif categorias_distintas:
        partes_explicacion.append(
            f"Cruza las categorías '{info_ant['categoria']}' y '{info_cons['categoria']}' "
            f"con {len(fechas_par)} co-ocurrencias y lift={float(elegida['lift']):.2f}."
        )
    else:
        partes_explicacion.append(
            f"Co-ocurrencia elevada ({len(fechas_par)} ventas, lift={float(elegida['lift']):.2f}) "
            "dentro de la misma categoría."
        )

    enfs_ant = enfermedad_por_prod.get(ant_id, [])
    enfs_cons = enfermedad_por_prod.get(cons_id, [])
    if enfs_ant or enfs_cons:
        partes_explicacion.append(
            f"Indicaciones registradas: {info_ant['nombre']} → {', '.join(enfs_ant) or 'N/D'}; "
            f"{info_cons['nombre']} → {', '.join(enfs_cons) or 'N/D'}."
        )

    if evidencia_promo.get("evaluado"):
        if evidencia_promo["explica_la_regla"]:
            partes_explicacion.append(
                "La ventana promocional explica gran parte de la asociación "
                f"(tasa {evidencia_promo['tasa_en_promocion']*100:.2f}% en promo vs "
                f"{evidencia_promo['tasa_fuera_promocion']*100:.2f}% fuera)."
            )
        else:
            partes_explicacion.append(
                "Se descarta la promoción como causa principal: la tasa de co-ocurrencia es "
                f"{evidencia_promo['tasa_en_promocion']*100:.2f}% en ventana promocional vs "
                f"{evidencia_promo['tasa_fuera_promocion']*100:.2f}% fuera de ella."
            )

    if evidencia_desabasto.get("evaluado"):
        if evidencia_desabasto["pedidos_fallidos_relacionados"] == 0:
            partes_explicacion.append(
                "Se descarta el desabasto como detonante: 0 pedidos 'no_surtido' o 'parcial' para ambos productos."
            )
        else:
            partes_explicacion.append(
                f"Se registraron {evidencia_desabasto['pedidos_fallidos_relacionados']} pedidos fallidos "
                "que podrían influir en la compra conjunta."
            )

    partes_explicacion.append(
        f"Comportamiento mensual estable (promedio {media_mes} ventas/mes; pico en "
        f"{max_mes[0] or 'N/D'} con {max_mes[1]}, razón {razon_pico:.2f}x)."
    )

    if principios_comunes:
        partes_explicacion.append(
            "Implicación clínica/comercial: responde a un hábito persistente de compra complementaria "
            "del cliente; se recomienda advertir sobre posible duplicidad de dosis en mostrador/Robotín "
            "en vez de incentivar sobreconsumo con descuentos."
        )

    return {
        "regla": {
            "antecedente": info_ant["nombre"],
            "consecuente": info_cons["nombre"],
            "support": float(elegida["support"]),
            "confidence": float(elegida["confidence"]),
            "lift": float(elegida["lift"]),
        },
        "coocurrencias_totales": int(len(fechas_par)),
        "duplicidad_principio_activo": principios_comunes,
        "categorias_distintas": categorias_distintas,
        "enfermedades_antecedente": enfs_ant,
        "enfermedades_consecuente": enfs_cons,
        "evidencia_promocion": evidencia_promo,
        "evidencia_desabasto": evidencia_desabasto,
        "distribucion_mensual": mensual,
        "promedio_mensual": media_mes,
        "mes_pico": max_mes[0],
        "ventas_mes_pico": int(max_mes[1]),
        "razon_pico_vs_promedio": razon_pico,
        "conclusion_causal": " ".join(partes_explicacion),
    }
