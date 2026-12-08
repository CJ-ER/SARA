"""Ejecutor local del modo AGENTE de SARA.

SARA-agente deja que los modelos actúen sobre el equipo donde SARA se ejecuta, como
un asistente agéntico: leer y escribir ficheros, generar documentos (Word, PDF,
Excel…), ejecutar comandos, consultar la web y abrir programas. La filosofía de SARA
se mantiene: acceso amplio, pero lo que MODIFICA el equipo pasa por aprobación
humana según el modo de permiso que elija el usuario.

Capas de seguridad:
  1. Las herramientas de FICHERO están confinadas a una carpeta de trabajo: cualquier
     ruta que intente salir de ella (con .., una ruta absoluta o un enlace) se rechaza.
  2. Cada acción se clasifica como lectura (va sola) o modificación (pide aprobación
     salvo que el modo de permiso diga lo contrario).
  3. Los comandos catastróficos (formatear, borrar la raíz o el perfil, apagar,
     descargar y ejecutar, desactivar el antivirus o el cortafuegos…) se bloquean
     SIEMPRE, incluso en modo autónomo.
  4. Toda salida se redacta (claves, tokens, contraseñas) antes de llegar a los modelos,
     y no se permite escribir en un fichero los marcadores de secretos ocultos: así un
     agente no puede machacar tus claves al reescribir un fichero que leyó redactado.
  5. Los comandos se ejecutan sin las claves de API de SARA en su entorno.
  6. Una orden solo corre como ADMINISTRADOR si la acción lo pide expresamente
     ("administrador": true). Eso siempre se aprueba en SARA (también en modo autónomo)
     y después el sistema vuelve a preguntar: en Windows con su ventana de permisos (UAC).
     El proceso elevado solo ejecuta el script si su huella SHA-256 coincide con la que
     SARA preparó y si no ha caducado, así que nadie puede colarle otra orden.

Solo biblioteca estándar.
"""
from __future__ import annotations

import base64
import fnmatch
import getpass
import hashlib
import html as html_mod
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import documentos
from .servidores import redactar

# --------------------------------------------------------------------------- clasificación
LECTURA = {"listar", "leer", "buscar", "web", "buscar_web"}
MODIFICA = {"escribir", "editar", "borrar", "ejecutar", "crear_documento", "crear_hoja", "abrir"}
ESPECIALES = {"preguntar", "terminar"}          # las gestiona el ciclo del agente, no el ejecutor
ACCIONES = LECTURA | MODIFICA
FICHEROS_AUTO = {"escribir", "editar", "crear_documento", "crear_hoja"}  # lo que el modo «ficheros» aprueba solo
MODOS = ("preguntar", "ficheros", "autonomo")

MAX_BYTES_LEER = 100_000
MAX_SALIDA = 30_000
TIMEOUT_COMANDO = 120
MAX_ENTRADAS_LISTAR = 400
MAX_FICHEROS_BUSCAR = 4000
MAX_BYTES_WEB = 3_000_000
CARPETAS_PESADAS = {"node_modules", ".git", "__pycache__", ".venv", "venv", ".mypy_cache", ".tox", ".next",
                    "AppData", "$Recycle.Bin", "System Volume Information"}
MARCADORES_SECRETO = ("[OCULTO]", "[CLAVE OCULTA]", "[CLAVE PRIVADA OCULTA]", "[HASH OCULTO]")
_GOOGLE_KEY = re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}")

# Comandos que se bloquean SIEMPRE, aunque el usuario apruebe (Linux/macOS y Windows).
_COMANDO_PROHIBIDO = (
    # borrar la raíz, el perfil o todo el contenido de la carpeta actual
    r"\brm\s+(-[a-z-]*\s+)*(/|/\*|~|~/|~/\*|\$home|\$home/\*|\.|\./|\./\*|\*)\s*(;|&|\||$)",
    r"\brm\s+(-[a-z-]*\s+)*--no-preserve-root",
    # discos y particiones
    r"\bmkfs(\.\w+)?\b", r"\bfdisk\b", r"\bparted\b", r"\bsgdisk\b", r"\bwipefs\b", r"\bmkswap\b", r"\bshred\b",
    r"\bdd\b.*\bof=/dev/", r">\s*/dev/(sd|nvme|hd|mmcblk|disk)",
    r"\bformat(\.com)?\s+[a-z]:", r"\bformat-volume\b", r"\bclear-disk\b", r"\binitialize-disk\b",
    r"\bremove-partition\b", r"\bdiskpart\b",
    # apagar o reiniciar
    r"\b(shutdown|reboot|halt|poweroff)\b", r"(^|[;&|]\s*)init\s+[06]\b", r"\b(stop|restart)-computer\b",
    # bomba fork
    r":\s*\(\s*\)\s*\{",
    # permisos y propietarios sobre la raíz
    r"\bchmod\b\s+(-[a-z]*\s+)*[0-7]*777\s+/(\s|$)", r"\bchown\b\s+(-[a-z]*\s+)*\S+\s+/(\s|$)",
    r">\s*/etc/(passwd|shadow|sudoers)",
    # descargar y ejecutar
    r"(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b",
    r"\b(iex|invoke-expression)\b.*\b(iwr|irm|invoke-webrequest|invoke-restmethod|downloadstring|net\.webclient)\b",
    r"\b(iwr|irm|invoke-webrequest|invoke-restmethod)\b.*\|\s*(iex|invoke-expression)\b",
    # arranque, copias de sombra, registro y defensas de Windows
    r"\bbcdedit\b", r"\bvssadmin\b.*\bdelete\b", r"\bwmic\b.*\bshadowcopy\b.*\bdelete\b", r"\bcipher\s+/w",
    r"\breg(\.exe)?\s+delete\s+hk(lm|ey_local_machine)",
    r"\bset-mppreference\b.*\b(disable|exclusion)", r"\bnetsh\b.*\badvfirewall\b.*\bstate\s+off",
    r"\bset-executionpolicy\b.*\bunrestricted\b.*-scope\s+localmachine",
)
# Borrado recursivo de una raíz, del perfil o de carpetas del sistema (Windows y Unix).
_VERBO_BORRAR = re.compile(r"\b(remove-item|ri|rm|rmdir|rd|del|erase)\b")
_RECURSIVO = re.compile(r"(^|\s)(-recurse\b|/s\b|-[a-z]*r[a-z]*\b)")
_OBJETIVO_PROTEGIDO = re.compile(
    r"^([a-z]:[\\/]?\*?"
    r"|[a-z]:[\\/](windows|users|program files|program files \(x86\)|programdata)([\\/][^\\/]+)?[\\/]?\*?"
    r"|\$env:(systemroot|windir|userprofile|homedrive|programfiles|programdata)[\\/]?\*?"
    r"|%(systemroot|windir|userprofile|homedrive|programfiles)%[\\/]?\*?"
    r"|~[\\/]?\*?|\$home[\\/]?\*?"
    r"|/(home|users)(/[^/]+)?/?\*?|/(root|etc|usr|bin|sbin|boot|var|lib|lib64|opt|srv|proc|sys|dev)/?\*?)$")


