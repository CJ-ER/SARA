"""Cliente HTTP mínimo (urllib) con clasificación de errores para SARA."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from .base import ErrorProveedor

USER_AGENT = "SARA/1.0 (+https://github.com/)"


def _clasificar(codigo: int) -> str:
    if codigo in (401, 403):
        return "autenticacion"
    if codigo in (402, 429):
        return "cuota"
    if codigo in (408, 504):
        return "timeout"
    if codigo == 404:
        return "no_disponible"
    return "error"


def _mensaje_error(cuerpo: bytes) -> str:
    try:
        datos = json.loads(cuerpo.decode("utf-8", errors="replace"))
        err = datos.get("error", datos)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or err)[:500]
        return str(err)[:500]
    except Exception:
        return cuerpo.decode("utf-8", errors="replace")[:300]


def peticion_json(url: str, cuerpo: dict | None, cabeceras: dict, timeout: float, metodo: str = "POST") -> dict:
    datos = None if cuerpo is None else json.dumps(cuerpo).encode("utf-8")
    cab = {"User-Agent": USER_AGENT, "Accept": "application/json", **cabeceras}
    if datos is not None:
        cab["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=datos, headers=cab, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            crudo = resp.read()
    except urllib.error.HTTPError as e:
        cuerpo_err = e.read() if hasattr(e, "read") else b""
        raise ErrorProveedor(_clasificar(e.code), f"HTTP {e.code}: {_mensaje_error(cuerpo_err)}", e.code) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise ErrorProveedor("timeout", f"Tiempo de espera agotado ({timeout:.0f} s)") from None
        raise ErrorProveedor("no_disponible", f"No se pudo conectar: {e.reason}") from None
    except (socket.timeout, TimeoutError):
        raise ErrorProveedor("timeout", f"Tiempo de espera agotado ({timeout:.0f} s)") from None
    except ConnectionError as e:
        raise ErrorProveedor("no_disponible", f"Conexión interrumpida: {e}") from None
    try:
        respuesta = json.loads(crudo.decode("utf-8"))
    except ValueError:
        raise ErrorProveedor("invalida", "La API devolvió algo que no es JSON") from None
    if not isinstance(respuesta, dict):
        raise ErrorProveedor("invalida", "Formato de respuesta inesperado")
    return respuesta
