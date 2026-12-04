"""Catálogo de modelos y registro de adaptadores.

Lee config/modelos.json, comprueba qué modelos están disponibles (clave de API
presente, habilitados...) y crea el adaptador de cada uno. Si no hay ningún
modelo real disponible y modo_demo = "auto", se activan los modelos simulados.
"""

from __future__ import annotations

import contextvars
import os
import re
import threading
from dataclasses import fields

from ..logs import evento, log
from .apis import ProveedorAnthropic, ProveedorGemini, ProveedorOpenAI
from .base import Adaptador, ModeloInfo, Proveedor
from .demo import ProveedorDemo
from .http import peticion_json

TIPOS: dict[str, type[Proveedor]] = {
    "openai": ProveedorOpenAI,
    "anthropic": ProveedorAnthropic,
    "gemini": ProveedorGemini,
    "demo": ProveedorDemo,
}

# En modo público, cada petición trae la configuración del usuario (sus claves y los
# modelos que ha elegido). Se guarda aquí por hilo; None = modo normal (claves del .env).
USUARIO: "contextvars.ContextVar[dict | None]" = contextvars.ContextVar("sara_usuario", default=None)

_log = log("proveedores")
_CAMPOS = {f.name for f in fields(ModeloInfo)}


class Registro:
    def __init__(self, config, autodetectar: bool = True):
        self.cfg = config
        catalogo = config.catalogo or {}
        self.proveedores_cfg: dict[str, dict] = {
            k: v for k, v in (catalogo.get("proveedores") or {}).items() if not k.startswith("_")
        }
        self._base: dict[str, ModeloInfo] = {}
        self._proveedores: dict[str, Proveedor] = {}
        self._lock = threading.Lock()
        for entrada in catalogo.get("modelos") or []:
            if not isinstance(entrada, dict) or "id" not in entrada:
                continue
            datos = {k: v for k, v in entrada.items() if k in _CAMPOS}
            datos.setdefault("nombre", entrada["id"])
            datos.setdefault("modelo_api", entrada["id"])
            datos.setdefault("proveedor", "demo")
            prov = self.proveedores_cfg.get(datos["proveedor"], {})
            if prov.get("privado") and "privado" not in entrada:
                datos["privado"] = True
            self._base[datos["id"]] = ModeloInfo(**datos)
        if autodetectar:
            self.autodetectar_locales()

    # -- modelos (con superposición del usuario en modo público) ----------------
    @property
    def modelos(self) -> dict:
        u = USUARIO.get()
        if not u or not u.get("modelos"):
            return self._base
        fusion = dict(self._base)
        for um in u["modelos"]:
            try:
                mid = str(um["id"]).strip()
                prov = str(um.get("proveedor") or "").strip()
                if not mid or prov not in self.proveedores_cfg:
                    continue
                fusion[mid] = ModeloInfo(
                    id=mid, nombre=str(um.get("nombre") or mid), proveedor=prov,
                    modelo_api=str(um.get("modelo_api") or mid), habilitado=True,
                    origen="Elegido por el usuario",
                )
            except Exception:
                continue
        return fusion

    # -- disponibilidad ---------------------------------------------------------
    def clave(self, proveedor: str) -> str | None:
        var = (self.proveedores_cfg.get(proveedor) or {}).get("variable_clave")
        if not var:
            return None
        u = USUARIO.get()
        if u is not None:                       # modo público: solo las claves del usuario
            return (u.get("claves") or {}).get(var)
        return os.environ.get(var)

    def _disponible_real(self, m: ModeloInfo) -> tuple[bool, str]:
        if not m.habilitado:
            return False, "Deshabilitado en config/modelos.json"
        prov = self.proveedores_cfg.get(m.proveedor)
        if prov is None:
            return False, f"Proveedor '{m.proveedor}' no definido"
        if prov.get("tipo") not in TIPOS:
            return False, f"Tipo de proveedor desconocido: {prov.get('tipo')}"
        if prov.get("habilitado") is False:
            return False, "Proveedor deshabilitado"
        var = prov.get("variable_clave")
        if var and not self.clave(m.proveedor):
            return False, (f"Falta la clave del proveedor '{m.proveedor}'" if USUARIO.get() is not None
                           else f"Falta {var} en el archivo .env")
        return True, "Disponible"

    def _modo(self) -> str:
        modo = str(self.cfg.get("modo_demo", "auto")).lower()
        if modo in ("siempre", "1", "true", "si", "sí"):
            return "siempre"
        if modo in ("nunca", "0", "false", "no"):
            return "nunca"
        return "auto"

    def _minimo_reales(self) -> int:
        return max(1, int((self.cfg.get("tareas") or {}).get("min_trabajadoras", 2)))

    def reales_disponibles(self) -> list[ModeloInfo]:
        return [m for m in self.modelos.values()
                if (self.proveedores_cfg.get(m.proveedor) or {}).get("tipo") != "demo" and self._disponible_real(m)[0]]

    def modo_demo_activo(self) -> bool:
        """En modo auto, la demo se usa mientras no haya modelos reales suficientes para trabajar."""
        modo = self._modo()
        if modo != "auto":
            return modo == "siempre"
        return len(self.reales_disponibles()) < self._minimo_reales()

    def motivo_demo(self) -> str | None:
        """Explica por qué está activo el modo demostración (None si no lo está)."""
        if not self.modo_demo_activo():
            return None
        if self._modo() == "siempre":
            return "El modo demostración está forzado (modo_demo = siempre)."
        reales = self.reales_disponibles()
        if not reales:
            return "No hay ningún modelo real disponible: añade una clave de API en el archivo .env."
        nombres = ", ".join(m.nombre for m in reales)
        return (f"Solo hay {len(reales)} modelo real disponible ({nombres}) y hacen falta al menos "
                f"{self._minimo_reales()} para trabajar en paralelo. Añade una clave de API en el archivo .env "
                "o más modelos locales. Mientras tanto se usan los modelos simulados.")

    def disponibilidad(self, m: ModeloInfo) -> tuple[bool, str]:
        es_demo = (self.proveedores_cfg.get(m.proveedor) or {}).get("tipo") == "demo"
        demo = self.modo_demo_activo()
        if es_demo:
            if not m.habilitado:
                return False, "Deshabilitado en config/modelos.json"
            return (True, "Modelo simulado (modo demo)") if demo else (False, "Solo se usa en modo demo")
        disponible, motivo = self._disponible_real(m)
        if disponible and demo:  # los modelos reales y los simulados nunca se mezclan
            return False, ("En pausa: modo demostración forzado" if self._modo() == "siempre" else
                           f"En pausa: hacen falta al menos {self._minimo_reales()} modelos reales")
        return disponible, motivo

    def disponibles(self) -> list[ModeloInfo]:
        return [m for m in self.modelos.values() if self.disponibilidad(m)[0]]

    def es_demo(self, modelo_id: str) -> bool:
        m = self.modelos.get(modelo_id)
        return bool(m) and (self.proveedores_cfg.get(m.proveedor) or {}).get("tipo") == "demo"

    # -- adaptadores --------------------------------------------------------------
    def proveedor(self, nombre: str) -> Proveedor:
        ajustes = self.proveedores_cfg.get(nombre) or {}
        clase = TIPOS[ajustes.get("tipo", "demo")]
        if USUARIO.get() is not None:           # cada usuario con su clave: sin caché compartida
            return clase(nombre, ajustes, self.clave(nombre))
        with self._lock:
            if nombre not in self._proveedores:
                self._proveedores[nombre] = clase(nombre, ajustes, self.clave(nombre))
            return self._proveedores[nombre]

    def adaptador(self, modelo_id: str) -> Adaptador:
        m = self.modelos[modelo_id]
        return Adaptador(self.proveedor(m.proveedor), m)

    # -- modelos locales ------------------------------------------------------------
    def autodetectar_locales(self) -> list[str]:
        """Añade los modelos instalados en Ollama (si está en marcha). Son privados."""
        nuevos = []
        for nombre, prov in self.proveedores_cfg.items():
            if not prov.get("autodetectar") or prov.get("habilitado") is False:
                continue
            raiz = re.sub(r"/v1/?$", "", prov.get("url_base", "").rstrip("/"))
            try:
                datos = peticion_json(f"{raiz}/api/tags", None, {}, timeout=0.8, metodo="GET")
            except Exception:
                continue
            for item in datos.get("models", []):
                nombre_modelo = str(item.get("name") or item.get("model") or "")
                if not nombre_modelo:
                    continue
                ident = f"{nombre}-" + re.sub(r"[^a-z0-9]+", "-", nombre_modelo.lower()).strip("-")
                if ident in self._base:
                    continue
                familia = re.split(r"[:\d]", nombre_modelo, maxsplit=1)[0] or nombre_modelo
                self._base[ident] = ModeloInfo(
                    id=ident, nombre=f"{nombre_modelo} (local)", proveedor=nombre, modelo_api=nombre_modelo,
                    familia=familia, origen="Local (Ollama)", privado=True, autodetectado=True,
                    nota="Detectado automáticamente en Ollama",
                )
                nuevos.append(ident)
        if nuevos:
            evento(_log, "Modelos locales detectados", modelos=",".join(nuevos))
        return nuevos
