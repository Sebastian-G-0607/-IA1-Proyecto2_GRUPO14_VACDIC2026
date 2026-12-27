"""Configuracion externa y validacion previa de parametros del pipeline."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from dotenv import dotenv_values

MODELOS_PRONOSTICO_VALIDOS: tuple[str, ...] = (
    "auto",
    "ridge",
    "poisson",
    "random_forest",
    "gradient_boosting",
)

CLASIFICADORES_ABANDONO_VALIDOS: tuple[str, ...] = (
    "regresion_logistica",
    "arbol_decision",
    "bosque_aleatorio",
)

ALGORITMOS_REGLAS_VALIDOS: tuple[str, ...] = (
    "fpgrowth",
    "apriori",
)

_PATRON_FECHA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PATRON_IDENT_SQL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ErrorConfiguracionPipeline(ValueError):
    """Error lanzado cuando la configuracion del pipeline es invalida o incompleta."""


def _raiz_repositorio() -> Path:
    """Devuelve la raiz del repositorio de forma relativa a este paquete."""
    return Path(__file__).resolve().parents[3]


def _resolver_ruta(valor: str | Path, base: Path) -> Path:
    ruta = Path(valor).expanduser()
    if ruta.is_absolute():
        return ruta
    return (base / ruta).resolve()


def _parsear_fecha_opcional(valor: Any, nombre: str) -> date | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    if not _PATRON_FECHA_ISO.fullmatch(texto):
        raise ErrorConfiguracionPipeline(
            f"El parametro '{nombre}' debe tener formato YYYY-MM-DD (recibido: {texto!r})."
        )
    try:
        return date.fromisoformat(texto)
    except ValueError as exc:
        raise ErrorConfiguracionPipeline(
            f"El parametro '{nombre}' no corresponde a una fecha valida: {texto!r}."
        ) from exc


def _parsear_lista_fechas(valor: Any, nombre: str) -> tuple[date, ...]:
    if valor is None:
        return ()
    if isinstance(valor, (list, tuple)):
        elementos = [str(item).strip() for item in valor if str(item).strip()]
    else:
        texto = str(valor).strip()
        if not texto:
            return ()
        elementos = [parte.strip() for parte in texto.split(",") if parte.strip()]

    fechas: list[date] = []
    for item in elementos:
        parsed = _parsear_fecha_opcional(item, nombre)
        if parsed is not None:
            fechas.append(parsed)
    return tuple(fechas)


def _parsear_entero(valor: Any, nombre: str) -> int:
    if isinstance(valor, bool):
        raise ErrorConfiguracionPipeline(f"El parametro '{nombre}' debe ser un entero valido.")
    try:
        if isinstance(valor, str):
            texto = valor.strip()
            if not texto:
                raise ValueError("vacio")
            return int(texto)
        if isinstance(valor, int):
            return valor
        if isinstance(valor, float) and valor.is_integer():
            return int(valor)
        raise ValueError("tipo invalido")
    except ValueError as exc:
        raise ErrorConfiguracionPipeline(
            f"El parametro '{nombre}' debe ser un numero entero (recibido: {valor!r})."
        ) from exc


def _parsear_flotante_opcional(valor: Any, nombre: str) -> float | None:
    if valor is None:
        return None
    if isinstance(valor, bool):
        raise ErrorConfiguracionPipeline(f"El parametro '{nombre}' debe ser un numero decimal.")
    if isinstance(valor, str) and not valor.strip():
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError) as exc:
        raise ErrorConfiguracionPipeline(
            f"El parametro '{nombre}' debe ser un numero decimal (recibido: {valor!r})."
        ) from exc
    if numero != numero or numero in (float("inf"), float("-inf")):
        raise ErrorConfiguracionPipeline(f"El parametro '{nombre}' debe ser un numero finito.")
    return numero


def _validar_dsn_postgresql(dsn: str) -> None:
    parsed = urlparse(dsn)
    if parsed.scheme not in {"postgresql", "postgres"}:
        raise ErrorConfiguracionPipeline(
            "La cadena de conexion PostgreSQL debe iniciar con 'postgresql://' o 'postgres://'."
        )
    if not parsed.hostname:
        raise ErrorConfiguracionPipeline(
            "La cadena de conexion PostgreSQL debe incluir un host valido."
        )
    if not parsed.path or parsed.path == "/":
        raise ErrorConfiguracionPipeline(
            "La cadena de conexion PostgreSQL debe incluir el nombre de la base de datos."
        )


def _construir_dsn_desde_partes(entorno: Mapping[str, str]) -> str | None:
    host = (entorno.get("DB_HOST") or entorno.get("PGHOST") or "").strip()
    base = (entorno.get("DB_NAME") or entorno.get("PGDATABASE") or "").strip()
    usuario = (entorno.get("DB_USER") or entorno.get("PGUSER") or "").strip()
    contrasena = (entorno.get("DB_PASSWORD") or entorno.get("PGPASSWORD") or "").strip()
    puerto = (entorno.get("DB_PORT") or entorno.get("PGPORT") or "5432").strip()
    if not (host and base and usuario):
        return None
    credenciales = f"{usuario}:{contrasena}@" if contrasena else f"{usuario}@"
    return f"postgresql://{credenciales}{host}:{puerto}/{base}"


@dataclass(frozen=True)
class ConfiguracionPipeline:
    """Parametros validados para una ejecucion completa del pipeline."""

    database_url: str | None = None
    db_schema: str = "farmacia"
    fuente_sql: Path | None = None
    fuente_csv_dir: Path | None = None
    fecha_inicio: date | None = None
    fecha_corte: date | None = None
    fechas_corte_train_abandono: tuple[date, ...] = ()
    fecha_corte_test_abandono: date | None = None
    horizonte_semanas: int = 4
    horizonte_abandono_dias: int = 60
    modelo_pronostico: str = "auto"
    clasificador_abandono: str = "bosque_aleatorio"
    umbral_abandono: float | None = None
    min_support: float = 0.01
    min_confidence: float = 0.20
    min_lift: float = 1.0
    algoritmo_reglas: str = "fpgrowth"
    factor_stock_seguridad: float = 0.25
    costo_retencion: float = 25.0
    margen_perdido: float = 150.0
    reportes_dir: Path = field(default_factory=lambda: _raiz_repositorio() / "ml-pipeline" / "reportes")
    models_dir: Path = field(default_factory=lambda: _raiz_repositorio() / "models")
    semilla: int = 42
    publicar_modelos: bool = True
    generar_reportes: bool = True

    def validar(self) -> None:
        """Valida consistencia de todos los parametros antes de ejecutar el pipeline."""
        errores: list[str] = []

        fuentes_activas = [
            nombre
            for nombre, valor in (
                ("database_url", self.database_url),
                ("fuente_sql", self.fuente_sql),
                ("fuente_csv_dir", self.fuente_csv_dir),
            )
            if valor is not None
        ]
        if not fuentes_activas:
            errores.append(
                "Debe configurar una fuente de datos: DATABASE_URL (o DB_HOST/DB_NAME/DB_USER), "
                "--sql-path o --csv-dir."
            )
        elif len(fuentes_activas) > 1:
            errores.append(
                f"Configure solo una fuente de datos a la vez; se encontraron: {', '.join(fuentes_activas)}."
            )

        if self.database_url is not None:
            try:
                _validar_dsn_postgresql(self.database_url)
            except ErrorConfiguracionPipeline as exc:
                errores.append(str(exc))

        if not _PATRON_IDENT_SQL.fullmatch(self.db_schema):
            errores.append(f"El esquema PostgreSQL '{self.db_schema}' no es un identificador valido.")

        if self.fuente_sql is not None and not self.fuente_sql.is_file():
            errores.append(f"No existe el archivo SQL indicado: {self.fuente_sql}")

        if self.fuente_csv_dir is not None and not self.fuente_csv_dir.is_dir():
            errores.append(f"No existe el directorio CSV indicado: {self.fuente_csv_dir}")

        if self.fecha_inicio and self.fecha_corte and self.fecha_inicio > self.fecha_corte:
            errores.append(
                f"fecha_inicio ({self.fecha_inicio}) no puede ser posterior a fecha_corte ({self.fecha_corte})."
            )

        if self.fechas_corte_train_abandono and self.fecha_corte_test_abandono:
            if any(f >= self.fecha_corte_test_abandono for f in self.fechas_corte_train_abandono):
                errores.append(
                    "Todas las fechas de corte de entrenamiento de abandono deben ser anteriores "
                    "a fecha_corte_test_abandono."
                )

        if not (1 <= self.horizonte_semanas <= 52):
            errores.append(
                f"horizonte_semanas debe estar entre 1 y 52 (recibido: {self.horizonte_semanas})."
            )

        if not (7 <= self.horizonte_abandono_dias <= 365):
            errores.append(
                f"horizonte_abandono_dias debe estar entre 7 y 365 (recibido: {self.horizonte_abandono_dias})."
            )

        if self.modelo_pronostico not in MODELOS_PRONOSTICO_VALIDOS:
            errores.append(
                f"modelo_pronostico invalido ({self.modelo_pronostico!r}). "
                f"Opciones: {', '.join(MODELOS_PRONOSTICO_VALIDOS)}."
            )

        if self.clasificador_abandono not in CLASIFICADORES_ABANDONO_VALIDOS:
            errores.append(
                f"clasificador_abandono invalido ({self.clasificador_abandono!r}). "
                f"Opciones: {', '.join(CLASIFICADORES_ABANDONO_VALIDOS)}."
            )

        if self.umbral_abandono is not None and not (0.0 < self.umbral_abandono < 1.0):
            errores.append(
                f"umbral_abandono debe ser estrictamente mayor que 0 y menor que 1 (recibido: {self.umbral_abandono})."
            )

        if not (0.0 < self.min_support <= 1.0):
            errores.append(
                f"min_support debe estar en el rango (0, 1] (recibido: {self.min_support})."
            )

        if not (0.0 < self.min_confidence <= 1.0):
            errores.append(
                f"min_confidence debe estar en el rango (0, 1] (recibido: {self.min_confidence})."
            )

        if self.min_lift < 1.0:
            errores.append(f"min_lift debe ser mayor o igual a 1.0 (recibido: {self.min_lift}).")

        if self.algoritmo_reglas not in ALGORITMOS_REGLAS_VALIDOS:
            errores.append(
                f"algoritmo_reglas invalido ({self.algoritmo_reglas!r}). "
                f"Opciones: {', '.join(ALGORITMOS_REGLAS_VALIDOS)}."
            )

        if not (0.0 <= self.factor_stock_seguridad <= 2.0):
            errores.append(
                f"factor_stock_seguridad debe estar entre 0.0 y 2.0 (recibido: {self.factor_stock_seguridad})."
            )

        if self.costo_retencion <= 0:
            errores.append("costo_retencion debe ser mayor que 0.")

        if self.margen_perdido <= 0:
            errores.append("margen_perdido debe ser mayor que 0.")

        if self.semilla < 0:
            errores.append(f"semilla debe ser un entero no negativo (recibido: {self.semilla}).")

        if errores:
            raise ErrorConfiguracionPipeline("Configuracion invalida:\n- " + "\n- ".join(errores))

    def resumen_seguro(self) -> dict[str, Any]:
        """Devuelve un resumen serializable sin exponer credenciales."""
        fuente = "postgresql"
        if self.fuente_sql is not None:
            fuente = f"sql:{self.fuente_sql.name}"
        elif self.fuente_csv_dir is not None:
            fuente = f"csv:{self.fuente_csv_dir.name}"
        elif self.database_url is not None:
            parsed = urlparse(self.database_url)
            fuente = f"postgresql://{parsed.hostname}:{parsed.port or 5432}{parsed.path}"

        raiz = _raiz_repositorio()

        def _ruta_portable(ruta: Path) -> str:
            try:
                return ruta.resolve().relative_to(raiz).as_posix()
            except ValueError:
                return ruta.name

        return {
            "fuente_datos": fuente,
            "db_schema": self.db_schema,
            "fecha_inicio": self.fecha_inicio.isoformat() if self.fecha_inicio else None,
            "fecha_corte": self.fecha_corte.isoformat() if self.fecha_corte else None,
            "horizonte_semanas": self.horizonte_semanas,
            "horizonte_abandono_dias": self.horizonte_abandono_dias,
            "modelo_pronostico": self.modelo_pronostico,
            "clasificador_abandono": self.clasificador_abandono,
            "umbral_abandono": self.umbral_abandono,
            "min_support": self.min_support,
            "min_confidence": self.min_confidence,
            "min_lift": self.min_lift,
            "algoritmo_reglas": self.algoritmo_reglas,
            "factor_stock_seguridad": self.factor_stock_seguridad,
            "reportes_dir": _ruta_portable(self.reportes_dir),
            "models_dir": _ruta_portable(self.models_dir),
            "semilla": self.semilla,
            "publicar_modelos": self.publicar_modelos,
            "generar_reportes": self.generar_reportes,
        }


def cargar_configuracion(
    *,
    overrides: Mapping[str, Any] | None = None,
    config_json: Path | None = None,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    base_dir: Path | None = None,
) -> ConfiguracionPipeline:
    """Carga y valida la configuracion con precedencia: overrides > environ > env_file > config_json > defaults."""
    raiz = base_dir or _raiz_repositorio()

    datos_json: dict[str, Any] = {}
    if config_json is not None:
        ruta_json = _resolver_ruta(config_json, raiz)
        if not ruta_json.is_file():
            raise ErrorConfiguracionPipeline(f"No existe el archivo de configuracion: {ruta_json}")
        try:
            datos_json = json.loads(ruta_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ErrorConfiguracionPipeline(
                f"El archivo de configuracion JSON esta mal formado: {exc}"
            ) from exc
        if not isinstance(datos_json, dict):
            raise ErrorConfiguracionPipeline("El archivo de configuracion JSON debe ser un objeto.")

    env_combinado: dict[str, str] = {}
    if env_file is not None:
        ruta_env = _resolver_ruta(env_file, raiz)
        if ruta_env.is_file():
            for clave, valor in dotenv_values(ruta_env).items():
                if valor is not None:
                    env_combinado[clave] = valor

    entorno_efectivo = os.environ if environ is None else environ
    for clave, valor in entorno_efectivo.items():
        if valor is not None:
            env_combinado[clave] = valor

    ov = dict(overrides or {})

    def obtener(clave_ov: str, *claves_env: str, por_defecto: Any = None) -> Any:
        if clave_ov in ov and ov[clave_ov] is not None and str(ov[clave_ov]).strip() != "":
            return ov[clave_ov]
        for clave_env in claves_env:
            val_env = env_combinado.get(clave_env)
            if val_env is not None and str(val_env).strip() != "":
                return val_env
        if clave_ov in datos_json and datos_json[clave_ov] is not None and str(datos_json[clave_ov]).strip() != "":
            return datos_json[clave_ov]
        return por_defecto

    fuente_sql_raw = obtener("fuente_sql", "PIPELINE_SQL_PATH")
    fuente_csv_raw = obtener("fuente_csv_dir", "PIPELINE_CSV_DIR")

    database_url = obtener("database_url", "DATABASE_URL", "DB_URL", "FARMACIA_DB_DSN")
    if database_url is None and fuente_sql_raw is None and fuente_csv_raw is None:
        database_url = _construir_dsn_desde_partes(env_combinado)

    # Si se especifico SQL o CSV explicitamente por override, ignorar DATABASE_URL heredada del entorno
    if ov.get("fuente_sql") or ov.get("fuente_csv_dir"):
        if not ov.get("database_url"):
            database_url = None
    elif ov.get("database_url"):
        if not ov.get("fuente_sql"):
            fuente_sql_raw = None
        if not ov.get("fuente_csv_dir"):
            fuente_csv_raw = None

    reportes_raw = obtener("reportes_dir", "REPORTES_DIR", por_defecto="ml-pipeline/reportes")
    models_raw = obtener("models_dir", "MODELS_DIR", por_defecto="models")

    umbral_raw = obtener("umbral_abandono", "UMBRAL_ABANDONO", por_defecto=None)
    publicar_modelos = ov.get("publicar_modelos")
    if publicar_modelos is None:
        publicar_modelos = bool(datos_json.get("publicar_modelos", True))
    generar_reportes = ov.get("generar_reportes")
    if generar_reportes is None:
        generar_reportes = bool(datos_json.get("generar_reportes", True))

    cfg = ConfiguracionPipeline(
        database_url=str(database_url).strip() if database_url else None,
        db_schema=str(obtener("db_schema", "DB_SCHEMA", "FARMACIA_DB_SCHEMA", por_defecto="farmacia")).strip(),
        fuente_sql=_resolver_ruta(fuente_sql_raw, raiz) if fuente_sql_raw else None,
        fuente_csv_dir=_resolver_ruta(fuente_csv_raw, raiz) if fuente_csv_raw else None,
        fecha_inicio=_parsear_fecha_opcional(obtener("fecha_inicio", "FECHA_INICIO"), "fecha_inicio"),
        fecha_corte=_parsear_fecha_opcional(obtener("fecha_corte", "FECHA_CORTE"), "fecha_corte"),
        fechas_corte_train_abandono=_parsear_lista_fechas(
            obtener("fechas_corte_train_abandono", "FECHAS_CORTE_TRAIN_ABANDONO"),
            "fechas_corte_train_abandono",
        ),
        fecha_corte_test_abandono=_parsear_fecha_opcional(
            obtener("fecha_corte_test_abandono", "FECHA_CORTE_TEST_ABANDONO"),
            "fecha_corte_test_abandono",
        ),
        horizonte_semanas=_parsear_entero(
            obtener("horizonte_semanas", "HORIZONTE_SEMANAS", por_defecto=4),
            "horizonte_semanas",
        ),
        horizonte_abandono_dias=_parsear_entero(
            obtener("horizonte_abandono_dias", "HORIZONTE_ABANDONO_DIAS", por_defecto=60),
            "horizonte_abandono_dias",
        ),
        modelo_pronostico=str(
            obtener("modelo_pronostico", "MODELO_PRONOSTICO", por_defecto="auto")
        ).strip().lower(),
        clasificador_abandono=str(
            obtener("clasificador_abandono", "CLASIFICADOR_ABANDONO", por_defecto="bosque_aleatorio")
        ).strip().lower(),
        umbral_abandono=_parsear_flotante_opcional(umbral_raw, "umbral_abandono"),
        min_support=float(
            _parsear_flotante_opcional(
                obtener("min_support", "REGLAS_MIN_SUPPORT", por_defecto=0.01),
                "min_support",
            )
            or 0.0
        ),
        min_confidence=float(
            _parsear_flotante_opcional(
                obtener("min_confidence", "REGLAS_MIN_CONFIDENCE", por_defecto=0.20),
                "min_confidence",
            )
            or 0.0
        ),
        min_lift=float(
            _parsear_flotante_opcional(
                obtener("min_lift", "REGLAS_MIN_LIFT", por_defecto=1.0),
                "min_lift",
            )
            or 0.0
        ),
        algoritmo_reglas=str(
            obtener("algoritmo_reglas", "REGLAS_ALGORITMO", por_defecto="fpgrowth")
        ).strip().lower(),
        factor_stock_seguridad=float(
            _parsear_flotante_opcional(
                obtener("factor_stock_seguridad", "FACTOR_STOCK_SEGURIDAD", por_defecto=0.25),
                "factor_stock_seguridad",
            )
            if obtener("factor_stock_seguridad", "FACTOR_STOCK_SEGURIDAD", por_defecto=0.25) is not None
            else 0.25
        ),
        costo_retencion=float(
            _parsear_flotante_opcional(
                obtener("costo_retencion", "COSTO_RETENCION", por_defecto=25.0),
                "costo_retencion",
            )
            or 0.0
        ),
        margen_perdido=float(
            _parsear_flotante_opcional(
                obtener("margen_perdido", "MARGEN_PERDIDO", por_defecto=150.0),
                "margen_perdido",
            )
            or 0.0
        ),
        reportes_dir=_resolver_ruta(reportes_raw, raiz),
        models_dir=_resolver_ruta(models_raw, raiz),
        semilla=_parsear_entero(
            obtener("semilla", "SEMILLA", "RANDOM_SEED", por_defecto=42),
            "semilla",
        ),
        publicar_modelos=bool(publicar_modelos),
        generar_reportes=bool(generar_reportes),
    )
    cfg.validar()
    return cfg