def _borra_algo_protegido(low: str) -> bool:
    inicio = str(Path.home()).lower().rstrip("\\/")
    for trozo in re.split(r"[;|&\n]", low):
        if not (_VERBO_BORRAR.search(trozo) and _RECURSIVO.search(trozo)):
            continue
        for tok in re.findall(r"\"[^\"]*\"|'[^']*'|\S+", trozo):
            t = tok.strip("\"'")
            if _OBJETIVO_PROTEGIDO.match(t) or t.rstrip("\\/*") == inicio:
                return True
    return False


# --------------------------------------------------------------------------- entorno
def entorno() -> dict:
    """Datos del equipo que reciben los modelos para elegir bien los comandos."""
    sistema = platform.system()
    es_windows = sistema == "Windows"
    es_wsl = sistema == "Linux" and "microsoft" in platform.release().lower()
    nombre = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux (WSL)" if es_wsl else "Linux"}.get(sistema, sistema)
    shell = "PowerShell" if es_windows else ("bash" if shutil.which("bash") else "sh")
    try:
        usuario = getpass.getuser()
    except Exception:  # noqa: BLE001
        usuario = ""
    return {"sistema": nombre, "version": platform.release(), "shell": shell, "es_windows": es_windows,
            "es_wsl": es_wsl, "usuario": usuario, "inicio": str(Path.home()), "python": sys.executable,
            "administrador": proceso_administrador(), "elevacion": metodo_elevacion()}


# --------------------------------------------------------------------------- permisos de administrador
ESPERA_PERMISO_S = 120   # tiempo para responder a la ventana de permisos del sistema (UAC o contraseña)
_CACHE_ELEVACION: dict = {}
# Salidas que delatan que a la orden le faltaban permisos (Windows en español/inglés y Unix).
_NEGADO = re.compile(
    r"acceso denegado|se deneg[oó] el acceso|access (is )?denied|requires? elevation|requiere elevaci[oó]n|"
    r"privilegios de administrador|administrator privileges|run as administrator|ejecutar como administrador|"
    r"0x80070005|unauthorizedaccessexception|permissiondenied|permission denied|permiso denegado|"
    r"operation not permitted|operaci[oó]n no permitida|must be (run as )?root|are you root|requires root|"
    r"se requieren privilegios", re.I)
# Pedir la elevación DENTRO de la orden no funciona aquí: no hay terminal para la contraseña y SARA
# no vería la salida de la ventana nueva. Para eso está "administrador": true.
_RUNAS_DENTRO = re.compile(r"-verb\s+['\"]?runas\b|\brunas(\.exe)?\s+/|\bgsudo\b", re.I)
_SUDO_DENTRO = re.compile(r"(^\s*|[;&|(\n]\s*|\b(then|do|else)\s+)(sudo|doas|pkexec)\b", re.I)


def _verdadero(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "si", "sí", "yes", "y", "s")
    return isinstance(v, (bool, int)) and bool(v)


def es_admin(accion: dict) -> bool:
    """¿La acción pide ejecutarse con permisos de administrador?"""
    return (accion or {}).get("herramienta") == "ejecutar" and _verdadero((accion or {}).get("administrador"))


def proceso_administrador() -> bool:
    """¿SARA ya se ejecuta con permisos de administrador (Windows elevado o root)?"""
    try:
        if platform.system() == "Windows":
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        return os.geteuid() == 0
    except Exception:  # noqa: BLE001
        return False


def metodo_elevacion() -> str | None:
    """Cómo conseguir permisos de administrador para una orden.

    'ya' (SARA ya los tiene) · 'uac' (Windows: ventana de permisos) · 'sudo' (sudo sin contraseña) ·
    'pkexec' (Linux con escritorio: ventana de contraseña) · 'macos' (ventana de contraseña) · None (no se puede).
    """
    ahora = time.monotonic()
    guardado = _CACHE_ELEVACION.get("valor")
    if guardado and ahora - guardado[0] < 60:
        return guardado[1]
    valor = _detectar_elevacion()
    _CACHE_ELEVACION["valor"] = (ahora, valor)
    return valor


def _detectar_elevacion() -> str | None:
    if proceso_administrador():
        return "ya"
    sistema = platform.system()
    if sistema == "Windows":
        return "uac"
    if sistema == "Darwin":
        return "macos" if shutil.which("osascript") else None
    if shutil.which("sudo"):
        try:
            r = subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
            if r.returncode == 0:
                return "sudo"
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("pkexec") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return "pkexec"
    return None


def carpeta_defecto() -> Path:
    return Path.home() / "SARA-agente"


@dataclass
class Carpeta:
    """La carpeta de trabajo a la que se confinan las herramientas de fichero."""
    raiz: Path
    excluir_env: set = field(default_factory=set)   # variables (claves) que no heredan los comandos
    timeout: int = TIMEOUT_COMANDO

    @classmethod
    def desde(cls, ruta: str | os.PathLike, **kw) -> "Carpeta":
        return cls(Path(ruta).expanduser().resolve(), **kw)

    def resolver(self, ruta: str | None) -> Path:
        """Resuelve `ruta` DENTRO de la carpeta. Lanza ValueError si intenta salir."""
        candidata = (self.raiz / str(ruta if ruta not in (None, "") else ".")).resolve()
        try:
            candidata.relative_to(self.raiz)
        except ValueError:
            raise ValueError(f"ruta fuera de la carpeta de trabajo: {ruta!r}") from None
        return candidata

    def relativa(self, p: Path) -> str:
        try:
            r = str(p.relative_to(self.raiz))
            return r if r != "." else "."
        except ValueError:
            return str(p)


