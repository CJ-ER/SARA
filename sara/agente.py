"""Ejecutor local del modo AGENTE de SARA.

SARA-agente deja que los modelos actúen sobre el equipo donde SARA se ejecuta
(crear/editar ficheros, generar documentos, ejecutar comandos), igual que un
asistente agéntico. La filosofía de SARA se mantiene: acceso amplio, pero las
acciones que MODIFican el equipo pasan por aprobación humana; las de solo
lectura van solas.

Capas de seguridad:
  1. Las herramientas de FICHERO están confinadas a una "carpeta de trabajo":
     cualquier ruta que intente salir de ella (p. ej. con ..) se rechaza.
  2. Las acciones que modifican (escribir, editar, borrar, ejecutar) se marcan
     para que el ciclo del agente pida aprobación antes de ejecutarlas.
  3. Los comandos catastróficos (borrar el disco, apagar la máquina, ejecutar
     código descargado, bomba fork…) se bloquean SIEMPRE, incluso con aprobación.
  4. Toda la salida pasa por `redactar` (oculta claves/tokens) antes de volver a
     los modelos.

Sin dependencias externas: solo biblioteca estándar.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .servidores import redactar

# Acciones de solo lectura (se ejecutan sin aprobación) y de modificación (la piden).
LECTURA = {"listar", "leer", "buscar"}
MODIFICA = {"escribir", "editar", "borrar", "ejecutar"}
ACCIONES = LECTURA | MODIFICA

MAX_BYTES_LEER = 200_000          # tope al leer un fichero (evita volcar binarios enormes a los modelos)
MAX_BYTES_SALIDA = 40_000         # tope a la salida de un comando que vuelve a los modelos
TIMEOUT_COMANDO = 120             # segundos

# Patrones catastróficos: se bloquean SIEMPRE, aunque el usuario apruebe.
_COMANDO_PROHIBIDO = (
    r"\brm\s+(-[a-z]*\s+)*(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b.*\s(/|~|\$HOME|\*)\s*$",  # rm -rf / ~ *
    r"\brm\s+(-[a-z]*\s+)*(/|~)(\s|$)",        # rm algo que empieza por / o ~
    r"\bmkfs\b", r"\bfdisk\b", r"\bparted\b", r"\bsgdisk\b",
    r"\bdd\b.*\bof=/dev/",                       # dd sobre un disco
    r">\s*/dev/(sd|nvme|hd|mmcblk)",            # sobrescribir un disco
    r"\b(shutdown|reboot|halt|poweroff|init)\b",
    r":\s*\(\s*\)\s*\{",                        # bomba fork :(){ :|:& };:
    r"\bmkswap\b", r"\bwipefs\b", r"\bshred\b",
    r"\bchmod\b\s+(-[a-z]*\s+)*777\s+/\b",      # chmod 777 /
    r"(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba)?sh",  # descargar y ejecutar
    r"\bchown\b\s+(-[a-z]*\s+)*[^ ]+\s+/\s*$",  # chown ... /
    r">\s*/etc/(passwd|shadow|sudoers)",
)


@dataclass
class Carpeta:
    """La carpeta de trabajo a la que se confinan las herramientas de fichero."""
    raiz: Path

    @classmethod
    def desde(cls, ruta: str | os.PathLike) -> "Carpeta":
        p = Path(ruta).expanduser().resolve()
        return cls(p)

    def resolver(self, ruta: str) -> Path:
        """Resuelve `ruta` DENTRO de la carpeta. Lanza ValueError si intenta salir."""
        if ruta is None:
            ruta = "."
        candidata = (self.raiz / str(ruta)).resolve()
        # candidata debe estar dentro de raiz (o ser la propia raiz)
        try:
            candidata.relative_to(self.raiz)
        except ValueError:
            raise ValueError(f"ruta fuera de la carpeta de trabajo: {ruta!r}")
        return candidata


class ErrorAccion(Exception):
    pass


def es_modificacion(accion: dict) -> bool:
    return (accion or {}).get("herramienta") in MODIFICA


def validar_comando(comando: str) -> tuple[bool, str]:
    """¿Se puede ejecutar este comando? (bloqueo duro de lo catastrófico.)"""
    c = (comando or "").strip()
    if not c:
        return False, "comando vacío"
    if len(c) > 2000:
        return False, "comando demasiado largo"
    low = c.lower()
    for patron in _COMANDO_PROHIBIDO:
        if re.search(patron, low):
            return False, "comando bloqueado por seguridad (acción catastrófica o irreversible a nivel de sistema)"
    return True, "ok"


def describir(accion: dict) -> str:
    """Texto corto para enseñarle al usuario qué hará una acción (para aprobar)."""
    h = accion.get("herramienta")
    if h == "listar":   return f"Listar {accion.get('ruta', '.')}"
    if h == "leer":     return f"Leer {accion.get('ruta')}"
    if h == "buscar":   return f"Buscar {accion.get('patron')!r} en {accion.get('ruta', '.')}"
    if h == "escribir": return f"Escribir el fichero {accion.get('ruta')} ({len(accion.get('contenido') or '')} caracteres)"
    if h == "editar":   return f"Editar {accion.get('ruta')} (sustituir un fragmento)"
    if h == "borrar":   return f"Borrar {accion.get('ruta')}"
    if h == "ejecutar": return f"Ejecutar: {accion.get('comando')}"
    return f"Acción desconocida: {h}"


# --- herramientas de solo lectura --------------------------------------------------------------
def _listar(carpeta: Carpeta, ruta: str = ".", **_) -> str:
    base = carpeta.resolver(ruta)
    if not base.exists():
        raise ErrorAccion(f"no existe: {ruta}")
    if base.is_file():
        return f"{base.name} ({base.stat().st_size} bytes)"
    filas = []
    for e in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        tipo = "/" if e.is_dir() else ""
        tam = "" if e.is_dir() else f"  {e.stat().st_size} bytes"
        filas.append(f"{e.name}{tipo}{tam}")
    return "\n".join(filas) or "(carpeta vacía)"


def _leer(carpeta: Carpeta, ruta: str, **_) -> str:
    p = carpeta.resolver(ruta)
    if not p.is_file():
        raise ErrorAccion(f"no es un fichero: {ruta}")
    datos = p.read_bytes()[:MAX_BYTES_LEER]
    try:
        texto = datos.decode("utf-8")
    except UnicodeDecodeError:
        raise ErrorAccion(f"no es texto legible (¿binario?): {ruta}")
    aviso = "" if len(datos) < MAX_BYTES_LEER else f"\n… (recortado a {MAX_BYTES_LEER} bytes)"
    return texto + aviso


def _buscar(carpeta: Carpeta, patron: str, ruta: str = ".", **_) -> str:
    base = carpeta.resolver(ruta)
    if not patron:
        raise ErrorAccion("falta el patrón de búsqueda")
    try:
        rx = re.compile(patron)
    except re.error as e:
        raise ErrorAccion(f"patrón inválido: {e}")
    hits = []
    objetivos = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file()]
    for p in objetivos:
        try:
            for i, linea in enumerate(p.read_text("utf-8", errors="ignore").splitlines(), 1):
                if rx.search(linea):
                    hits.append(f"{p.relative_to(carpeta.raiz)}:{i}: {linea.strip()[:200]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n… (más de 200 coincidencias)"
        except OSError:
            continue
    return "\n".join(hits) or "(sin coincidencias)"


# --- herramientas que modifican (requieren aprobación antes de llamarse) ------------------------
def _escribir(carpeta: Carpeta, ruta: str, contenido: str = "", **_) -> str:
    p = carpeta.resolver(ruta)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(contenido or "", encoding="utf-8")
    return f"escrito {ruta} ({len(contenido or '')} caracteres)"


def _editar(carpeta: Carpeta, ruta: str, buscar: str = "", reemplazar: str = "", **_) -> str:
    p = carpeta.resolver(ruta)
    if not p.is_file():
        raise ErrorAccion(f"no existe: {ruta}")
    texto = p.read_text("utf-8")
    if buscar == "" or buscar not in texto:
        raise ErrorAccion("el fragmento a sustituir no aparece exactamente una vez")
    if texto.count(buscar) > 1:
        raise ErrorAccion(f"el fragmento aparece {texto.count(buscar)} veces: hazlo único")
    p.write_text(texto.replace(buscar, reemplazar, 1), encoding="utf-8")
    return f"editado {ruta}"


def _borrar(carpeta: Carpeta, ruta: str, **_) -> str:
    p = carpeta.resolver(ruta)
    if not p.exists():
        raise ErrorAccion(f"no existe: {ruta}")
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return f"borrado {ruta}"


def _ejecutar(carpeta: Carpeta, comando: str, **_) -> str:
    ok, motivo = validar_comando(comando)
    if not ok:
        raise ErrorAccion(motivo)
    try:
        r = subprocess.run(comando, shell=True, cwd=str(carpeta.raiz), capture_output=True,
                           text=True, timeout=TIMEOUT_COMANDO)
    except subprocess.TimeoutExpired:
        raise ErrorAccion(f"el comando superó el límite de {TIMEOUT_COMANDO}s")
    salida = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
    salida = salida[:MAX_BYTES_SALIDA]
    return f"[código {r.returncode}]\n{salida}".rstrip()


_HERRAMIENTAS = {
    "listar": _listar, "leer": _leer, "buscar": _buscar,
    "escribir": _escribir, "editar": _editar, "borrar": _borrar, "ejecutar": _ejecutar,
}


def ejecutar_accion(carpeta: Carpeta, accion: dict) -> dict:
    """Ejecuta una acción ya aprobada (o de lectura). Devuelve {ok, salida, modifica}."""
    h = (accion or {}).get("herramienta")
    if h not in _HERRAMIENTAS:
        return {"ok": False, "salida": f"herramienta desconocida: {h}", "modifica": False}
    args = {k: v for k, v in accion.items() if k != "herramienta"}
    try:
        salida = _HERRAMIENTAS[h](carpeta, **args)
        return {"ok": True, "salida": redactar(str(salida)), "modifica": h in MODIFICA}
    except TypeError as e:
        return {"ok": False, "salida": f"argumentos inválidos para {h}: {e}", "modifica": h in MODIFICA}
    except (ErrorAccion, ValueError, OSError) as e:
        return {"ok": False, "salida": redactar(str(e)), "modifica": h in MODIFICA}
