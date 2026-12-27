"""Etapa de analisis de quiebres y pronostico de demanda sobre datos limpios."""

from __future__ import annotations

import base64
import io
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import PoissonRegressor, Ridge
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from robotin_pipeline.config import ConfiguracionPipeline

UMBRAL_DESVIACION_PCT = 0.35

COLS_NUM: list[str] = [
    "lag_1",
    "lag_2",
    "ma_4",
    "semana_anio",
    "en_promo",
    "descuento_promo",
    "casos_ira_lag1",
    "sin_stock",
    "marca_disponible",
    "sucursal_abierta",
    "precio_venta",
]
COLS_CAT: list[str] = ["categoria", "sucursal", "tipo_lab"]
FEATURES: list[str] = COLS_NUM + COLS_CAT

NOMBRES_MODELOS: dict[str, str] = {
    "ridge": "Regresion Ridge",
    "poisson": "Regresion de Poisson",
    "random_forest": "Bosque Aleatorio",
    "gradient_boosting": "Gradient Boosting",
    "linea_base_ma4": "Linea base (MA 4 sem)",
    "linea_base_sem_ant": "Linea base (sem anterior)",
}

DEFENSA_MODELOS: dict[str, str] = {
    "ridge": "Modelo lineal con regularizacion L2; estable ante tendencias suaves pero limitado ante saltos bruscos.",
    "poisson": "Modelo GLM para conteos positivos con enlace logaritmico; adecuado para demanda entera.",
    "random_forest": "Ensamble de arboles que captura no linealidades y quiebres por promociones o desabasto.",
    "gradient_boosting": "Arboles secuenciales que corrigen residuos y modelan cambios de regimen.",
}


@dataclass(frozen=True)
class ResultadoEtapaPronostico:
    """Resultados, metricas, decisiones y graficas del modulo de pronostico."""

    fecha_inicio_efectiva: date
    fecha_corte_efectiva: date
    semana_fin_train: date
    semanas_test: tuple[date, ...]
    modelo_activo: str
    nombre_modelo_activo: str
    defensa_modelo: str
    quiebres_gripe: list[dict[str, Any]]
    quiebres_desabasto: list[dict[str, Any]]
    quiebres_promo: list[dict[str, Any]]
    quiebres_sucursal: list[dict[str, Any]]
    tabla_metricas: list[dict[str, Any]]
    importancia_variables: list[dict[str, Any]]
    resumen_pronostico_sucursal: list[dict[str, Any]]
    tabla_compras: list[dict[str, Any]]
    inversion_total_compras_q: float
    decisiones_comerciales: list[dict[str, Any]]
    graficas_base64: dict[str, str] = field(default_factory=dict)


def _normalizar_texto(serie: pd.Series) -> pd.Series:
    def _limpiar(val: Any) -> str:
        if pd.isna(val):
            return ""
        texto = unicodedata.normalize("NFKD", str(val).strip().lower())
        return "".join(ch for ch in texto if not unicodedata.combining(ch))

    return serie.map(_limpiar)


def _inicio_semana(serie_fechas: pd.Series) -> pd.Series:
    ts = pd.to_datetime(serie_fechas)
    return ts.dt.normalize() - pd.to_timedelta(ts.dt.weekday, unit="D")


def _figura_a_base64(fig: plt.Figure) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=115, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _formatear_eje_fecha(ax: plt.Axes) -> None:
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    plt.setp(ax.get_xticklabels(), rotation=30, ha="right")
    ax.grid(True, alpha=0.25)


def _marcar_quiebres_mm(serie: pd.Series, ventana: int = 4) -> pd.DataFrame:
    mm4 = serie.shift(1).rolling(ventana, min_periods=2).mean()
    base = float(serie.median())
    desv_pct = (serie - mm4) / mm4.replace(0, np.nan)
    desv_std = float(serie.std())
    z = (serie - float(serie.mean())) / (desv_std if desv_std > 0 else 1.0)
    return pd.DataFrame({"mm4": mm4, "base": base, "desv_pct": desv_pct, "z": z}, index=serie.index)


def _agrupar_episodios(df: pd.DataFrame, cols_grupo: list[str], col_sem: str = "semana_inicio") -> pd.Series:
    df_s = df.sort_values(cols_grupo + [col_sem])
    salto = df_s.groupby(cols_grupo)[col_sem].diff().dt.days.fillna(999) > 14
    return salto.cumsum().reindex(df.index)


def _df_a_registros(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df.empty:
        return []
    registros: list[dict[str, Any]] = []
    for row in df.to_dict(orient="records"):
        limpio: dict[str, Any] = {}
        for k, v in row.items():
            if isinstance(v, (pd.Timestamp, date)):
                limpio[k] = v.isoformat()[:10]
            elif isinstance(v, (np.integer,)):
                limpio[k] = int(v)
            elif isinstance(v, (np.floating, float)):
                limpio[k] = None if pd.isna(v) else float(v)
            elif isinstance(v, (np.bool_,)):
                limpio[k] = bool(v)
            else:
                limpio[k] = None if pd.isna(v) else v
        registros.append(limpio)
    return registros


def _crear_modelos_regresion(semilla: int) -> dict[str, Pipeline]:
    pre_lin = ColumnTransformer(
        [
            ("num", StandardScaler(), COLS_NUM),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), COLS_CAT),
        ]
    )
    pre_tree = ColumnTransformer(
        [
            ("num", "passthrough", COLS_NUM),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), COLS_CAT),
        ]
    )
    return {
        "ridge": Pipeline([("pre", pre_lin), ("reg", Ridge(alpha=10.0))]),
        "poisson": Pipeline([("pre", pre_lin), ("reg", PoissonRegressor(alpha=0.5, max_iter=500))]),
        "random_forest": Pipeline(
            [
                ("pre", pre_tree),
                (
                    "reg",
                    RandomForestRegressor(
                        n_estimators=150,
                        max_depth=8,
                        min_samples_leaf=5,
                        random_state=semilla,
                        n_jobs=-1,
                    ),
                ),
            ]
        ),
        "gradient_boosting": Pipeline(
            [
                ("pre", pre_tree),
                (
                    "reg",
                    GradientBoostingRegressor(
                        n_estimators=150,
                        learning_rate=0.05,
                        max_depth=3,
                        random_state=semilla,
                    ),
                ),
            ]
        ),
    }


def _pronosticar_recursivo(
    pipe: Pipeline,
    df_hist_previo: pd.DataFrame,
    df_futuro_base: pd.DataFrame,
) -> pd.DataFrame:
    hist = {
        k: list(g["unidades"].astype(float))
        for k, g in df_hist_previo.sort_values("semana_inicio").groupby(["producto_id", "sucursal_id"])
    }
    salidas: list[pd.DataFrame] = []
    for sem in sorted(df_futuro_base["semana_inicio"].unique()):
        paso = df_futuro_base[df_futuro_base["semana_inicio"] == sem].copy()
        lag1 = []
        lag2 = []
        ma4 = []
        for r in paso.itertuples():
            serie = hist.get((r.producto_id, r.sucursal_id), [0.0, 0.0])
            lag1.append(serie[-1] if len(serie) >= 1 else 0.0)
            lag2.append(serie[-2] if len(serie) >= 2 else (serie[-1] if serie else 0.0))
            ma4.append(float(np.mean(serie[-4:])) if serie else 0.0)
        paso["lag_1"] = lag1
        paso["lag_2"] = lag2
        paso["ma_4"] = ma4
        pred = np.clip(pipe.predict(paso[FEATURES]), 0.0, None) * paso["sucursal_abierta"].values
        paso["prediccion"] = pred
        for r, val in zip(paso.itertuples(), pred):
            hist.setdefault((r.producto_id, r.sucursal_id), []).append(float(val))
        salidas.append(paso)
    return pd.concat(salidas, ignore_index=True) if salidas else pd.DataFrame()


