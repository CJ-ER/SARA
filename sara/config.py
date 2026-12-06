"""Carga de configuración.

- config/sara.json: parámetros de funcionamiento (rúbrica, elecciones, límites...).
- config/modelos.json: catálogo de modelos y proveedores.
- .env: secretos (claves de API). Nunca se guardan en la base de datos ni en los logs.

Las variables de entorno tienen prioridad sobre .env, y algunas (SARA_*) sobre
los ficheros JSON.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parent.parent

DEFECTOS: dict[str, Any] = {
    "servidor": {"host": "127.0.0.1", "puerto": 8765, "abrir_navegador": True},
    "datos": {"ruta_bd": "data/sara.db", "ruta_logs": "data/logs"},
    "modo_demo": "auto",  # auto | siempre | nunca
    "tareas": {
        "min_trabajadoras": 2,
        "max_trabajadoras": 5,
        "jueza_tambien_trabaja": False,
        "max_rondas_correccion": 1,
        "timeout_s": 180,
        "max_tokens_respuesta": 4000,
        "max_tokens_evaluacion": 6000,
        "max_tokens_jueza": 8000,
        "temperatura": 0.4,
        "max_caracteres_peticion": 20000,
        "max_tareas_concurrentes": 3,
        "retencion_dias_defecto": 30,
        "presupuesto_tarea_usd": 0.10,
        "presupuesto_diario_usd": 2.0,
        "reintentos_jueza_json": 1,
    },
    "auditoria": {
        "rondas_investigacion": 5,
        "max_comandos_por_ia": 15,
        "max_comandos_por_ronda": 40,
        "max_caracteres_datos": 180000,
        "max_tokens_informe": 12000,
        "timeout_s": 480,
        "presupuesto_usd": 1.5,
    },
    "agente": {
        "max_pasos": 30,
        "max_trabajadoras": 3,
        "max_tokens_paso": 8000,
        "max_tokens_jueza": 8000,
        "max_caracteres_resultado": 6000,
        "max_caracteres_historial": 45000,
        "timeout_comando_s": 120,
        "presupuesto_usd": 0.5,
        "modo_defecto": "preguntar",
    },
    "rubrica": {
        "version": "rubrica-v1",
        "criterios": {
            "exactitud": {"peso": 0.35, "descripcion": "Afirmaciones correctas y ausencia de errores materiales."},
            "razonamiento": {"peso": 0.25, "descripcion": "Conclusiones compatibles con los pasos y premisas expuestos."},
            "cumplimiento": {"peso": 0.20, "descripcion": "Responde a lo solicitado, sin omisiones importantes."},
            "evidencias": {"peso": 0.15, "descripcion": "Fuentes, pruebas, cálculos o datos comprobables cuando proceda."},
            "claridad": {"peso": 0.05, "descripcion": "Organización, precisión y comprensión de la respuesta."},
        },
    },
    "eleccion": {
        "version_reglas": "reglas-v1",
        "hora": "00:00",
        "zona_horaria": "Europe/Madrid",
        "peso_metricas": 0.7,
        "peso_votos": 0.3,
        "pesos_metricas": {
            "deteccion": 0.25,
            "precision": 0.20,
            "justificacion": 0.15,
            "consistencia": 0.10,
            "calibracion": 0.20,
            "imparcialidad": 0.10,
        },
        "max_mandatos_consecutivos": 3,
        "calibracion_minima": 0.5,
        "ventana_dias": 14,
    },
    "aprendizaje": {
        "errores_consecutivos": 2,
        "ejercicios_recuperacion": 3,
        "umbral_aprobado": 0.67,
        "max_intentos": 3,
        "recuperacion_automatica": True,
        "max_lecciones_contexto": 5,
    },
    "limites": {"peticiones_por_minuto": 20, "max_cuerpo_bytes": 262144},
    "calibracion": [],
}


def _fusionar(base: dict, extra: dict) -> dict:
    resultado = copy.deepcopy(base)
    for clave, valor in (extra or {}).items():
        if clave.startswith("_"):
            continue  # claves de comentario
        if isinstance(valor, dict) and isinstance(resultado.get(clave), dict):
            resultado[clave] = _fusionar(resultado[clave], valor)
        else:
            resultado[clave] = copy.deepcopy(valor)
    return resultado


def cargar_env(ruta: Path) -> dict[str, str]:
    """Lee un .env sencillo (CLAVE=valor). No pisa variables ya definidas."""
    cargadas: dict[str, str] = {}
    if not ruta.exists():
        return cargadas
    for linea in ruta.read_text(encoding="utf-8", errors="replace").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        if linea.startswith("export "):
            linea = linea[len("export ") :]
        clave, valor = linea.split("=", 1)
        clave, valor = clave.strip(), valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        elif " #" in valor:
            valor = valor.split(" #", 1)[0].strip()
        if clave and clave not in os.environ:
            os.environ[clave] = valor
            cargadas[clave] = valor
    return cargadas


def _leer_json(ruta: Path) -> dict:
    if not ruta.exists():
        return {}
    with ruta.open(encoding="utf-8") as f:
        return json.load(f)


class Config:
    """Configuración efectiva (ficheros + entorno)."""

    def __init__(self, raiz: Path | None = None, datos: dict | None = None,
                 catalogo: dict | None = None, cargar_dotenv: bool = True):
        self.raiz = Path(raiz) if raiz else RAIZ
        if cargar_dotenv:
            cargar_env(self.raiz / ".env")
        base = _leer_json(self.raiz / "config" / "sara.json") if datos is None else datos
        self.datos: dict[str, Any] = _fusionar(DEFECTOS, base)
        self.catalogo: dict[str, Any] = (
            _leer_json(self.raiz / "config" / "modelos.json") if catalogo is None else catalogo
        )
        self._aplicar_entorno()

    # -- acceso cómodo -------------------------------------------------------
    def __getitem__(self, clave: str) -> Any:
        return self.datos[clave]

    def get(self, clave: str, defecto: Any = None) -> Any:
        return self.datos.get(clave, defecto)

    def ruta(self, relativa: str) -> Path:
        p = Path(relativa)
        return p if p.is_absolute() else self.raiz / p

    @property
    def token(self) -> str | None:
        return os.environ.get("SARA_TOKEN") or None

    @property
    def token_admin(self) -> str | None:
        return os.environ.get("SARA_TOKEN_ADMIN") or self.token

    def _aplicar_entorno(self) -> None:
        env = os.environ
        if env.get("SARA_HOST"):
            self.datos["servidor"]["host"] = env["SARA_HOST"]
        puerto = env.get("PORT") or env.get("SARA_PUERTO")   # Render (y hosts similares) definen PORT
        if puerto:
            self.datos["servidor"]["puerto"] = int(puerto)
        if env.get("SARA_BD"):
            self.datos["datos"]["ruta_bd"] = env["SARA_BD"]
        if env.get("SARA_MODO_DEMO"):
            self.datos["modo_demo"] = env["SARA_MODO_DEMO"].strip().lower()
        if env.get("SARA_ZONA_HORARIA"):
            self.datos["eleccion"]["zona_horaria"] = env["SARA_ZONA_HORARIA"]
        self.datos["publico"] = str(env.get("SARA_PUBLICO", "")).strip().lower() in ("1", "true", "si", "sí", "yes", "on")

    def publico(self) -> dict:
        """Configuración sin secretos, para mostrar en la interfaz."""
        d = copy.deepcopy(self.datos)
        d.pop("calibracion", None)
        return d