class ErrorAccion(Exception):
    pass


# --------------------------------------------------------------------------- validación y permisos
def validar_comando(comando: str) -> tuple[bool, str]:
    """¿Se puede ejecutar este comando? (bloqueo duro de lo catastrófico)."""
    c = (comando or "").strip()
    if not c:
        return False, "comando vacío"
    if len(c) > 4000:
        return False, "comando demasiado largo"
    low = c.lower()
    for patron in _COMANDO_PROHIBIDO:
        if re.search(patron, low):
            return False, "comando bloqueado por seguridad: es una acción catastrófica o irreversible para el sistema"
    if _borra_algo_protegido(low):
        return False, "comando bloqueado por seguridad: borraría una unidad, tu perfil o carpetas del sistema"
    return True, "ok"


def _texto(v, maximo: int) -> str | None:
    if v is None:
        return None
    if not isinstance(v, (str, int, float)):
        return None
    s = str(v)
    return s if len(s) <= maximo else None


def validar_accion(accion: dict) -> tuple[bool, str]:
    """Comprueba que una acción propuesta está bien formada antes de pensar siquiera en ejecutarla."""
    if not isinstance(accion, dict):
        return False, "la acción no es un objeto"
    h = accion.get("herramienta")
    if h not in ACCIONES | ESPECIALES:
        return False, f"herramienta desconocida: {h!r}"
    req = {
        "leer": ["ruta"], "escribir": ["ruta"], "editar": ["ruta", "buscar"], "borrar": ["ruta"],
        "crear_documento": ["ruta"], "crear_hoja": ["ruta"], "buscar": ["patron"], "ejecutar": ["comando"],
        "web": ["url"], "buscar_web": ["consulta"], "abrir": ["objetivo"], "preguntar": ["pregunta"],
        "terminar": ["respuesta"],
    }.get(h, [])
    for campo in req:
        if not str(accion.get(campo) or "").strip():
            return False, f"falta «{campo}» para {h}"
    for campo, maximo in (("ruta", 1000), ("patron", 300), ("comando", 4000), ("url", 2000), ("consulta", 300),
                          ("objetivo", 1000), ("titulo", 300), ("pregunta", 2000), ("filtro", 100)):
        if campo in accion and accion[campo] is not None and _texto(accion[campo], maximo) is None:
            return False, f"«{campo}» no es válido o es demasiado largo"
    for campo in ("contenido", "reemplazar"):
        valor = accion.get(campo)
        if valor is not None and not isinstance(valor, str):
            return False, f"«{campo}» debe ser texto"
        if isinstance(valor, str) and any(m in valor for m in MARCADORES_SECRETO):
            return False, (f"«{campo}» contiene un secreto oculto ({next(m for m in MARCADORES_SECRETO if m in valor)}): "
                           "escribirlo machacaría el valor real. Edita solo los fragmentos sin secretos.")
    if h == "ejecutar":
        ok, motivo = validar_comando(accion["comando"])
        return _validar_elevacion(accion) if ok else (ok, motivo)
    if h == "web":
        u = urllib.parse.urlparse(str(accion["url"]).strip())
        if u.scheme not in ("http", "https") or not u.netloc:
            return False, "la URL debe empezar por http:// o https://"
    if h == "crear_hoja" and not isinstance(accion.get("filas"), list):
        return False, "«filas» debe ser una lista de filas"
    if h == "crear_documento" and Path(str(accion["ruta"])).suffix.lower() not in documentos.FORMATOS_DOCUMENTO:
        return False, "crear_documento admite .docx, .pdf, .html, .md o .txt"
    if h == "crear_hoja" and Path(str(accion["ruta"])).suffix.lower() not in documentos.FORMATOS_HOJA:
        return False, "crear_hoja admite .xlsx o .csv"
    return True, "ok"


def _validar_elevacion(accion: dict) -> tuple[bool, str]:
    comando = str(accion.get("comando") or "")
    if _RUNAS_DENTRO.search(comando):
        return False, ("pedir permisos de administrador dentro de la orden (RunAs) no funciona: SARA no vería el resultado. "
                       'Propón la orden sin RunAs y con "administrador": true; SARA se los pedirá al usuario')
    if _SUDO_DENTRO.search(comando) and not proceso_administrador():
        return False, ("sudo dentro de la orden no funciona aquí: no hay terminal para la contraseña. "
                       'Quita sudo y pon "administrador": true; SARA se los pedirá al usuario')
    return True, "ok"


def es_modificacion(accion: dict) -> bool:
    """¿Cambia algo del equipo o saca datos fuera? Entonces es candidata a pedir aprobación."""
    h = (accion or {}).get("herramienta")
    if h in MODIFICA:
        return True
    if h == "web":
        if accion.get("guardar_en"):
            return True
        u = urllib.parse.urlparse(str(accion.get("url") or ""))
        return len(u.query) + len(u.fragment) > 200   # una consulta muy larga puede sacar datos fuera
    return False


def requiere_aprobacion(accion: dict, modo: str) -> bool:
    if not es_modificacion(accion):
        return False
    h = accion.get("herramienta")
    if es_admin(accion):
        return True   # lo que corre como administrador se confirma siempre, en cualquier modo
    if modo == "autonomo":
        return h == "borrar" and bool(accion.get("_es_carpeta"))  # borrar carpetas enteras siempre se confirma
    if modo == "ficheros":
        return h not in FICHEROS_AUTO
    return True