def _analizar_quiebre_gripe(
    ventas_det: pd.DataFrame,
    sucursal: pd.DataFrame,
    reporte_epi: pd.DataFrame,
    fi_ts: pd.Timestamp,
    fc_ts: pd.Timestamp,
    generar_graficas: bool,
) -> tuple[pd.DataFrame, str | None]:
    epi = reporte_epi.copy()
    epi["semana_inicio"] = pd.to_datetime(epi["semana_inicio"]).dt.normalize()
    epi = epi[(epi["semana_inicio"] >= fi_ts) & (epi["semana_inicio"] <= fc_ts)]
    epi["casos_ira"] = pd.to_numeric(epi["casos_ira"], errors="coerce").fillna(0).astype(float)

    mask_cat = ventas_det["cat_norm"].isin(["antigripal", "analgesico"])
    ventas_g = (
        ventas_det[mask_cat]
        .groupby(["sucursal_id", "semana_inicio"], as_index=False)
        .agg(unidades_gripe=("cantidad", "sum"), monto_gripe=("monto_neto", "sum"))
    )

    df_gripe = (
        sucursal[["sucursal_id", "nombre", "region"]]
        .rename(columns={"nombre": "sucursal"})
        .merge(epi[["region", "semana_inicio", "casos_ira"]], on="region", how="inner")
        .merge(ventas_g, on=["sucursal_id", "semana_inicio"], how="left")
        .sort_values(["sucursal_id", "semana_inicio"])
        .reset_index(drop=True)
    )
    if df_gripe.empty:
        return pd.DataFrame(), None

    df_gripe["unidades_gripe"] = df_gripe["unidades_gripe"].fillna(0).astype(float)
    df_gripe["monto_gripe"] = df_gripe["monto_gripe"].fillna(0.0).astype(float)

    for col in ("mm4_gripe", "base_gripe", "base_monto", "desv_gripe"):
        df_gripe[col] = np.nan
    df_gripe["es_brote_ira"] = False
    df_gripe["es_quiebre"] = False

    for _, g in df_gripe.groupby("sucursal_id"):
        m_u = _marcar_quiebres_mm(g["unidades_gripe"])
        m_ira = _marcar_quiebres_mm(g["casos_ira"])
        df_gripe.loc[g.index, "mm4_gripe"] = m_u["mm4"]
        df_gripe.loc[g.index, "base_gripe"] = m_u["base"]
        df_gripe.loc[g.index, "base_monto"] = float(g["monto_gripe"].median())
        df_gripe.loc[g.index, "desv_gripe"] = m_u["desv_pct"]
        brote_ira = (m_ira["desv_pct"] >= 0.6) & (m_ira["z"] >= 2.0)
        df_gripe.loc[g.index, "es_brote_ira"] = brote_ira
        df_gripe.loc[g.index, "es_quiebre"] = brote_ira & (m_u["desv_pct"] >= UMBRAL_DESVIACION_PCT)

    flag_g = df_gripe[df_gripe["es_quiebre"]].copy()
    if flag_g.empty:
        quiebres = pd.DataFrame()
    else:
        flag_g["episodio"] = _agrupar_episodios(flag_g, ["sucursal_id"])
        quiebres = (
            flag_g.groupby(["episodio", "region", "sucursal"], as_index=False)
            .agg(
                inicio=("semana_inicio", lambda s: s.min().date()),
                fin=("semana_inicio", lambda s: s.max().date()),
                semanas=("semana_inicio", "count"),
                base_sem_uds=("base_gripe", "first"),
                prom_quiebre_uds=("unidades_gripe", "mean"),
                pico_casos_ira=("casos_ira", "max"),
                efecto_unidades=("unidades_gripe", lambda s: (s - flag_g.loc[s.index, "base_gripe"]).sum()),
                efecto_dinero_q=("monto_gripe", lambda s: (s - flag_g.loc[s.index, "base_monto"]).sum()),
            )
            .drop(columns=["episodio"])
        )
        quiebres["causa"] = "Brote IRA regional (casos_ira elevados)"
        quiebres["prom_quiebre_uds"] = quiebres["prom_quiebre_uds"].round(1)
        quiebres["efecto_unidades"] = quiebres["efecto_unidades"].round(0).astype(int)
        quiebres["efecto_dinero_q"] = quiebres["efecto_dinero_q"].round(2)

    grafica: str | None = None
    if generar_graficas:
        sucs = sorted(df_gripe["sucursal"].unique())
        filas = max(1, (len(sucs) + 1) // 2)
        fig, axes = plt.subplots(filas, 2, figsize=(12, 3.2 * filas), sharex=True, squeeze=False)
        for ax, suc in zip(axes.flat, sucs):
            g = df_gripe[df_gripe["sucursal"] == suc]
            ax.plot(g["semana_inicio"], g["unidades_gripe"], marker="o", ms=2.5, color="#1f77b4", label="Ventas antigripal/analgesico")
            ax.plot(g["semana_inicio"], g["mm4_gripe"], ls="--", color="#ff7f0e", label="Media movil 4 sem")
            ax2 = ax.twinx()
            ax2.fill_between(g["semana_inicio"], g["casos_ira"], color="#d62728", alpha=0.14)
            ax2.set_ylabel("Casos IRA", color="#d62728", fontsize=8)
            ax.set_title(f"{suc} ({g['region'].iloc[0]})", fontweight="bold")
            ax.set_ylabel("Unidades / sem")
            _formatear_eje_fecha(ax)
        for ax in axes.flat[len(sucs) :]:
            ax.set_visible(False)
        axes.flat[0].legend(loc="upper left", fontsize=8)
        fig.suptitle("Brote de gripe por region: ventas semanales vs casos de IRA", fontweight="bold")
        fig.tight_layout()
        grafica = _figura_a_base64(fig)

    return quiebres, grafica


def _analizar_quiebre_desabasto(
    ventas_det: pd.DataFrame,
    producto: pd.DataFrame,
    laboratorio: pd.DataFrame,
    inventario: pd.DataFrame,
    abastecimiento: pd.DataFrame,
    semanas_venta: pd.DataFrame,
    fi_ts: pd.Timestamp,
    fc_ts: pd.Timestamp,
    generar_graficas: bool,
) -> tuple[pd.DataFrame, str | None]:
    prod_lab = producto.merge(
        laboratorio[["laboratorio_id", "nombre", "tipo"]].rename(columns={"nombre": "lab_nombre"}),
        on="laboratorio_id",
        how="inner",
    ).copy()
    prod_lab["pa_norm"] = _normalizar_texto(prod_lab["principio_activo"])
    prod_lab = prod_lab[~prod_lab["pa_norm"].isin(["no aplica", "n/a", ""])]

    marcas = prod_lab[prod_lab["tipo"].str.lower() == "marca"][
        ["producto_id", "nombre", "lab_nombre", "principio_activo", "pa_norm"]
    ].rename(columns={"producto_id": "id_marca", "nombre": "prod_marca", "lab_nombre": "lab_marca"})
    genericos = prod_lab[prod_lab["tipo"].str.lower() == "generico"][
        ["producto_id", "nombre", "pa_norm"]
    ].rename(columns={"producto_id": "id_gen", "nombre": "prod_gen"})

    pares = marcas.merge(genericos, on="pa_norm", how="inner").drop_duplicates(["id_marca", "id_gen"])
    if pares.empty or semanas_venta.empty:
        return pd.DataFrame(), None

    ventas_p = ventas_det.groupby(["producto_id", "semana_inicio"], as_index=False).agg(
        uds=("cantidad", "sum"),
        monto=("monto_neto", "sum"),
    )

    inv = inventario.copy()
    inv["fecha_dt"] = pd.to_datetime(inv["fecha"])
    inv = inv[(inv["fecha_dt"] >= fi_ts) & (inv["fecha_dt"] <= fc_ts)]
    inv["semana_inicio"] = _inicio_semana(inv["fecha_dt"])
    inv["existencias"] = pd.to_numeric(inv["existencias"], errors="coerce").fillna(0)
    inv_p = inv.groupby(["producto_id", "semana_inicio"], as_index=False)["existencias"].sum().rename(
        columns={"existencias": "stock_marca"}
    )

    abast = abastecimiento.copy()
    abast["fecha_dt"] = pd.to_datetime(abast["fecha_pedido"])
    abast = abast[(abast["fecha_dt"] >= fi_ts) & (abast["fecha_dt"] <= fc_ts)]
    abast["semana_inicio"] = _inicio_semana(abast["fecha_dt"])
    abast["fallo"] = abast["estado"].astype(str).str.lower().isin(["no_surtido", "parcial"]).astype(int)
    abast_p = abast.groupby(["producto_id", "semana_inicio"], as_index=False)["fallo"].sum().rename(
        columns={"fallo": "pedidos_fallidos"}
    )

    df_des = pares.merge(semanas_venta, how="cross")
    df_des = (
        df_des.merge(
            ventas_p.rename(columns={"producto_id": "id_marca", "uds": "uds_marca", "monto": "monto_marca"}),
            on=["id_marca", "semana_inicio"],
            how="left",
        )
        .merge(
            ventas_p.rename(columns={"producto_id": "id_gen", "uds": "uds_gen", "monto": "monto_gen"}),
            on=["id_gen", "semana_inicio"],
            how="left",
        )
        .merge(inv_p.rename(columns={"producto_id": "id_marca"}), on=["id_marca", "semana_inicio"], how="left")
        .merge(abast_p.rename(columns={"producto_id": "id_marca"}), on=["id_marca", "semana_inicio"], how="left")
        .sort_values(["id_marca", "id_gen", "semana_inicio"])
        .reset_index(drop=True)
    )

    for col in ("uds_marca", "monto_marca", "uds_gen", "monto_gen", "pedidos_fallidos"):
        df_des[col] = df_des[col].fillna(0.0)
    df_des["stock_marca"] = (
        df_des.groupby(["id_marca", "id_gen"])["stock_marca"].transform(lambda s: s.ffill().bfill()).fillna(0.0)
    )

    for col in ("base_marca", "base_gen", "base_m_marca", "base_m_gen"):
        df_des[col] = np.nan
    df_des["es_quiebre"] = False

    for _, g in df_des.groupby(["id_marca", "id_gen"]):
        m_mar = _marcar_quiebres_mm(g["uds_marca"])
        m_gen = _marcar_quiebres_mm(g["uds_gen"])
        fallo_vent = g["pedidos_fallidos"].rolling(5, center=True, min_periods=1).max() > 0
        evidencia_stock = (g["stock_marca"] == 0) | fallo_vent
        df_des.loc[g.index, "base_marca"] = m_mar["base"]
        df_des.loc[g.index, "base_gen"] = m_gen["base"]
        df_des.loc[g.index, "base_m_marca"] = float(g["monto_marca"].median())
        df_des.loc[g.index, "base_m_gen"] = float(g["monto_gen"].median())
        df_des.loc[g.index, "es_quiebre"] = (
            (m_mar["base"] > 0)
            & (g["uds_marca"] <= 0.25 * m_mar["base"])
            & evidencia_stock
            & (m_gen["desv_pct"] >= UMBRAL_DESVIACION_PCT)
        )

    flag_d = df_des[df_des["es_quiebre"]].copy()
    if flag_d.empty:
        quiebres = pd.DataFrame()
    else:
        flag_d["episodio"] = _agrupar_episodios(flag_d, ["id_marca", "id_gen"])
        quiebres = (
            flag_d.groupby(["episodio", "lab_marca", "prod_marca", "prod_gen", "principio_activo"], as_index=False)
            .agg(
                inicio=("semana_inicio", lambda s: s.min().date()),
                fin=("semana_inicio", lambda s: s.max().date()),
                semanas=("semana_inicio", "count"),
                efecto_marca_uds=("uds_marca", lambda s: (s - flag_d.loc[s.index, "base_marca"]).sum()),
                efecto_gen_uds=("uds_gen", lambda s: (s - flag_d.loc[s.index, "base_gen"]).sum()),
                efecto_marca_q=("monto_marca", lambda s: (s - flag_d.loc[s.index, "base_m_marca"]).sum()),
                efecto_gen_q=("monto_gen", lambda s: (s - flag_d.loc[s.index, "base_m_gen"]).sum()),
            )
            .drop(columns=["episodio"])
        )
        quiebres["efecto_neto_q"] = (quiebres["efecto_marca_q"] + quiebres["efecto_gen_q"]).round(2)
        for c in ("efecto_marca_uds", "efecto_gen_uds"):
            quiebres[c] = quiebres[c].round(0).astype(int)
        for c in ("efecto_marca_q", "efecto_gen_q"):
            quiebres[c] = quiebres[c].round(2)

    grafica: str | None = None
    if generar_graficas and not df_des.empty:
        pm = quiebres["prod_marca"].iloc[0] if not quiebres.empty else df_des["prod_marca"].iloc[0]
        g = df_des[df_des["prod_marca"] == pm]
        # Si hay varios genericos para la misma marca, quedarse con el primero
        first_gen = g["id_gen"].iloc[0]
        g = g[g["id_gen"] == first_gen]
        info = g.iloc[0]
        fig, axes = plt.subplots(2, 1, figsize=(12, 5.6), sharex=True)
        axes[0].plot(g["semana_inicio"], g["uds_marca"], marker="o", ms=2.5, color="#1f77b4", label=f"Marca: {info['prod_marca']} ({info['lab_marca']})")
        axes[0].plot(g["semana_inicio"], g["uds_gen"], marker="s", ms=2.5, color="#ff7f0e", label=f"Generico: {info['prod_gen']}")
        axes[0].set_ylabel("Unidades / sem")
        axes[0].set_title(f"Desabasto y sustitucion ({info['principio_activo']})", fontweight="bold")
        axes[0].legend(loc="upper left", fontsize=8)
        axes[0].grid(True, alpha=0.25)

        axes[1].step(g["semana_inicio"], g["stock_marca"], where="post", color="#1f77b4", label="Existencias totales marca")
        fallos = g[g["pedidos_fallidos"] > 0]
        if not fallos.empty:
            axes[1].scatter(fallos["semana_inicio"], fallos["stock_marca"], color="#d62728", marker="X", s=80, zorder=5, label="Pedido no surtido / parcial")
        if not quiebres.empty:
            for _, ep in quiebres[quiebres["prod_marca"] == pm].iterrows():
                for ax in axes:
                    ax.axvspan(pd.Timestamp(ep["inicio"]), pd.Timestamp(ep["fin"]) + pd.Timedelta(days=6), color="#d62728", alpha=0.14)
        axes[1].set_ylabel("Existencias")
        axes[1].legend(loc="upper left", fontsize=8)
        _formatear_eje_fecha(axes[1])
        fig.tight_layout()
        grafica = _figura_a_base64(fig)

    return quiebres, grafica


def _analizar_quiebre_promociones(
    ventas_det: pd.DataFrame,
    producto: pd.DataFrame,
    promocion: pd.DataFrame,
    semanas_venta: pd.DataFrame,
    generar_graficas: bool,
) -> tuple[pd.DataFrame, str | None]:
    if promocion.empty or semanas_venta.empty:
        return pd.DataFrame(), None

    promos = promocion.merge(
        producto[["producto_id", "nombre", "categoria"]].rename(
            columns={"nombre": "prod_nombre", "categoria": "prod_categoria"}
        ),
        on="producto_id",
        how="left",
    ).copy()
    promos["fecha_inicio"] = pd.to_datetime(promos["fecha_inicio"]).dt.normalize()
    promos["fecha_fin"] = pd.to_datetime(promos["fecha_fin"]).dt.normalize()
    promos["descuento_pct"] = pd.to_numeric(promos["descuento_pct"], errors="coerce").fillna(0.0)
    promos["objetivo"] = promos["prod_nombre"].fillna(promos["categoria"]).fillna("General")
    promos["cat_norm"] = _normalizar_texto(promos["prod_categoria"].fillna(promos["categoria"]).fillna(""))

    ventas_sem = ventas_det.groupby(
        ["semana_inicio", "sucursal_id", "producto_id", "cat_norm"], as_index=False
    ).agg(unidades=("cantidad", "sum"), monto_neto=("monto_neto", "sum"))

    filas_promo: list[dict[str, Any]] = []
    series_promo: list[tuple[pd.Series, pd.DataFrame]] = []

    for _, pr in promos.sort_values("promocion_id").iterrows():
        vs = ventas_sem.copy()
        if pd.notna(pr["sucursal_id"]):
            vs = vs[vs["sucursal_id"] == int(pr["sucursal_id"])]
        if pd.notna(pr["producto_id"]):
            vs = vs[vs["producto_id"] == int(pr["producto_id"])]
        else:
            vs = vs[vs["cat_norm"] == pr["cat_norm"]]

        agg = vs.groupby("semana_inicio", as_index=False).agg(unidades=("unidades", "sum"), monto_neto=("monto_neto", "sum"))
        g = semanas_venta.merge(agg, on="semana_inicio", how="left").fillna({"unidades": 0.0, "monto_neto": 0.0})
        g["en_promo"] = (g["semana_inicio"] <= pr["fecha_fin"]) & ((g["semana_inicio"] + pd.Timedelta(days=6)) >= pr["fecha_inicio"])
        g_p = g[g["en_promo"]]
        if g_p.empty:
            continue
        g_base = g[~g["en_promo"]]
        fin_p = g_p["semana_inicio"].max()
        g_post = g[(g["semana_inicio"] > fin_p) & (g["semana_inicio"] <= fin_p + pd.Timedelta(days=21))]

        base_u = float(g_base["unidades"].median()) if not g_base.empty else 0.0
        base_q = float(g_base["monto_neto"].median()) if not g_base.empty else 0.0
        prom_p = float(g_p["unidades"].mean())
        prom_post = float(g_post["unidades"].mean()) if not g_post.empty else np.nan
        filas_promo.append(
            {
                "promocion": str(pr["nombre"]),
                "objetivo": str(pr["objetivo"]),
                "descuento_pct": float(pr["descuento_pct"]),
                "inicio": pr["fecha_inicio"].date(),
                "fin": pr["fecha_fin"].date(),
                "base_sem_uds": round(base_u, 1),
                "prom_promo_uds": round(prom_p, 1),
                "efecto_unidades": int(round(float((g_p["unidades"] - base_u).sum()))),
                "efecto_dinero_q": round(float((g_p["monto_neto"] - base_q).sum()), 2),
                "prom_post_3sem": round(prom_post, 1) if pd.notna(prom_post) else np.nan,
                "caida_post_promo": bool(pd.notna(prom_post) and base_u > 0 and prom_post < 0.85 * base_u),
            }
        )
        series_promo.append((pr, g))

    quiebres = pd.DataFrame(filas_promo)
    grafica: str | None = None
    if generar_graficas and series_promo:
        n_graf = min(len(series_promo), 3)
        fig, axes = plt.subplots(n_graf, 1, figsize=(12, 3.2 * n_graf), sharex=True, squeeze=False)
        for ax, (pr, g) in zip(axes.flat, series_promo[:n_graf]):
            mm4 = g["unidades"].shift(1).rolling(4, min_periods=2).mean()
            ax.plot(g["semana_inicio"], g["unidades"], marker="o", ms=2.5, color="#1f77b4", label=f"Ventas {pr['objetivo']}")
            ax.plot(g["semana_inicio"], mm4, ls="--", color="#ff7f0e", label="Media movil 4 sem")
            g_p = g[g["en_promo"]]
            ini_s, fin_s = g_p["semana_inicio"].min(), g_p["semana_inicio"].max() + pd.Timedelta(days=6)
            ax.axvspan(ini_s, fin_s, color="#2ca02c", alpha=0.16, label=f"Promocion (-{pr['descuento_pct']:.0f}%)")
            ax.axvspan(fin_s + pd.Timedelta(days=1), fin_s + pd.Timedelta(days=21), color="#ff7f0e", alpha=0.12, label="Post-promocion (3 sem)")
            ax.set_title(f"Promocion: {pr['nombre']} ({pr['objetivo']})", fontweight="bold")
            ax.set_ylabel("Unidades / sem")
            ax.legend(loc="upper left", fontsize=8)
            _formatear_eje_fecha(ax)
        fig.tight_layout()
        grafica = _figura_a_base64(fig)

    return quiebres, grafica


def _analizar_quiebre_sucursal(
    ventas_det: pd.DataFrame,
    sucursal: pd.DataFrame,
    evento_sucursal: pd.DataFrame,
    semanas_venta: pd.DataFrame,
    fc_ts: pd.Timestamp,
    generar_graficas: bool,
) -> tuple[pd.DataFrame, str | None]:
    if sucursal.empty or semanas_venta.empty:
        return pd.DataFrame(), None

    ventas_suc = ventas_det.groupby(["sucursal_id", "semana_inicio"], as_index=False).agg(
        unidades=("cantidad", "sum"), monto=("monto_neto", "sum")
    )
    df_suc = (
        sucursal[["sucursal_id", "nombre", "region"]]
        .rename(columns={"nombre": "sucursal"})
        .merge(semanas_venta, how="cross")
        .merge(ventas_suc, on=["sucursal_id", "semana_inicio"], how="left")
        .fillna({"unidades": 0.0, "monto": 0.0})
        .sort_values(["sucursal_id", "semana_inicio"])
        .reset_index(drop=True)
    )
    df_suc["tipo_evento"] = None
    df_suc["descripcion_evento"] = None

    if not evento_sucursal.empty:
        evs = evento_sucursal.copy()
        evs["fecha_inicio"] = pd.to_datetime(evs["fecha_inicio"]).dt.normalize()
        evs["fecha_fin"] = pd.to_datetime(evs["fecha_fin"], errors="coerce").dt.normalize().fillna(fc_ts)
        for _, ev in evs.iterrows():
            mask = (
                (df_suc["sucursal_id"] == int(ev["sucursal_id"]))
                & (ev["fecha_inicio"] <= df_suc["semana_inicio"] + pd.Timedelta(days=6))
                & (ev["fecha_fin"] >= df_suc["semana_inicio"])
            )
            df_suc.loc[mask, "tipo_evento"] = str(ev["tipo"])
            df_suc.loc[mask, "descripcion_evento"] = str(ev.get("descripcion", ""))

    tot_reg = df_suc.groupby(["region", "semana_inicio"])[["unidades", "monto"]].transform("sum")
    df_suc["uds_vecina"] = tot_reg["unidades"] - df_suc["unidades"]
    df_suc["monto_vecina"] = tot_reg["monto"] - df_suc["monto"]

    for col in ("mm4_uds", "base_uds", "base_monto", "base_vecina"):
        df_suc[col] = np.nan
    df_suc["es_quiebre"] = False

    for _, g in df_suc.groupby("sucursal_id"):
        m = _marcar_quiebres_mm(g["unidades"])
        df_suc.loc[g.index, "mm4_uds"] = m["mm4"]
        df_suc.loc[g.index, "base_uds"] = m["base"]
        df_suc.loc[g.index, "base_monto"] = float(g["monto"].median())
        df_suc.loc[g.index, "base_vecina"] = float(g["uds_vecina"].median())
        df_suc.loc[g.index, "es_quiebre"] = g["tipo_evento"].notna() & (m["desv_pct"].abs() >= UMBRAL_DESVIACION_PCT)

    flag_s = df_suc[df_suc["es_quiebre"]].copy()
    if flag_s.empty:
        quiebres = pd.DataFrame()
    else:
        flag_s["episodio"] = _agrupar_episodios(flag_s, ["sucursal_id"])
        quiebres = (
            flag_s.groupby(["episodio", "region", "sucursal", "tipo_evento"], as_index=False)
            .agg(
                descripcion=("descripcion_evento", "first"),
                inicio=("semana_inicio", lambda s: s.min().date()),
                fin=("semana_inicio", lambda s: s.max().date()),
                semanas=("semana_inicio", "count"),
                base_sem_uds=("base_uds", "first"),
                prom_quiebre_uds=("unidades", "mean"),
                efecto_unidades=("unidades", lambda s: (s - flag_s.loc[s.index, "base_uds"]).sum()),
                efecto_dinero_q=("monto", lambda s: (s - flag_s.loc[s.index, "base_monto"]).sum()),
                efecto_vecina_uds=("uds_vecina", lambda s: (s - flag_s.loc[s.index, "base_vecina"]).sum()),
            )
            .drop(columns=["episodio"])
        )
        quiebres["prom_quiebre_uds"] = quiebres["prom_quiebre_uds"].round(1)
        for c in ("efecto_unidades", "efecto_vecina_uds"):
            quiebres[c] = quiebres[c].round(0).astype(int)
        quiebres["efecto_dinero_q"] = quiebres["efecto_dinero_q"].round(2)

    grafica: str | None = None
    if generar_graficas and not df_suc.empty:
        suc = quiebres["sucursal"].iloc[0] if not quiebres.empty else df_suc["sucursal"].iloc[0]
        g = df_suc[df_suc["sucursal"] == suc]
        fig, ax = plt.subplots(figsize=(12, 3.4))
        ax.plot(g["semana_inicio"], g["unidades"], marker="o", ms=2.5, color="#1f77b4", label=f"Sucursal afectada: {suc}")
        if g["uds_vecina"].sum() > 0:
            ax.plot(g["semana_inicio"], g["uds_vecina"], marker="s", ms=2.5, color="#ff7f0e", label=f"Sucursales vecinas ({g['region'].iloc[0]})")
        if not quiebres.empty:
            for _, ep in quiebres[quiebres["sucursal"] == suc].iterrows():
                ax.axvspan(
                    pd.Timestamp(ep["inicio"]),
                    pd.Timestamp(ep["fin"]) + pd.Timedelta(days=6),
                    color="#d62728",
                    alpha=0.15,
                    label=f"Evento: {ep['tipo_evento']}",
                )
        ax.set_title(f"Cambio en sucursal y efecto en vecina: {suc} ({g['region'].iloc[0]})", fontweight="bold")
        ax.set_ylabel("Unidades totales / sem")
        ax.legend(loc="upper left", fontsize=8)
        _formatear_eje_fecha(ax)
        fig.tight_layout()
        grafica = _figura_a_base64(fig)

    return quiebres, grafica


def _construir_panel_semanal(
    ventas_det: pd.DataFrame,
    sucursal: pd.DataFrame,
    producto: pd.DataFrame,
    laboratorio: pd.DataFrame,
    inventario: pd.DataFrame,
    reporte_epi: pd.DataFrame,
    promocion: pd.DataFrame,
    evento_sucursal: pd.DataFrame,
    fi_ts: pd.Timestamp,
    fc_ts: pd.Timestamp,
) -> pd.DataFrame:
    sem_ini = fi_ts - pd.Timedelta(days=fi_ts.weekday())
    sem_fin = fc_ts - pd.Timedelta(days=fc_ts.weekday())
    semanas = pd.date_range(sem_ini, sem_fin, freq="7D")
    semanas = semanas[(semanas >= fi_ts) & (semanas + pd.Timedelta(days=6) <= fc_ts)]
    if len(semanas) == 0:
        semanas = pd.date_range(sem_ini, sem_fin, freq="7D")

    df_sem = pd.DataFrame({"semana_inicio": semanas})
    prod_full = producto.merge(
        laboratorio[["laboratorio_id", "tipo"]].rename(columns={"tipo": "tipo_lab"}),
        on="laboratorio_id",
        how="inner",
    ).copy()
    prod_full["cat_norm"] = _normalizar_texto(prod_full["categoria"])

    panel = (
        df_sem.merge(
            sucursal[["sucursal_id", "nombre", "region", "estado"]].rename(
                columns={"nombre": "sucursal", "estado": "estado_sucursal"}
            ),
            how="cross",
        )
        .merge(
            prod_full[
                [
                    "producto_id",
                    "nombre",
                    "categoria",
                    "cat_norm",
                    "principio_activo",
                    "tipo_lab",
                    "precio_venta",
                    "costo",
                    "requiere_receta",
                ]
            ].rename(columns={"nombre": "producto"}),
            how="cross",
        )
    )

    ventas_sem = ventas_det.groupby(["sucursal_id", "producto_id", "semana_inicio"], as_index=False)[
        "cantidad"
    ].sum().rename(columns={"cantidad": "unidades"})

    inv = inventario.copy()
    inv["fecha_dt"] = pd.to_datetime(inv["fecha"])
    inv = inv[inv["fecha_dt"] <= fc_ts]
    inv["semana_inicio"] = _inicio_semana(inv["fecha_dt"])
    inv["existencias"] = pd.to_numeric(inv["existencias"], errors="coerce").fillna(0)
    inv_sem = inv.groupby(["sucursal_id", "producto_id", "semana_inicio"], as_index=False)[
        "existencias"
    ].min().rename(columns={"existencias": "existencias_foto"})

    epi = reporte_epi.copy()
    epi["semana_inicio"] = pd.to_datetime(epi["semana_inicio"]).dt.normalize()
    epi = epi[epi["semana_inicio"] <= fc_ts]
    epi["casos_ira"] = pd.to_numeric(epi["casos_ira"], errors="coerce").fillna(0.0)
    epi_sem = epi.groupby(["region", "semana_inicio"], as_index=False)["casos_ira"].mean()

    panel = (
        panel.merge(ventas_sem, on=["sucursal_id", "producto_id", "semana_inicio"], how="left")
        .merge(inv_sem, on=["sucursal_id", "producto_id", "semana_inicio"], how="left")
        .merge(epi_sem, on=["region", "semana_inicio"], how="left")
        .sort_values(["producto_id", "sucursal_id", "semana_inicio"])
        .reset_index(drop=True)
    )
    panel["unidades"] = panel["unidades"].fillna(0.0).astype(float)
    panel["casos_ira"] = panel["casos_ira"].fillna(0.0).astype(float)
    panel["precio_venta"] = pd.to_numeric(panel["precio_venta"], errors="coerce").fillna(0.0).astype(float)
    panel["costo"] = pd.to_numeric(panel["costo"], errors="coerce").fillna(0.0).astype(float)

    # Promociones activas por semana
    panel["descuento_promo"] = 0.0
    if not promocion.empty:
        promos = promocion.copy()
        promos["fecha_inicio"] = pd.to_datetime(promos["fecha_inicio"]).dt.normalize()
        promos["fecha_fin"] = pd.to_datetime(promos["fecha_fin"]).dt.normalize()
        promos["descuento_pct"] = pd.to_numeric(promos["descuento_pct"], errors="coerce").fillna(0.0)
        promos["cat_norm"] = _normalizar_texto(promos["categoria"].fillna(""))
        for _, pr in promos.iterrows():
            mask = (pr["fecha_inicio"] <= panel["semana_inicio"] + pd.Timedelta(days=6)) & (
                pr["fecha_fin"] >= panel["semana_inicio"]
            )
            if pd.notna(pr["sucursal_id"]):
                mask &= panel["sucursal_id"] == int(pr["sucursal_id"])
            if pd.notna(pr["producto_id"]):
                mask &= panel["producto_id"] == int(pr["producto_id"])
            elif pr["cat_norm"]:
                mask &= panel["cat_norm"] == pr["cat_norm"]
            panel.loc[mask, "descuento_promo"] = np.maximum(
                panel.loc[mask, "descuento_promo"], float(pr["descuento_pct"])
            )

    # Eventos de cierre / remodelacion
    panel["sucursal_abierta"] = 1.0
    if not evento_sucursal.empty:
        evs = evento_sucursal.copy()
        evs["tipo_norm"] = evs["tipo"].astype(str).str.lower().str.strip()
        evs = evs[evs["tipo_norm"].isin(["cierre_temporal", "remodelacion"])]
        evs["fecha_inicio"] = pd.to_datetime(evs["fecha_inicio"]).dt.normalize()
        evs["fecha_fin"] = pd.to_datetime(evs["fecha_fin"], errors="coerce").dt.normalize().fillna(fc_ts)
        for _, ev in evs.iterrows():
            mask = (
                (panel["sucursal_id"] == int(ev["sucursal_id"]))
                & (ev["fecha_inicio"] <= panel["semana_inicio"] + pd.Timedelta(days=6))
                & (ev["fecha_fin"] >= panel["semana_inicio"])
            )
            panel.loc[mask, "sucursal_abierta"] = 0.0

    # Variables rezagadas estrictamente causales
    grp = panel.groupby(["producto_id", "sucursal_id"], group_keys=False)
    panel["lag_1"] = grp["unidades"].shift(1)
    panel["lag_2"] = grp["unidades"].shift(2)
    panel["ma_4"] = grp["unidades"].transform(lambda s: s.shift(1).rolling(4, min_periods=1).mean())
    panel["semana_anio"] = panel["semana_inicio"].dt.isocalendar().week.astype(float)
    panel["en_promo"] = (panel["descuento_promo"] > 0).astype(float)
    panel["casos_ira_lag1"] = grp["casos_ira"].shift(1).fillna(panel["casos_ira"]).astype(float)
    panel["stock_lag1"] = grp["existencias_foto"].ffill().shift(1)
    panel["sin_stock"] = (panel["stock_lag1"] == 0).astype(float)

    panel["principio_norm"] = _normalizar_texto(panel["principio_activo"])
    marca_disp = (
        panel[
            (panel["tipo_lab"].astype(str).str.lower() == "marca")
            & (~panel["principio_norm"].isin(["no aplica", "n/a", ""]))
        ]
        .groupby(["principio_norm", "sucursal_id", "semana_inicio"])["sin_stock"]
        .max()
        .rsub(1.0)
        .rename("marca_disponible")
    )
    panel = panel.merge(marca_disp, on=["principio_norm", "sucursal_id", "semana_inicio"], how="left")
    panel["marca_disponible"] = panel["marca_disponible"].fillna(1.0)
    return panel


def ejecutar_etapa_pronostico(
    tablas_limpias: Mapping[str, pd.DataFrame],
    config: ConfiguracionPipeline,
) -> tuple[ResultadoEtapaPronostico, dict[str, Any]]:
    """Ejecuta analisis de quiebres, comparacion de modelos, pronostico y decisiones comerciales."""
    venta = tablas_limpias["venta"].copy()
    detalle_venta = tablas_limpias["detalle_venta"].copy()
    producto = tablas_limpias["producto"].copy()
    sucursal = tablas_limpias["sucursal"].copy()
    laboratorio = tablas_limpias["laboratorio"].copy()
    inventario = tablas_limpias["inventario"].copy()
    abastecimiento = tablas_limpias["abastecimiento"].copy()
    promocion = tablas_limpias["promocion"].copy()
    reporte_epi = tablas_limpias["reporte_epidemiologico"].copy()
    evento_sucursal = tablas_limpias["evento_sucursal"].copy()

    venta["fecha_dt"] = pd.to_datetime(venta["fecha"])
    if venta["fecha_dt"].dropna().empty:
        raise ValueError("No existen ventas validas para ejecutar el modulo de pronostico.")

    min_venta = venta["fecha_dt"].min().normalize()
    max_venta = venta["fecha_dt"].max().normalize()

    fc_ts = min(pd.Timestamp(config.fecha_corte), max_venta) if config.fecha_corte else max_venta
    fi_ts = max(pd.Timestamp(config.fecha_inicio), min_venta) if config.fecha_inicio else min_venta
    if fi_ts > fc_ts:
        raise ValueError(
            f"La ventana efectiva de pronostico esta vacia: inicio={fi_ts.date()}, corte={fc_ts.date()}."
        )

    venta_vent = venta[(venta["fecha_dt"].dt.normalize() >= fi_ts) & (venta["fecha_dt"].dt.normalize() <= fc_ts)].copy()
    venta_vent["semana_inicio"] = _inicio_semana(venta_vent["fecha_dt"])

    ventas_det = (
        venta_vent[["venta_id", "sucursal_id", "semana_inicio"]]
        .merge(detalle_venta[["venta_id", "producto_id", "cantidad", "precio_unitario", "descuento"]], on="venta_id", how="inner")
        .merge(producto[["producto_id", "categoria"]], on="producto_id", how="inner")
    )
    ventas_det["cantidad"] = pd.to_numeric(ventas_det["cantidad"], errors="coerce").fillna(0.0)
    ventas_det["precio_unitario"] = pd.to_numeric(ventas_det["precio_unitario"], errors="coerce").fillna(0.0)
    ventas_det["descuento"] = pd.to_numeric(ventas_det["descuento"], errors="coerce").fillna(0.0)
    ventas_det["monto_neto"] = (
        ventas_det["cantidad"] * ventas_det["precio_unitario"] * (1.0 - ventas_det["descuento"] / 100.0)
    )
    ventas_det["cat_norm"] = _normalizar_texto(ventas_det["categoria"])

    semanas_venta = pd.DataFrame({"semana_inicio": sorted(venta_vent["semana_inicio"].unique())})

    # 1. Cuatro analisis de quiebres con sus graficas
    graficas: dict[str, str] = {}
    q_gripe, g_gripe = _analizar_quiebre_gripe(
        ventas_det, sucursal, reporte_epi, fi_ts, fc_ts, config.generar_reportes
    )
    if g_gripe:
        graficas["quiebre_gripe"] = g_gripe

    q_desabasto, g_desabasto = _analizar_quiebre_desabasto(
        ventas_det, producto, laboratorio, inventario, abastecimiento, semanas_venta, fi_ts, fc_ts, config.generar_reportes
    )
    if g_desabasto:
        graficas["quiebre_desabasto"] = g_desabasto

    q_promo, g_promo = _analizar_quiebre_promociones(
        ventas_det, producto, promocion, semanas_venta, config.generar_reportes
    )
    if g_promo:
        graficas["quiebre_promociones"] = g_promo

    q_sucursal, g_sucursal = _analizar_quiebre_sucursal(
        ventas_det, sucursal, evento_sucursal, semanas_venta, fc_ts, config.generar_reportes
    )
    if g_sucursal:
        graficas["quiebre_sucursal"] = g_sucursal

    # 2. Panel semanal y division temporal estricta
    df_panel = _construir_panel_semanal(
        ventas_det, sucursal, producto, laboratorio, inventario, reporte_epi, promocion, evento_sucursal, fi_ts, fc_ts
    )
    semanas_unicas = sorted(df_panel["semana_inicio"].unique())
    horizonte = config.horizonte_semanas
    if len(semanas_unicas) <= horizonte + 3:
        raise ValueError(
            f"Historial insuficiente ({len(semanas_unicas)} semanas) para validar un horizonte de {horizonte} semanas."
        )

    semanas_test = semanas_unicas[-horizonte:]
    semana_fin_train = semanas_unicas[-horizonte - 1]

    def _preparar_ventana_eval(df_p: pd.DataFrame, fin_tr: pd.Timestamp, sems_ev: list[pd.Timestamp]):
        tr = df_p[(df_p["semana_inicio"] <= fin_tr) & df_p["lag_2"].notna()].copy()
        hist = df_p[df_p["semana_inicio"] <= fin_tr].copy()
        ev = df_p[df_p["semana_inicio"].isin(sems_ev)].copy()
        # Congelar casos_ira y marca_disponible al cierre de entrenamiento para evitar fuga
        ult = (
            hist.sort_values("semana_inicio")
            .groupby(["producto_id", "sucursal_id"])
            .last()[["casos_ira", "marca_disponible", "unidades"]]
        )
        ev_sim = ev.drop(columns=["casos_ira_lag1", "marca_disponible"]).merge(
            ult[["casos_ira", "marca_disponible"]].rename(columns={"casos_ira": "casos_ira_lag1"}),
            on=["producto_id", "sucursal_id"],
            how="left",
        )
        ev_sim["marca_disponible"] = ev_sim["marca_disponible"].fillna(1.0)
        ev_sim["sin_stock"] = 0.0
        return tr, hist, ev, ev_sim, ult

    # Seleccion de modelo sin fuga temporal usando ventana interna previa a test cuando modelo == 'auto'
    if config.modelo_pronostico == "auto" and len(semanas_unicas) >= 2 * horizonte + 5:
        semanas_sel = semanas_unicas[-2 * horizonte : -horizonte]
        fin_train_sel = semanas_unicas[-2 * horizonte - 1]
        tr_sel, hist_sel, _ev_sel, ev_sel_sim, _ = _preparar_ventana_eval(df_panel, fin_train_sel, semanas_sel)
        modelos_sel = _crear_modelos_regresion(config.semilla)
        rmse_sel: dict[str, float] = {}
        for clave, pipe in modelos_sel.items():
            pipe.fit(tr_sel[FEATURES], tr_sel["unidades"])
            pred_s = _pronosticar_recursivo(pipe, hist_sel, ev_sel_sim)
            rmse_sel[clave] = float(root_mean_squared_error(pred_s["unidades"], pred_s["prediccion"]))
        modelo_activo = min(rmse_sel, key=rmse_sel.get)
    else:
        modelo_activo = config.modelo_pronostico

    df_train, df_hist_val, df_test, df_test_sim, ult_val = _preparar_ventana_eval(
        df_panel, semana_fin_train, semanas_test
    )

    # 3. Entrenamiento y evaluacion imparcial en ventana test contra 2 lineas base
    modelos_val = _crear_modelos_regresion(config.semilla)
    preds_val: dict[str, pd.DataFrame] = {}
    for clave, pipe in modelos_val.items():
        pipe.fit(df_train[FEATURES], df_train["unidades"])
        preds_val[clave] = _pronosticar_recursivo(pipe, df_hist_val, df_test_sim)

    base_ma4 = (
        df_hist_val.sort_values("semana_inicio")
        .groupby(["producto_id", "sucursal_id"])["unidades"]
        .apply(lambda s: s.tail(4).mean())
        .rename("prediccion")
    )
    base_t1 = ult_val["unidades"].astype(float).rename("prediccion")
    preds_val["linea_base_ma4"] = df_test.merge(base_ma4, on=["producto_id", "sucursal_id"])
    preds_val["linea_base_sem_ant"] = df_test.merge(base_t1, on=["producto_id", "sucursal_id"])

    tabla_metricas = (
        pd.DataFrame(
            [
                {
                    "clave": k,
                    "modelo": NOMBRES_MODELOS[k],
                    "es_ml": not k.startswith("linea_base_"),
                    "MAE": round(float(mean_absolute_error(d["unidades"], d["prediccion"])), 4),
                    "RMSE": round(float(root_mean_squared_error(d["unidades"], d["prediccion"])), 4),
                }
                for k, d in preds_val.items()
            ]
        )
        .sort_values("RMSE")
        .reset_index(drop=True)
    )

    if modelo_activo == "auto":
        modelo_activo = str(tabla_metricas.loc[tabla_metricas["es_ml"], "clave"].iloc[0])
    tabla_metricas["elegido"] = tabla_metricas["clave"] == modelo_activo

    pipe_sel = modelos_val[modelo_activo]
    nombres_f = [n.split("__", 1)[-1] for n in pipe_sel.named_steps["pre"].get_feature_names_out()]
    reg = pipe_sel.named_steps["reg"]
    pesos = reg.feature_importances_ if hasattr(reg, "feature_importances_") else np.abs(reg.coef_)
    suma_pesos = float(np.sum(pesos)) or 1.0
    df_imp = (
        pd.DataFrame({"variable": nombres_f, "peso_pct": np.round(pesos / suma_pesos * 100.0, 2)})
        .sort_values("peso_pct", ascending=False)
        .head(10)
    )

    if config.generar_reportes:
        fig, axes = plt.subplots(1, 2, figsize=(12, 4.0))
        axes[0].barh(tabla_metricas["modelo"], tabla_metricas["RMSE"], color="#1f77b4", alpha=0.85, label="RMSE")
        axes[0].barh(tabla_metricas["modelo"], tabla_metricas["MAE"], height=0.45, color="#ff7f0e", alpha=0.85, label="MAE")
        axes[0].invert_yaxis()
        axes[0].set_title("MAE y RMSE en validacion temporal")
        axes[0].legend()
        axes[0].grid(True, axis="x", alpha=0.25)

        axes[1].barh(df_imp["variable"].iloc[::-1], df_imp["peso_pct"].iloc[::-1], color="#2ca02c", alpha=0.85)
        axes[1].set_title(f"Variables mas influyentes ({NOMBRES_MODELOS[modelo_activo]})")
        axes[1].set_xlabel("Peso relativo (%)")
        axes[1].grid(True, axis="x", alpha=0.25)
        fig.tight_layout()
        graficas["comparacion_regresion"] = _figura_a_base64(fig)

    # 4. Pronostico futuro reentrenado con todo el historial <= fecha_corte_efectiva
    ultima_semana = semanas_unicas[-1]
    semanas_futuras = [ultima_semana + pd.Timedelta(days=7 * h) for h in range(1, horizonte + 1)]

    modelo_final = _crear_modelos_regresion(config.semilla)[modelo_activo]
    df_fit_full = df_panel[df_panel["lag_2"].notna()]
    modelo_final.fit(df_fit_full[FEATURES], df_fit_full["unidades"])

    promos_fut = promocion.copy()
    if not promos_fut.empty:
        promos_fut["fecha_inicio"] = pd.to_datetime(promos_fut["fecha_inicio"]).dt.normalize()
        promos_fut["fecha_fin"] = pd.to_datetime(promos_fut["fecha_fin"]).dt.normalize()
        promos_fut["descuento_pct"] = pd.to_numeric(promos_fut["descuento_pct"], errors="coerce").fillna(0.0)
        promos_fut = promos_fut[promos_fut["fecha_fin"] >= fc_ts]

    eventos_fut = evento_sucursal.copy()
    if not eventos_fut.empty:
        eventos_fut["tipo_norm"] = eventos_fut["tipo"].astype(str).str.lower().str.strip()
        eventos_fut = eventos_fut[eventos_fut["tipo_norm"].isin(["cierre_temporal", "remodelacion"])]
        eventos_fut["fecha_inicio"] = pd.to_datetime(eventos_fut["fecha_inicio"]).dt.normalize()
        eventos_fut["fecha_fin"] = pd.to_datetime(eventos_fut["fecha_fin"], errors="coerce").dt.normalize()
        eventos_fut = eventos_fut[eventos_fut["fecha_fin"].isna() | (eventos_fut["fecha_fin"] >= fc_ts)]

    base_ult = (
        df_panel[df_panel["semana_inicio"] == ultima_semana][
            [
                "producto_id",
                "producto",
                "categoria",
                "principio_activo",
                "tipo_lab",
                "precio_venta",
                "costo",
                "requiere_receta",
                "sucursal_id",
                "sucursal",
                "region",
                "estado_sucursal",
                "casos_ira",
                "marca_disponible",
            ]
        ]
        .drop_duplicates(["producto_id", "sucursal_id"])
    )

    bloques: list[pd.DataFrame] = []
    for sem_f in semanas_futuras:
        b = base_ult.copy()
        b["semana_inicio"] = sem_f
        b["semana_anio"] = float(sem_f.isocalendar().week)
        b["casos_ira_lag1"] = b["casos_ira"].astype(float)
        b["sin_stock"] = 0.0
        b["descuento_promo"] = 0.0
        for _, pr in promos_fut.iterrows():
            if pr["fecha_inicio"] <= sem_f + pd.Timedelta(days=6) and pr["fecha_fin"] >= sem_f:
                mask = pd.Series(True, index=b.index)
                if pd.notna(pr["sucursal_id"]):
                    mask &= b["sucursal_id"] == int(pr["sucursal_id"])
                if pd.notna(pr["producto_id"]):
                    mask &= b["producto_id"] == int(pr["producto_id"])
                elif pd.notna(pr["categoria"]):
                    mask &= _normalizar_texto(b["categoria"]) == _normalizar_texto(pd.Series([pr["categoria"]])).iloc[0]
                b.loc[mask, "descuento_promo"] = np.maximum(b.loc[mask, "descuento_promo"], float(pr["descuento_pct"]))
        b["en_promo"] = (b["descuento_promo"] > 0).astype(float)
        b["sucursal_abierta"] = (b["estado_sucursal"].astype(str).str.lower() == "abierta").astype(float)
        for _, ev in eventos_fut.iterrows():
            fin_ev = ev["fecha_fin"] if pd.notna(ev["fecha_fin"]) else pd.Timestamp("2999-12-31")
            if ev["fecha_inicio"] <= sem_f + pd.Timedelta(days=6) and fin_ev >= sem_f:
                b.loc[b["sucursal_id"] == int(ev["sucursal_id"]), "sucursal_abierta"] = 0.0
        bloques.append(b)

    df_pronostico = _pronosticar_recursivo(modelo_final, df_panel, pd.concat(bloques, ignore_index=True))

    resumen_pron = (
        df_pronostico.pivot_table(index="sucursal", columns="semana_inicio", values="prediccion", aggfunc="sum")
        .round(1)
        .reset_index()
    )
    resumen_pron.columns = [
        c if isinstance(c, str) else pd.Timestamp(c).strftime("%Y-%m-%d") for c in resumen_pron.columns
    ]
    cols_sem_str = [c for c in resumen_pron.columns if c != "sucursal"]
    resumen_pron["total_horizonte"] = resumen_pron[cols_sem_str].sum(axis=1).round(1)

    if config.generar_reportes:
        hist_p = (
            df_panel[df_panel["semana_inicio"] >= ultima_semana - pd.Timedelta(days=7 * 15)]
            .groupby(["sucursal", "semana_inicio"], as_index=False)["unidades"]
            .sum()
        )
        pron_p = df_pronostico.groupby(["sucursal", "semana_inicio"], as_index=False)["prediccion"].sum()
        sucs_p = sorted(hist_p["sucursal"].unique())
        filas_p = max(1, (len(sucs_p) + 1) // 2)
        fig, axes = plt.subplots(filas_p, 2, figsize=(12, 3.2 * filas_p), sharex=True, squeeze=False)
        for ax, suc in zip(axes.flat, sucs_p):
            h_s = hist_p[hist_p["sucursal"] == suc]
            p_s = pron_p[pron_p["sucursal"] == suc]
            ax.plot(h_s["semana_inicio"], h_s["unidades"], marker="o", ms=2.5, color="#1f77b4", label="Historico real")
            ax.plot(
                [h_s["semana_inicio"].iloc[-1]] + list(p_s["semana_inicio"]),
                [h_s["unidades"].iloc[-1]] + list(p_s["prediccion"]),
                marker="s",
                ms=3.5,
                ls="--",
                color="#2ca02c",
                label=f"Pronostico {horizonte} sem",
            )
            ax.axvline(ultima_semana, ls=":", color="#d62728")
            ax.set_title(suc, fontweight="bold")
            ax.set_ylabel("Unidades / sem")
            _formatear_eje_fecha(ax)
        for ax in axes.flat[len(sucs_p) :]:
            ax.set_visible(False)
        axes.flat[0].legend(loc="upper left", fontsize=8)
        fig.suptitle(f"Historico reciente y pronostico ({horizonte} semanas, {NOMBRES_MODELOS[modelo_activo]})", fontweight="bold")
        fig.tight_layout()
        graficas["pronostico_demanda"] = _figura_a_base64(fig)

    # 5. Tabla de compras y decisiones comerciales justificadas con datos
    inv_corte = inventario.copy()
    inv_corte["fecha_dt"] = pd.to_datetime(inv_corte["fecha"])
    inv_corte = inv_corte[inv_corte["fecha_dt"] <= fc_ts].sort_values("fecha_dt")
    inv_actual = inv_corte.groupby(["producto_id", "sucursal_id"], as_index=False).last()[
        ["producto_id", "sucursal_id", "existencias"]
    ]

    tabla_compras = (
        df_pronostico.groupby(
            [
                "sucursal_id",
                "sucursal",
                "estado_sucursal",
                "producto_id",
                "producto",
                "categoria",
                "principio_activo",
                "tipo_lab",
                "precio_venta",
                "costo",
                "requiere_receta",
            ],
            as_index=False,
        )
        .agg(demanda_horizonte=("prediccion", "sum"))
        .merge(inv_actual, on=["producto_id", "sucursal_id"], how="left")
    )
    tabla_compras["existencias"] = pd.to_numeric(tabla_compras["existencias"], errors="coerce").fillna(0).astype(int)
    tabla_compras["demanda_horizonte"] = tabla_compras["demanda_horizonte"].round(1)
    tabla_compras["stock_seguridad"] = np.ceil(
        tabla_compras["demanda_horizonte"] * config.factor_stock_seguridad
    ).astype(int)
    tabla_compras["cantidad_a_pedir"] = np.where(
        tabla_compras["estado_sucursal"].astype(str).str.lower() == "abierta",
        np.maximum(
            0,
            np.ceil(tabla_compras["demanda_horizonte"]).astype(int)
            + tabla_compras["stock_seguridad"]
            - tabla_compras["existencias"],
        ),
        0,
    )
    tabla_compras["costo_pedido_q"] = (tabla_compras["cantidad_a_pedir"] * tabla_compras["costo"]).round(2)
    tabla_compras = tabla_compras.sort_values(["cantidad_a_pedir", "demanda_horizonte"], ascending=[False, False]).reset_index(
        drop=True
    )

    pedidos = tabla_compras[tabla_compras["cantidad_a_pedir"] > 0]
    inversion_total = round(float(pedidos["costo_pedido_q"].sum()), 2)

    decisiones: list[dict[str, Any]] = []

    # Decision 1: producto mas correlacionado con casos IRA
    filas_corr = []
    for keys, g in df_panel.groupby(["producto_id", "producto", "categoria", "precio_venta", "costo"]):
        corr = float(g["unidades"].corr(g["casos_ira"])) if g["unidades"].std() > 0 and g["casos_ira"].std() > 0 else 0.0
        filas_corr.append(
            {
                "producto_id": keys[0],
                "producto": keys[1],
                "categoria": keys[2],
                "precio_venta": float(keys[3]),
                "costo": float(keys[4]),
                "corr_ira": corr,
            }
        )
    if filas_corr:
        d1 = max(filas_corr, key=lambda item: item["corr_ira"])
        m1 = ((d1["precio_venta"] - d1["costo"]) / d1["precio_venta"] * 100.0) if d1["precio_venta"] > 0 else 0.0
        decisiones.append(
            {
                "decision": "1. No descontar producto con traccion por brote IRA",
                "objetivo": f"{d1['producto']} ({d1['categoria']})",
                "accion": f"Mantener precio regular de Q{d1['precio_venta']:.2f} (0% descuento).",
                "justificacion": f"Mayor correlacion con casos de IRA (r = {d1['corr_ira']:.3f}); protege un margen bruto de {m1:.1f}%.",
            }
        )

    # Decision 2: sustitucion marca vs generico ante fallos de abastecimiento
    cat_p = tabla_compras[["producto_id", "producto", "principio_activo", "tipo_lab", "precio_venta", "costo"]].drop_duplicates(
        "producto_id"
    ).copy()
    cat_p["pa_norm"] = _normalizar_texto(cat_p["principio_activo"])
    cat_p = cat_p[~cat_p["pa_norm"].isin(["no aplica", "n/a", ""])]
    pares_mg = cat_p[cat_p["tipo_lab"].astype(str).str.lower() == "marca"].merge(
        cat_p[cat_p["tipo_lab"].astype(str).str.lower() == "generico"],
        on="pa_norm",
        suffixes=("_m", "_g"),
    )
    abast_corte = abastecimiento.copy()
    abast_corte["fecha_dt"] = pd.to_datetime(abast_corte["fecha_pedido"])
    abast_corte = abast_corte[
        (abast_corte["fecha_dt"] <= fc_ts)
        & (abast_corte["estado"].astype(str).str.lower().isin(["no_surtido", "parcial"]))
    ]
    fallos = abast_corte.groupby("producto_id", as_index=False).size().rename(columns={"size": "fallos"})
    if not pares_mg.empty:
        pares_mg = pares_mg.merge(fallos, left_on="producto_id_m", right_on="producto_id", how="left").fillna({"fallos": 0})
        d2 = pares_mg.sort_values("fallos", ascending=False).iloc[0]
        mg_g = ((d2["precio_venta_g"] - d2["costo_g"]) / d2["precio_venta_g"] * 100.0) if d2["precio_venta_g"] > 0 else 0.0
        mg_m = ((d2["precio_venta_m"] - d2["costo_m"]) / d2["precio_venta_m"] * 100.0) if d2["precio_venta_m"] > 0 else 0.0
        decisiones.append(
            {
                "decision": "2. Reforzar generico ante riesgo de desabasto de marca",
                "objetivo": f"{d2['producto_g']} vs {d2['producto_m']} ({d2['principio_activo_m']})",
                "accion": f"Priorizar {d2['producto_g']} a Q{d2['precio_venta_g']:.2f} sin descuento y suspender promos de la marca.",
                "justificacion": f"{d2['producto_m']} registra {int(d2['fallos'])} pedidos fallidos; el generico ofrece mayor margen ({mg_g:.1f}% vs {mg_m:.1f}%).",
            }
        )

    # Decision 3: promocion tactica en producto OTC con mayor sobrestock
    otc = tabla_compras[~tabla_compras["requiere_receta"].astype(bool)].copy()
    if not otc.empty:
        otc["exceso_uds"] = otc["existencias"] - (otc["demanda_horizonte"] + otc["stock_seguridad"])
        otc["capital_exceso_q"] = otc["exceso_uds"] * otc["costo"]
        d3 = otc.sort_values("capital_exceso_q", ascending=False).iloc[0]
        p_promo = float(d3["precio_venta"]) * 0.85
        ganancia = p_promo - float(d3["costo"])
        decisiones.append(
            {
                "decision": "3. Promocion de rotacion en sobrestock sin receta (OTC)",
                "objetivo": f"{d3['producto']} en {d3['sucursal']}",
                "accion": f"Aplicar 15% de descuento temporal (Q{p_promo:.2f}) y pausar compras (pedir 0 uds).",
                "justificacion": f"Existencias de {int(d3['existencias'])} uds frente a {d3['demanda_horizonte']:.1f} uds pronosticadas (Q{d3['capital_exceso_q']:.2f} inmovilizados) con ganancia de Q{ganancia:.2f}/ud.",
            }
        )

    cols_compras = [
        "sucursal",
        "producto",
        "tipo_lab",
        "demanda_horizonte",
        "existencias",
        "stock_seguridad",
        "cantidad_a_pedir",
        "costo_pedido_q",
    ]
    salida = ResultadoEtapaPronostico(
        fecha_inicio_efectiva=fi_ts.date(),
        fecha_corte_efectiva=fc_ts.date(),
        semana_fin_train=pd.Timestamp(semana_fin_train).date(),
        semanas_test=tuple(pd.Timestamp(s).date() for s in semanas_test),
        modelo_activo=modelo_activo,
        nombre_modelo_activo=NOMBRES_MODELOS[modelo_activo],
        defensa_modelo=DEFENSA_MODELOS[modelo_activo],
        quiebres_gripe=_df_a_registros(q_gripe),
        quiebres_desabasto=_df_a_registros(q_desabasto),
        quiebres_promo=_df_a_registros(q_promo),
        quiebres_sucursal=_df_a_registros(q_sucursal),
        tabla_metricas=_df_a_registros(tabla_metricas),
        importancia_variables=_df_a_registros(df_imp),
        resumen_pronostico_sucursal=_df_a_registros(resumen_pron),
        tabla_compras=_df_a_registros(tabla_compras[cols_compras]),
        inversion_total_compras_q=inversion_total,
        decisiones_comerciales=decisiones,
        graficas_base64=graficas,
    )

    fila_sel = tabla_metricas[tabla_metricas["clave"] == modelo_activo].iloc[0]
    detalle = {
        "modelo_activo": modelo_activo,
        "mae": float(fila_sel["MAE"]),
        "rmse": float(fila_sel["RMSE"]),
        "ordenes_compra": int(len(pedidos)),
        "inversion_total_q": inversion_total,
        "quiebres_detectados": {
            "gripe": len(salida.quiebres_gripe),
            "desabasto": len(salida.quiebres_desabasto),
            "promociones": len(salida.quiebres_promo),
            "sucursal": len(salida.quiebres_sucursal),
        },
    }
    return salida, detalle
