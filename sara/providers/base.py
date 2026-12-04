"""PROVIDERS: contrato común de los adaptadores.

Todos los adaptadores exponen el mismo método:

    generate(prompt, context, options) -> ModelResponse

- prompt: texto de la petición (lo que se le pide al modelo en este paso).
- context: {"sistema": instrucción de sistema, "rol": papel en SARA, "datos": datos estructurados}.
- options: {"max_tokens", "temperatura", "timeout_s"}.

Los adaptadores traducen el formato de cada API, pero no toman decisiones de
negocio de SARA (no juzgan, no votan, no deciden nada).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from ..util import ahora_iso


@dataclass
class ModeloInfo:
    """Entrada del catálogo de modelos."""

    id: str
    nombre: str
    proveedor: str
    modelo_api: str
    familia: str = ""
    origen: str = ""
    version: str = ""
    privado: bool = False
    habilitado: bool = True
    precio_entrada_1m: float = 0.0
    precio_salida_1m: float = 0.0
    capacidades: list[str] = field(default_factory=list)
    limites: dict[str, Any] = field(default_factory=dict)
    parametros_extra: dict[str, Any] = field(default_factory=dict)
    perfil_demo: dict[str, Any] = field(default_factory=dict)
    nota: str = ""
    autodetectado: bool = False

    def terminos_identidad(self) -> list[str]:
        """Palabras que delatarían al autor (se ocultan a las evaluadoras)."""
        terminos = {self.nombre, self.familia, self.origen, self.modelo_api.split("/")[-1].split(":")[0]}
        partes = set()
        for t in terminos:
            for p in (t or "").replace("-", " ").replace("_", " ").split():
                if len(p) >= 4 and not p.isdigit() and p.lower() not in {"free", "instruct", "preview", "flash", "simulada", "demo"}:
                    partes.add(p)
        return sorted(partes | {t for t in terminos if t and len(t) >= 4}, key=len, reverse=True)

    def publico(self) -> dict:
        d = asdict(self)
        d.pop("perfil_demo", None)
        return d


@dataclass
class ModelResponse:
    modelo_id: str
    proveedor: str
    modelo_api: str
    version: str
    texto: str
    estado: str  # ok | vacia | error | timeout | cuota | invalida | autenticacion | no_disponible
    error: str | None = None
    latencia_ms: int = 0
    tokens_entrada: int | None = None
    tokens_salida: int | None = None
    coste_usd: float = 0.0
    modelo_reportado: str | None = None
    referencias: list[str] = field(default_factory=list)
    metadatos: dict[str, Any] = field(default_factory=dict)
    ts_inicio: str = ""
    ts_fin: str = ""

    @property
    def ok(self) -> bool:
        return self.estado == "ok"


class ErrorProveedor(Exception):
    def __init__(self, tipo: str, mensaje: str, estado_http: int | None = None):
        super().__init__(mensaje)
        self.tipo = tipo
        self.estado_http = estado_http


class Proveedor:
    """Clase base de un proveedor (una API o un runtime local)."""

    tipo = "base"

    def __init__(self, nombre: str, ajustes: dict, clave: str | None):
        self.nombre = nombre
        self.ajustes = ajustes or {}
        self.clave = clave

    def llamar(self, modelo: ModeloInfo, prompt: str, context: dict, options: dict) -> dict:
        """Llamada síncrona. Devuelve {texto, tokens_entrada, tokens_salida, modelo_reportado, metadatos}."""
        raise NotImplementedError


class Adaptador:
    """Une un proveedor con un modelo concreto e implementa generate()."""

    def __init__(self, proveedor: Proveedor, modelo: ModeloInfo):
        self.proveedor = proveedor
        self.modelo = modelo

    async def generate(self, prompt: str, context: dict | None = None, options: dict | None = None) -> ModelResponse:
        context = context or {}
        options = options or {}
        timeout = float(options.get("timeout_s", 120))
        inicio = time.perf_counter()
        ts_inicio = ahora_iso()
        m = self.modelo
        try:
            bruto = await asyncio.wait_for(
                asyncio.to_thread(self.proveedor.llamar, m, prompt, context, options), timeout=timeout + 5
            )
            texto = (bruto.get("texto") or "").strip()
            estado = "ok" if texto else "vacia"
            error = None if texto else (bruto.get("motivo_vacia") or "El modelo devolvió una respuesta vacía")
        except asyncio.TimeoutError:
            bruto, texto, estado, error = {}, "", "timeout", f"Sin respuesta en {timeout:.0f} s"
        except ErrorProveedor as e:
            pistas = {
                "autenticacion": " (revisa la clave de API en el archivo .env)",
                "cuota": " (límite de uso o saldo del proveedor: espera un poco o revisa tu cuenta)",
                "no_disponible": " (¿hay conexión a internet? ¿existe ese modelo?)",
            }
            bruto, texto, estado, error = {}, "", e.tipo, str(e) + pistas.get(e.tipo, "")
        except Exception as e:  # el fallo de un modelo nunca tumba la tarea
            bruto, texto, estado, error = {}, "", "error", f"{type(e).__name__}: {e}"
        latencia = int((time.perf_counter() - inicio) * 1000)

        tin = bruto.get("tokens_entrada")
        tout = bruto.get("tokens_salida")
        estimado = False
        if estado == "ok" and (tin is None or tout is None):
            sistema = context.get("sistema") or ""
            tin = tin if tin is not None else (len(prompt) + len(sistema)) // 4
            tout = tout if tout is not None else len(texto) // 4
            estimado = True
        coste = 0.0
        if bruto.get("coste_real") is not None:
            coste = float(bruto["coste_real"])  # lo que ha cobrado el proveedor
        elif tin or tout:
            coste = ((tin or 0) * m.precio_entrada_1m + (tout or 0) * m.precio_salida_1m) / 1_000_000
        metadatos = dict(bruto.get("metadatos") or {})
        if bruto.get("coste_real") is not None:
            metadatos["coste"] = "real (informado por el proveedor)"
        if estimado:
            metadatos["tokens_estimados"] = True
        reportado = bruto.get("modelo_reportado")
        if reportado and not _mismo_modelo(reportado, m.modelo_api):
            metadatos["aviso_modelo"] = f"El proveedor indica que respondió '{reportado}' en lugar de '{m.modelo_api}'"
        return ModelResponse(
            modelo_id=m.id,
            proveedor=m.proveedor,
            modelo_api=m.modelo_api,
            version=m.version,
            texto=texto,
            estado=estado,
            error=error,
            latencia_ms=latencia,
            tokens_entrada=tin,
            tokens_salida=tout,
            coste_usd=round(coste, 8),
            modelo_reportado=reportado,
            referencias=list(bruto.get("referencias") or []),
            metadatos=metadatos,
            ts_inicio=ts_inicio,
            ts_fin=ahora_iso(),
        )


def _mismo_modelo(reportado: str, pedido: str) -> bool:
    a = reportado.lower().split(":")[0]
    b = pedido.lower().split(":")[0]
    return a == b or a.endswith(b) or b.endswith(a) or a.split("/")[-1].startswith(b.split("/")[-1])