def describir(accion: dict) -> str:
    """Texto corto para enseñarle al usuario qué hará una acción."""
    a = accion or {}
    h = a.get("herramienta")
    sitio = lambda r: "la carpeta de trabajo" if str(r or ".").strip() in (".", "./", "") else str(r)
    if h == "listar":
        return f"Ver qué hay en {sitio(a.get('ruta'))}"
    if h == "leer":
        return f"Leer {a.get('ruta')}"
    if h == "buscar":
        return f"Buscar «{a.get('patron')}» en {sitio(a.get('ruta'))}"
    if h == "escribir":
        return f"Escribir {a.get('ruta')} ({len(a.get('contenido') or '')} caracteres)"
    if h == "editar":
        return f"Editar {a.get('ruta')}"
    if h == "borrar":
        return f"Borrar {a.get('ruta')}"
    if h == "crear_documento":
        return f"Crear el documento {a.get('ruta')}" + (f" «{a.get('titulo')}»" if a.get("titulo") else "")
    if h == "crear_hoja":
        return f"Crear la hoja {a.get('ruta')} ({len(a.get('filas') or [])} filas)"
    if h == "ejecutar":
        return f"Ejecutar como administrador: {a.get('comando')}" if es_admin(a) else f"Ejecutar: {a.get('comando')}"
    if h == "web":
        return f"Leer la página {a.get('url')}" + (f" y guardarla en {a.get('guardar_en')}" if a.get("guardar_en") else "")
    if h == "buscar_web":
        return f"Buscar en Internet: {a.get('consulta')}"
    if h == "abrir":
        return f"Abrir {a.get('objetivo')}"
    if h == "preguntar":
        return f"Preguntarte: {a.get('pregunta')}"
    if h == "terminar":
        return "Terminar y responder"
    return f"Acción desconocida: {h}"


# --------------------------------------------------------------------------- utilidades
def _tam(n: int) -> str:
    for unidad in ("B", "KB", "MB", "GB"):
        if n < 1024 or unidad == "GB":
            return f"{n:.0f} {unidad}" if unidad == "B" else f"{n:.1f} {unidad}"
        n /= 1024
    return f"{n} B"


def _decodificar(datos: bytes) -> str:
    for cod in ("utf-8", "cp1252"):
        try:
            return datos.decode(cod)
        except UnicodeDecodeError:
            continue
    return datos.decode("latin-1", errors="replace")


def _redactar(texto: str) -> str:
    return _GOOGLE_KEY.sub("[CLAVE OCULTA]", redactar(texto))


def _texto_docx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    return html_mod.unescape(re.sub(r"<[^>]+>", "", xml)).strip()


def _texto_xlsx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        nombres = z.namelist()
        compartidas = []
        if "xl/sharedStrings.xml" in nombres:
            sx = z.read("xl/sharedStrings.xml").decode("utf-8", errors="replace")
            compartidas = [html_mod.unescape(re.sub(r"<[^>]+>", "", si)) for si in re.findall(r"<si>(.*?)</si>", sx, re.S)]
        hoja = next((n for n in sorted(nombres) if n.startswith("xl/worksheets/sheet")), None)
        if not hoja:
            return "(libro sin hojas)"
        xml = z.read(hoja).decode("utf-8", errors="replace")
    filas = []
    for fila in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S):
        valores = []
        for c in re.finditer(r"<c([^>]*)>(.*?)</c>", fila, re.S):
            attrs, cuerpo = c.group(1), c.group(2)
            if 't="s"' in attrs:
                v = re.search(r"<v>(.*?)</v>", cuerpo)
                valores.append(compartidas[int(v.group(1))] if v and v.group(1).isdigit() and int(v.group(1)) < len(compartidas) else "")
            else:
                t = re.search(r"<t[^>]*>(.*?)</t>", cuerpo, re.S) or re.search(r"<v>(.*?)</v>", cuerpo)
                valores.append(html_mod.unescape(t.group(1)) if t else "")
        filas.append(" ; ".join(valores))
    return "\n".join(filas)


def _html_a_texto(h: str) -> tuple[str, str]:
    titulo = re.search(r"(?is)<title[^>]*>(.*?)</title>", h)
    h = re.sub(r"(?is)<(script|style|noscript|svg|template|iframe)[^>]*>.*?</\1>", " ", h)
    h = re.sub(r"(?s)<!--.*?-->", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|article|header|footer|blockquote|pre|table)>", "\n", h)
    h = re.sub(r"(?i)<li[^>]*>", "\n- ", h)
    h = re.sub(r"(?i)<h([1-6])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    texto = html_mod.unescape(h)
    texto = re.sub(r"[ \t\r\f\v]+", " ", texto)
    texto = re.sub(r" *\n *", "\n", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return (re.sub(r"\s+", " ", html_mod.unescape(titulo.group(1))).strip() if titulo else ""), texto.strip()


def _descargar(url: str, timeout: int = 20) -> tuple[bytes, str, str, str]:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SARA-agente/1.0",
        "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.5",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.7"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            datos = r.read(MAX_BYTES_WEB + 1)
            return datos[:MAX_BYTES_WEB], (r.headers.get_content_type() or ""), (r.headers.get_content_charset() or "utf-8"), r.geturl()
    except urllib.error.HTTPError as e:
        raise ErrorAccion(f"la página respondió con el código {e.code} ({e.reason})") from None
    except urllib.error.URLError as e:
        raise ErrorAccion(f"no se pudo conectar: {e.reason}") from None
    except TimeoutError:
        raise ErrorAccion("la página tardó demasiado en responder") from None


# --------------------------------------------------------------------------- herramientas de lectura
def _listar(carpeta: Carpeta, ruta: str = ".", profundidad=1, **_) -> str:
    base = carpeta.resolver(ruta)
    if not base.exists():
        raise ErrorAccion(f"no existe: {ruta}")
    if base.is_file():
        return f"{base.name} ({_tam(base.stat().st_size)})"
    try:
        prof = max(1, min(3, int(profundidad or 1)))
    except (TypeError, ValueError):
        prof = 1
    filas: list[str] = []
    total = 0

    def recorrer(d: Path, nivel: int, sangria: str) -> None:
        nonlocal total
        try:
            entradas = sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except (PermissionError, OSError):
            filas.append(sangria + "(sin permiso para listar)")
            return
        for e in entradas:
            if total >= MAX_ENTRADAS_LISTAR:
                return
            total += 1
            try:
                if e.is_dir():
                    filas.append(f"{sangria}{e.name}/")
                    if nivel < prof and e.name not in CARPETAS_PESADAS and not e.is_symlink():
                        recorrer(e, nivel + 1, sangria + "  ")
                else:
                    filas.append(f"{sangria}{e.name}  ({_tam(e.stat().st_size)})")
            except OSError:
                filas.append(f"{sangria}{e.name}  (inaccesible)")

    recorrer(base, 1, "")
    if total >= MAX_ENTRADAS_LISTAR:
        filas.append(f"… (más de {MAX_ENTRADAS_LISTAR} entradas: mira una subcarpeta concreta)")
    return f"Contenido de {carpeta.relativa(base)}:\n" + ("\n".join(filas) or "(carpeta vacía)")


def _leer(carpeta: Carpeta, ruta: str, inicio=None, cantidad=None, **_) -> str:
    p = carpeta.resolver(ruta)
    if p.is_dir():
        raise ErrorAccion(f"{ruta} es una carpeta: usa listar")
    if not p.is_file():
        raise ErrorAccion(f"no existe: {ruta}")
    ext = p.suffix.lower()
    if ext in (".docx", ".xlsx"):
        try:
            texto = _texto_docx(p) if ext == ".docx" else _texto_xlsx(p)
        except (zipfile.BadZipFile, KeyError):
            raise ErrorAccion(f"{ruta} no es un {ext} válido") from None
        if len(texto) > MAX_BYTES_LEER:
            texto = texto[:MAX_BYTES_LEER] + "\n… (recortado)"
    else:
        with p.open("rb") as f:
            datos = f.read(MAX_BYTES_LEER + 1)
        if b"\x00" in datos[:8000]:
            raise ErrorAccion(f"{ruta} es un fichero binario ({_tam(p.stat().st_size)}); no se puede leer como texto")
        texto = _decodificar(datos[:MAX_BYTES_LEER])
        if len(datos) > MAX_BYTES_LEER:
            texto += f"\n… (recortado: el fichero ocupa {_tam(p.stat().st_size)}; usa «inicio» y «cantidad» para leer por partes)"
    if inicio or cantidad:
        lineas = texto.split("\n")
        try:
            i = max(1, int(inicio or 1))
            n = max(1, min(2000, int(cantidad or 200)))
        except (TypeError, ValueError):
            i, n = 1, 200
        texto = "\n".join(f"{k}: {l}" for k, l in enumerate(lineas[i - 1:i - 1 + n], i))
    return texto


def _buscar(carpeta: Carpeta, patron: str, ruta: str = ".", filtro: str | None = None, **_) -> str:
    base = carpeta.resolver(ruta)
    try:
        rx = re.compile(patron, re.I)
    except re.error as e:
        raise ErrorAccion(f"patrón inválido: {e}") from None
    hits: list[str] = []
    vistos = 0

    def candidatos():
        if base.is_file():
            yield base
            return
        for raiz, dirs, ficheros in os.walk(base):
            dirs[:] = [d for d in dirs if d not in CARPETAS_PESADAS]
            for f in ficheros:
                yield Path(raiz) / f

    for p in candidatos():
        if filtro and not fnmatch.fnmatch(p.name.lower(), str(filtro).lower()):
            continue
        vistos += 1
        if vistos > MAX_FICHEROS_BUSCAR:
            hits.append(f"… (búsqueda cortada tras {MAX_FICHEROS_BUSCAR} ficheros: acota la ruta o el filtro)")
            break
        try:
            if p.stat().st_size > 2_000_000:
                continue
            with p.open("rb") as f:
                datos = f.read()
            if b"\x00" in datos[:4000]:
                continue
            for n, linea in enumerate(_decodificar(datos).splitlines(), 1):
                if rx.search(linea):
                    hits.append(f"{carpeta.relativa(p)}:{n}: {linea.strip()[:200]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n… (más de 200 coincidencias)"
        except OSError:
            continue
    return "\n".join(hits) or "(sin coincidencias)"


def _web(carpeta: Carpeta, url: str, guardar_en: str | None = None, **_) -> str:
    datos, tipo, charset, final = _descargar(str(url).strip())
    if guardar_en:
        destino = carpeta.resolver(guardar_en)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(datos)
        return f"Descargado {final} → {carpeta.relativa(destino)} ({_tam(len(datos))})"
    if "pdf" in tipo or datos[:5] == b"%PDF-":
        return (f"{final} es un PDF de {_tam(len(datos))}. No se puede leer como texto aquí: descárgalo con "
                "«guardar_en» y, si el equipo tiene pdftotext, conviértelo con ejecutar.")
    texto = datos.decode(charset, errors="replace")
    if "html" in tipo or texto.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        titulo, texto = _html_a_texto(texto)
    else:
        titulo = ""
    corte = 20000
    resumen = texto[:corte] + (f"\n… (recortado; la página tiene {len(texto)} caracteres)" if len(texto) > corte else "")
    return f"URL: {final}\nTítulo: {titulo or '(sin título)'}\n\n{resumen}"


def _buscar_web(carpeta: Carpeta, consulta: str, **_) -> str:
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": consulta, "kl": "es-es"})
    datos, _tipo, charset, _final = _descargar(url)
    h = datos.decode(charset, errors="replace")
    resultados = []
    for m in re.finditer(r'(?s)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|\Z)', h):
        enlace = html_mod.unescape(m.group(1))
        if enlace.startswith("//"):
            enlace = "https:" + enlace
        params = urllib.parse.parse_qs(urllib.parse.urlparse(enlace).query)
        if "uddg" in params:
            enlace = params["uddg"][0]
        if "duckduckgo.com/y.js" in enlace:
            continue  # anuncio
        titulo = html_mod.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        snip = re.search(r'(?s)class="result__snippet"[^>]*>(.*?)</a>', m.group(3))
        texto = html_mod.unescape(re.sub(r"<[^>]+>", "", snip.group(1))).strip() if snip else ""
        resultados.append((titulo, enlace, texto))
        if len(resultados) >= 8:
            break
    if not resultados:
        raise ErrorAccion("el buscador no devolvió resultados (puede haber bloqueado la búsqueda automática); "
                          "prueba la herramienta web con una URL concreta")
    return "\n\n".join(f"{i}. {t}\n   {u}\n   {s}" for i, (t, u, s) in enumerate(resultados, 1))


# --------------------------------------------------------------------------- herramientas que modifican
def _escribir(carpeta: Carpeta, ruta: str, contenido: str = "", **_) -> str:
    p = carpeta.resolver(ruta)
    if p.is_dir():
        raise ErrorAccion(f"{ruta} es una carpeta")
    existia = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(contenido or "", encoding="utf-8")
    return f"{'Sobrescrito' if existia else 'Creado'} {carpeta.relativa(p)} ({len(contenido or '')} caracteres)"


def _editar(carpeta: Carpeta, ruta: str, buscar: str = "", reemplazar: str = "", **_) -> str:
    p = carpeta.resolver(ruta)
    if not p.is_file():
        raise ErrorAccion(f"no existe: {ruta}")
    texto = _decodificar(p.read_bytes())
    veces = texto.count(buscar) if buscar else 0
    if veces == 0:
        raise ErrorAccion("el fragmento a sustituir no aparece en el fichero (cópialo exactamente, sin [OCULTO])")
    if veces > 1:
        raise ErrorAccion(f"el fragmento aparece {veces} veces: amplíalo para que sea único")
    p.write_text(texto.replace(buscar, reemplazar or "", 1), encoding="utf-8")
    return f"Editado {carpeta.relativa(p)}"


def _borrar(carpeta: Carpeta, ruta: str, **_) -> str:
    p = carpeta.resolver(ruta)
    if p == carpeta.raiz:
        raise ErrorAccion("no se borra la carpeta de trabajo entera")
    if not p.exists():
        raise ErrorAccion(f"no existe: {ruta}")
    if p.is_dir() and not p.is_symlink():
        n = sum(1 for _ in p.rglob("*"))
        shutil.rmtree(p)
        return f"Borrada la carpeta {carpeta.relativa(p)} ({n} elementos)"
    p.unlink()
    return f"Borrado {carpeta.relativa(p)}"


def _crear_documento(carpeta: Carpeta, ruta: str, contenido: str = "", titulo: str | None = None, **_) -> str:
    p = carpeta.resolver(ruta)
    return "Creado " + documentos.guardar_documento(p, contenido or "", titulo) + f" en {carpeta.relativa(p.parent)}"


def _crear_hoja(carpeta: Carpeta, ruta: str, filas=None, **_) -> str:
    p = carpeta.resolver(ruta)
    return "Creada " + documentos.guardar_hoja(p, filas or []) + f" en {carpeta.relativa(p.parent)}"


def _matar(proc: subprocess.Popen) -> None:
    try:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=15)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def orden_powershell(comando: str) -> list[str]:
    """PowerShell con el script codificado: así las comillas y los $ del comando llegan intactos."""
    script = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $OutputEncoding=[System.Text.Encoding]::UTF8; "
              "$ProgressPreference='SilentlyContinue'; " + comando)
    codificado = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-OutputFormat", "Text",
            "-EncodedCommand", codificado]


def limpiar_clixml(texto: str) -> str:
    """PowerShell a veces escribe sus errores como XML (#< CLIXML): se dejan solo los mensajes."""
    if "#< CLIXML" not in texto:
        return texto
    mensajes = re.findall(r'<S S="Error">(.*?)</S>', texto, re.S)
    limpio = "".join(html_mod.unescape(m) for m in mensajes)
    return re.sub(r"_x000D__x000A_|_x000A_", "\n", limpio).strip()


class _Agotado(Exception):
    """El proceso superó su tiempo; lleva la salida parcial."""
    def __init__(self, out: bytes, err: bytes):
        super().__init__("tiempo agotado")
        self.parcial = (_decodificar(out) + _decodificar(err))[-3000:]


def _lanzar(orden: list[str], cwd: str, env: dict, timeout: int) -> tuple[int, bytes, bytes]:
    if platform.system() == "Windows":
        extra = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    else:
        extra = {"start_new_session": True}
    proc = subprocess.Popen(orden, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=env, **extra)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _matar(proc)
        out, err = proc.communicate()
        raise _Agotado(out or b"", err or b"") from None
    return proc.returncode, out or b"", err or b""


def _formatear(codigo: int, salida: str, errores: str, nota: str = "") -> str:
    if errores.strip():
        salida += "\n[errores]\n" + errores
    if len(salida) > MAX_SALIDA:
        salida = salida[:MAX_SALIDA] + f"\n… (salida recortada; tenía {len(salida)} caracteres)"
    return f"[código de salida {codigo}]{nota}\n{salida}".rstrip()


def _pista_permisos() -> str:
    metodo = metodo_elevacion()
    if metodo == "ya":
        return ""
    if metodo:
        return ('[SARA] Parece que a esta orden le faltan permisos de administrador. Si de verdad los necesita, '
                'propón la misma orden con "administrador": true: SARA se los pedirá al usuario.')
    return ("[SARA] Parece que a esta orden le faltan permisos de administrador y en este equipo SARA no puede "
            "pedirlos (habría que arrancar SARA como administrador o con sudo). Explícaselo al usuario o busca otra vía.")


def _ejecutar(carpeta: Carpeta, comando: str, administrador=None, **_) -> str:
    ok, motivo = validar_comando(comando)
    if not ok:
        raise ErrorAccion(motivo)
    env = {k: v for k, v in os.environ.items() if k not in carpeta.excluir_env}
    env["SARA_AGENTE"] = "1"
    elevar = _verdadero(administrador)
    if elevar and not proceso_administrador():
        return _ejecutar_elevado(carpeta, comando, env)
    if platform.system() == "Windows":
        orden = orden_powershell(comando)
    else:
        bash = shutil.which("bash")
        orden = [bash, "-c", comando] if bash else ["/bin/sh", "-c", comando]
    try:
        codigo, out, err = _lanzar(orden, str(carpeta.raiz), env, carpeta.timeout)
    except _Agotado as e:
        raise ErrorAccion(f"el comando superó el límite de {carpeta.timeout} s y se detuvo. Última salida:\n{e.parcial}") from None
    salida = _decodificar(out)
    errores = limpiar_clixml(_decodificar(err))
    texto = _formatear(codigo, salida, errores, " · como administrador" if elevar else "")
    if not elevar and (codigo != 0 or errores.strip()) and _NEGADO.search(salida + "\n" + errores):
        pista = _pista_permisos()
        if pista:
            texto += "\n\n" + pista
    return texto


# ---------------------------------------------------------------- ejecución con permisos de administrador
def _ejecutar_elevado(carpeta: Carpeta, comando: str, env: dict) -> str:
    metodo = metodo_elevacion()
    if metodo == "uac":
        return _ejecutar_uac(carpeta, comando, env)
    orden = orden_elevada_unix(metodo, comando, str(carpeta.raiz))
    if orden is None:
        raise ErrorAccion("esta orden necesita permisos de administrador y en este equipo SARA no puede pedirlos: "
                          "arranca SARA como administrador (o con sudo) o hazlo tú a mano.")
    espera = carpeta.timeout + (ESPERA_PERMISO_S if metodo in ("pkexec", "macos") else 0)
    try:
        codigo, out, err = _lanzar(orden, str(carpeta.raiz), env, espera)
    except _Agotado as e:
        raise ErrorAccion(f"se acabó el tiempo ({espera} s) esperando el permiso de administrador o la orden. "
                          f"Última salida:\n{e.parcial}") from None
    salida, errores = _decodificar(out), _decodificar(err)
    cancelado = ((metodo == "pkexec" and codigo in (126, 127)
                  and re.search(r"not authorized|dismissed|no autorizad|cancel", errores, re.I))
                 or (metodo == "macos" and "-128" in errores))
    if cancelado:
        raise ErrorAccion("no diste permiso de administrador (cancelaste la ventana o la contraseña no era válida), "
                          "así que no se ha ejecutado nada.")
    return _formatear(codigo, salida, errores, " · como administrador")


def orden_elevada_unix(metodo: str | None, comando: str, cwd: str) -> list[str] | None:
    shell = shutil.which("bash") or "/bin/sh"
    if metodo == "sudo":
        return ["sudo", "-n", "--", shell, "-c", comando]
    if metodo == "pkexec":
        return ["pkexec", shell, "-c", f"cd {shlex.quote(cwd)} && {comando}"]
    if metodo == "macos":
        texto = f"cd {shlex.quote(cwd)} && {comando}"
        literal = '"' + texto.replace("\\", "\\\\").replace('"', '\\"') + '"'
        return ["osascript", "-e", f"do shell script {literal} with administrator privileges"]
    return None


def _literal_ps(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _ticks_net(dt: datetime) -> int:
    """Instante en «ticks» de .NET (100 ns desde el año 1): PowerShell lo compara sin interpretar fechas."""
    return (dt - datetime(1, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1) * 10


def scripts_uac(comando: str, cwd: str, dir_tmp: str, timeout_s: int, ahora: datetime | None = None,
                espera_s: int = ESPERA_PERMISO_S, simular: bool = False) -> dict:
    """Prepara una orden para Windows con permisos de administrador.

    - interior: lo que corre ya elevado. Si ha caducado (nadie respondió a tiempo a la ventana) no hace nada;
      si no, ejecuta la orden igual que una normal y deja salida, errores y código en dir_tmp.
    - huella: SHA-256 del interior. El proceso elevado lee el script del disco y solo lo ejecuta si su huella
      coincide, así que nada puede cambiarlo entre que SARA lo escribe y Windows lo eleva.
    - lanzador: lo que corre SARA (sin permisos): pide la elevación (Start-Process -Verb RunAs) y espera.
      `simular` quita el -Verb RunAs para poder probar todo el camino sin ventana de permisos.
    """
    ahora = ahora or datetime.now(timezone.utc)
    limite = _ticks_net(ahora + timedelta(seconds=espera_s))
    argumentos_orden = " ".join(orden_powershell(comando)[1:])   # -NoProfile … -EncodedCommand <base64>
    interior = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$d = {_literal_ps(dir_tmp)}\n"
        "function Fin($n, $v) { [IO.File]::WriteAllText((Join-Path $d $n), [string]$v) }\n"
        f"if ([DateTime]::UtcNow.Ticks -gt {limite}) {{ Fin 'caducada.txt' 1; exit 3 }}\n"
        "try {\n"
        f"  $p = Start-Process -FilePath 'powershell.exe' -ArgumentList {_literal_ps(argumentos_orden)} "
        f"-WorkingDirectory {_literal_ps(cwd)} -RedirectStandardOutput (Join-Path $d 'salida.txt') "
        "-RedirectStandardError (Join-Path $d 'errores.txt') -NoNewWindow -PassThru\n"
        "  $null = $p.Handle\n"
        f"  if (-not $p.WaitForExit({int(timeout_s) * 1000})) {{\n"
        "    & cmd.exe /c ('taskkill /T /F /PID ' + $p.Id + ' >nul 2>nul')\n"
        "    Fin 'tiempo.txt' 1; $c = 124\n"
        "  } else { $p.WaitForExit(); $c = $p.ExitCode }\n"
        "} catch {\n"
        "  Fin 'fallo.txt' $_.Exception.Message; $c = 1\n"
        "}\n"
        "Fin 'codigo.txt' $c\n"
        "exit $c\n")
    ruta = os.path.join(dir_tmp, "orden.ps1")
    huella = hashlib.sha256(interior.encode("utf-8")).hexdigest().upper()
    elevado = (f"$f={_literal_ps(ruta)};$t=[IO.File]::ReadAllText($f,[Text.Encoding]::UTF8);"
               "$h=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash("
               "[Text.Encoding]::UTF8.GetBytes($t))).Replace('-','');"
               f"if($h -ne '{huella}'){{exit 9}};& ([ScriptBlock]::Create($t));exit $LASTEXITCODE")
    args_elevado = ("-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand "
                    + base64.b64encode(elevado.encode("utf-16-le")).decode("ascii"))
    verbo = "" if simular else "-Verb RunAs "
    lanzador = (
        "try {\n"
        f"  $p = Start-Process -FilePath 'powershell.exe' {verbo}-WindowStyle Hidden -Wait -PassThru -ErrorAction Stop "
        f"-ArgumentList '{args_elevado}'\n"
        "} catch {\n"
        "  $e = $_.Exception; $n = 0\n"
        "  while ($e) { if ($e -is [ComponentModel.Win32Exception]) { $n = $e.NativeErrorCode }; $e = $e.InnerException }\n"
        "  if ($n -eq 1223 -or \"$($_.Exception.Message)\" -match 'cancel') "
        "{ [Console]::Error.WriteLine('SARA_UAC_RECHAZADO'); exit 1223 }\n"
        "  [Console]::Error.WriteLine('SARA_UAC_ERROR ' + $_.Exception.Message); exit 1\n"
        "}\n"
        "$c = 0; try { if ($null -ne $p.ExitCode) { $c = [int]$p.ExitCode } } catch { }\n"
        "exit $c\n")
    return {"interior": interior, "ruta": ruta, "huella": huella, "lanzador": lanzador, "args_elevado": args_elevado}


def _ejecutar_uac(carpeta: Carpeta, comando: str, env: dict, simular: bool = False) -> str:
    dir_tmp = tempfile.mkdtemp(prefix="sara-admin-")
    try:
        s = scripts_uac(comando, str(carpeta.raiz), dir_tmp, carpeta.timeout, simular=simular)
        with open(s["ruta"], "wb") as f:      # binario: sin cambiar los saltos de línea (la huella es de estos bytes)
            f.write(s["interior"].encode("utf-8"))
        espera = ESPERA_PERMISO_S + carpeta.timeout + 30
        try:
            codigo, _, err = _lanzar(orden_powershell(s["lanzador"]), str(carpeta.raiz), env, espera)
        except _Agotado:
            raise ErrorAccion(f"se acabó el tiempo ({espera} s) esperando la ventana de permisos de Windows o la orden. "
                              "Si la ventana sigue abierta, pulsa «No»: ya no ejecutaría nada.") from None
        return leer_resultado_uac(dir_tmp, codigo, _decodificar(err))
    finally:
        shutil.rmtree(dir_tmp, ignore_errors=True)


def leer_resultado_uac(dir_tmp: str, codigo_lanzador: int, errores_lanzador: str) -> str:
    d = Path(dir_tmp)

    def leer(nombre: str) -> str:
        p = d / nombre
        return _decodificar(p.read_bytes()).lstrip("﻿") if p.exists() else ""

    if (d / "codigo.txt").exists():
        try:
            codigo = int(leer("codigo.txt").strip() or "1")
        except ValueError:
            codigo = 1
        errores = limpiar_clixml(leer("errores.txt"))
        if (d / "fallo.txt").exists():
            errores = (errores + "\n" + leer("fallo.txt")).strip()
        if (d / "tiempo.txt").exists():
            errores = (errores + "\nLa orden superó el límite de tiempo y se detuvo.").strip()
        return _formatear(codigo, leer("salida.txt"), errores, " · como administrador")
    if (d / "caducada.txt").exists():
        raise ErrorAccion("diste permiso en la ventana de Windows cuando la orden ya había caducado: no se ha ejecutado nada.")
    if codigo_lanzador == 1223 or "SARA_UAC_RECHAZADO" in errores_lanzador:
        raise ErrorAccion("no diste permiso en la ventana de Windows (UAC), así que no se ha ejecutado nada.")
    if codigo_lanzador == 9:
        raise ErrorAccion("la orden preparada cambió antes de ejecutarse; por seguridad no se ha ejecutado.")
    detalle = limpiar_clixml(errores_lanzador).replace("SARA_UAC_ERROR", "").strip()
    raise ErrorAccion("no se pudo ejecutar la orden como administrador" + (f": {detalle}" if detalle else "."))


def _abrir(carpeta: Carpeta, objetivo: str, **_) -> str:
    obj = str(objetivo).strip()
    es_url = bool(re.match(r"^(https?|mailto):", obj, re.I))
    ruta = None
    if not es_url:
        p = Path(obj).expanduser()
        p = p if p.is_absolute() else carpeta.raiz / obj
        if p.exists():
            ruta = p.resolve()
            obj = str(ruta)
    sistema = platform.system()
    silencio = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if sistema == "Windows":
        os.startfile(obj)  # type: ignore[attr-defined]  # ficheros, carpetas, URL y programas del PATH
    elif sistema == "Darwin":
        subprocess.Popen(["open", obj] if (es_url or ruta) else ["open", "-a", obj], **silencio)
    elif "microsoft" in platform.release().lower():  # WSL: se abre en Windows
        destino = obj
        if ruta:
            r = subprocess.run(["wslpath", "-w", obj], capture_output=True, text=True)
            destino = r.stdout.strip() or obj
        for orden in (["wslview", obj], ["explorer.exe", destino], ["cmd.exe", "/c", "start", "", destino]):
            try:
                subprocess.Popen(orden, start_new_session=True, **silencio)
                break
            except FileNotFoundError:
                continue
        else:
            raise ErrorAccion("no hay forma de abrir programas de Windows desde este WSL")
    else:
        if es_url or ruta:
            if not shutil.which("xdg-open"):
                raise ErrorAccion("no hay escritorio gráfico (xdg-open) para abrirlo")
            subprocess.Popen(["xdg-open", obj], start_new_session=True, **silencio)
        elif shutil.which(obj):
            subprocess.Popen([obj], start_new_session=True, **silencio)
        else:
            raise ErrorAccion(f"no encuentro {obj!r}: ni es un fichero de la carpeta ni un programa instalado")
    return f"Abierto: {obj}"


_HERRAMIENTAS = {
    "listar": _listar, "leer": _leer, "buscar": _buscar, "web": _web, "buscar_web": _buscar_web,
    "escribir": _escribir, "editar": _editar, "borrar": _borrar, "crear_documento": _crear_documento,
    "crear_hoja": _crear_hoja, "ejecutar": _ejecutar, "abrir": _abrir,
}


def preparar(carpeta: Carpeta, accion: dict) -> dict:
    """Completa datos que dependen del equipo (p. ej. si lo que se borra es una carpeta)."""
    a = dict(accion)
    if a.get("herramienta") == "borrar":
        try:
            a["_es_carpeta"] = carpeta.resolver(a.get("ruta")).is_dir()
        except ValueError:
            a["_es_carpeta"] = False
    return a


def ejecutar_accion(carpeta: Carpeta, accion: dict) -> dict:
    """Ejecuta una acción ya aprobada (o de lectura). Devuelve {ok, salida, modifica}."""
    h = (accion or {}).get("herramienta")
    if h not in _HERRAMIENTAS:
        return {"ok": False, "salida": f"herramienta desconocida: {h}", "modifica": False}
    ok, motivo = validar_accion(accion)
    if not ok:
        return {"ok": False, "salida": motivo, "modifica": h in MODIFICA}
    args = {k: v for k, v in accion.items() if k != "herramienta" and not k.startswith("_") and k != "pensamiento"}
    try:
        salida = _HERRAMIENTAS[h](carpeta, **args)
        return {"ok": True, "salida": _redactar(str(salida)), "modifica": es_modificacion(accion)}
    except TypeError as e:
        return {"ok": False, "salida": f"argumentos inválidos para {h}: {e}", "modifica": es_modificacion(accion)}
    except (ErrorAccion, ValueError, OSError) as e:
        return {"ok": False, "salida": _redactar(str(e)), "modifica": es_modificacion(accion)}
