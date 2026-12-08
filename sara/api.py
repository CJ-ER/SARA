"""API / UI: servidor HTTP de SARA (solo biblioteca estándar).

Expone la API JSON y la interfaz web. No permite saltarse los controles del
CORE: todas las acciones pasan por los mismos métodos y validaciones.
"""

from __future__ import annotations

import base64
import errno
import json
import mimetypes
import os
import re
import subprocess
import sys
import textwrap
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, agente as agente_mod
from .agente_ciclo import ErrorAgente
from .core import ErrorValidacion, Sara
from .providers.registry import USUARIO
from .servidores import ErrorConexion, probar_conexion
from .logs import evento, log
from .providers.demo import EJEMPLOS

WEB = Path(__file__).resolve().parent / "web"
_log = log("api")

CABECERAS_SEGURIDAD = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


# En el modo público (multiusuario) solo existen estas rutas: lo demás es global o toca el equipo.
RUTAS_MODO_PUBLICO = {
    ("GET", "/api/salud"), ("GET", "/api/estado"), ("GET", "/api/modelos"), ("GET", "/api/tareas"),
    ("POST", "/api/tareas"), ("GET", "/api/tareas/{tid}"), ("POST", "/api/validar-claves"),
    ("POST", "/api/tareas/{tid}/revision"),
}
_LOOPBACK = ("127.0.0.1", "localhost", "[::1]", "::1")


class Ruta:
    def __init__(self, metodo: str, patron: str, funcion, admin: bool = False, publica: bool = False):
        self.metodo = metodo
        self.patron = patron
        self.regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[A-Za-z0-9_\-\.:]+)", patron) + "$")
        self.funcion = funcion
        self.admin = admin
        self.publica = publica


class Aplicacion:
    def __init__(self, sistema: Sara):
        self.s = sistema
        self._planificando: set[str] = set()
        self._plan_error: dict[str, str] = {}
        self._publico = sistema.cfg["publico"]
        self._sin_token = not sistema.cfg.token
        self._enlace_local = sistema.cfg["servidor"]["host"] in _LOOPBACK
        self.rutas = [
            Ruta("GET", "/api/salud", self.salud, publica=True),
            Ruta("GET", "/api/estado", self.estado, publica=True),
            Ruta("GET", "/api/modelos", self.modelos),
            Ruta("POST", "/api/modelos/detectar", self.detectar, admin=True),
            Ruta("POST", "/api/modelos/{mid}/estado", self.estado_modelo, admin=True),
            Ruta("GET", "/api/tareas", self.tareas),
            Ruta("POST", "/api/tareas", self.crear_tarea),
            Ruta("GET", "/api/tareas/{tid}", self.tarea),
            Ruta("GET", "/api/tareas/{tid}/evidencias", self.evidencias),
            Ruta("GET", "/api/tareas/{tid}/arreglos", self.arreglos),
            Ruta("POST", "/api/validar-claves", self.validar_claves),
            Ruta("POST", "/api/tareas/{tid}/plan-arreglos", self.plan_arreglos, admin=True),
            Ruta("POST", "/api/tareas/{tid}/aplicar-arreglos", self.aplicar_arreglos, admin=True),
            Ruta("POST", "/api/tareas/{tid}/descartar-arreglo", self.descartar_arreglo, admin=True),
            Ruta("GET", "/api/servidores", self.servidores),
            Ruta("POST", "/api/servidores", self.guardar_servidor, admin=True),
            Ruta("POST", "/api/servidores/{sid}/eliminar", self.eliminar_servidor, admin=True),
            Ruta("POST", "/api/servidores/{sid}/probar", self.probar_servidor, admin=True),
            Ruta("POST", "/api/auditorias", self.crear_auditoria, admin=True),
            Ruta("POST", "/api/tareas/{tid}/revision", self.revision),
            Ruta("GET", "/api/elecciones", self.elecciones),
            Ruta("POST", "/api/elecciones/extraordinaria", self.extraordinaria, admin=True),
            Ruta("GET", "/api/aprendizaje", self.aprendizaje),
            Ruta("POST", "/api/errores/{cid}/confirmar", self.confirmar_error, admin=True),
            Ruta("POST", "/api/errores/{cid}/descartar", self.descartar_error, admin=True),
            Ruta("POST", "/api/recuperaciones/{mid}/lanzar", self.lanzar_recuperacion, admin=True),
            Ruta("GET", "/api/auditoria", self.auditoria),
            Ruta("GET", "/api/auditoria/verificar", self.verificar),
            Ruta("GET", "/api/metricas", self.metricas),
            Ruta("GET", "/api/config", self.config),
            Ruta("GET", "/api/agente/entorno", self.agente_entorno),
            Ruta("POST", "/api/agente", self.crear_agente, admin=True),
            Ruta("POST", "/api/agente/{tid}/aprobar", self.agente_aprobar, admin=True),
            Ruta("POST", "/api/agente/{tid}/descartar", self.agente_descartar, admin=True),
            Ruta("POST", "/api/agente/{tid}/responder", self.agente_responder, admin=True),
            Ruta("POST", "/api/agente/{tid}/modo", self.agente_modo, admin=True),
            Ruta("POST", "/api/agente/{tid}/detener", self.agente_detener, admin=True),
            Ruta("POST", "/api/agente/{tid}/continuar", self.agente_continuar, admin=True),
        ]
        if self._publico:
            self.rutas = [r for r in self.rutas if (r.metodo, r.patron) in RUTAS_MODO_PUBLICO]

    def agente_permitido(self) -> tuple[bool, str]:
        """El agente ejecuta cosas en este equipo: solo en local o con token."""
        if self._publico:
            return False, "El agente no está disponible en la versión compartida de SARA."
        if self._sin_token and not self._enlace_local:
            return False, "SARA está abierto a la red sin token: define SARA_TOKEN para usar el agente."
        return True, ""

    # -- manejadores ----------------------------------------------------------------------
    def salud(self, **_):
        return {"ok": True, "version": __version__}

    def estado(self, cliente=None, **_):
        s = self.s
        demo = s.reg.modo_demo_activo()
        if s.cfg["publico"]:
            # No hay elección global: la jueza rota entre los modelos del usuario en cada consulta.
            # Mostramos la que actuó en su última tarea (si ya hay alguna).
            jueza = None
            for t in s.listar_tareas(20, cliente=cliente):
                if t.get("jueza"):
                    jueza = {"nombre": t["jueza"], "rota": True}
                    break
            eleccion_fallida = None
        else:
            vigente = s.elecciones.vigente()
            jueza = ({"id": vigente["jueza_id"], "nombre": s.nombre(vigente["jueza_id"]),
                      "suplente": s.nombre(vigente["suplente_id"])} if vigente else None)
            eleccion_fallida = (lambda f: {"motivo": f.get("motivo"), "creada_en": f.get("creada_en")} if f else None)(
                s.elecciones.ultima_fallida())
        return {
            "version": __version__,
            "publico": s.cfg["publico"],
            "modo_demo": demo,
            "motivo_demo": s.reg.motivo_demo(),
            "requiere_token": s.seguridad.requiere_token,
            "periodo": s.elecciones.periodo_actual(),
            "jueza": jueza,
            "jueza_rota": s.cfg["publico"],
            "eleccion_fallida": eleccion_fallida,
            "modelos_disponibles": len(s.reg.disponibles()),
            "agente": dict(zip(("disponible", "motivo"), self.agente_permitido())),
            "ejemplos": EJEMPLOS if demo else [],
            "limites": {"max_caracteres_peticion": s.cfg["tareas"]["max_caracteres_peticion"],
                        "retencion_dias_defecto": s.cfg["tareas"]["retencion_dias_defecto"],
                        "presupuesto_tarea_usd": s.cfg["tareas"]["presupuesto_tarea_usd"]},
        }

    def modelos(self, **_):
        return {"modelos": self.s.modelos(), "modo_demo": self.s.reg.modo_demo_activo()}

    def detectar(self, **_):
        return {"nuevos": self.s.reg.autodetectar_locales()}

    def estado_modelo(self, mid, cuerpo, actor, **_):
        return self.s.fijar_estado_modelo(mid, str(cuerpo.get("estado", "")), actor=actor)

    def tareas(self, query, cliente=None, **_):
        limite = min(200, max(1, int((query.get("limite") or ["50"])[0])))
        return {"tareas": self.s.listar_tareas(limite, cliente=cliente if self._publico else None)}

    def crear_tarea(self, cuerpo, actor, cliente=None, **_):
        tarea = self.s.crear_tarea(
            cuerpo.get("peticion", ""),
            modelos=cuerpo.get("modelos") or None,
            sensibilidad=cuerpo.get("sensibilidad", "normal"),
            retencion_dias=cuerpo.get("retencion_dias"),
            alto_impacto=bool(cuerpo.get("alto_impacto")),
            presupuesto_usd=cuerpo.get("presupuesto_usd"),
            actor=actor,
            conversacion=cuerpo.get("conversacion") or None,
            cliente=cliente if self._publico else None,
        )
        if not tarea.get("duplicada"):
            self.s.lanzar(tarea["id"])
        return HTTPStatus.ACCEPTED, {"id": tarea["id"], "estado": tarea["estado"], "duplicada": bool(tarea.get("duplicada")),
                                     "conversacion_id": tarea.get("conversacion_id") or tarea["id"]}

    def evidencias(self, tid, **_):
        if self.s.tarea(tid) is None:
            raise KeyError(tid)
        return {"evidencias": self.s.evidencias(tid)}

    def validar_claves(self, **_):
        if not self._publico:
            return {"proveedores": {}, "modelos_reales": 0}
        return self.s.validar_claves()

    def arreglos(self, tid, **_):
        if self.s.tarea(tid) is None:
            raise KeyError(tid)
        return {"arreglos": self.s.arreglos(tid), "planificando": tid in self._planificando,
                "error_plan": self._plan_error.get(tid)}

    def plan_arreglos(self, tid, **_):
        if self.s.tarea(tid) is None:
            raise KeyError(tid)
        if tid in self._planificando:
            return HTTPStatus.ACCEPTED, {"planificando": True}

        def correr():
            try:
                self.s.planificar_arreglos(tid)
            except Exception as e:  # noqa: BLE001
                self._plan_error[tid] = str(e)
            finally:
                self._planificando.discard(tid)

        self._plan_error.pop(tid, None)
        self._planificando.add(tid)
        threading.Thread(target=correr, name=f"plan-{tid}", daemon=True).start()
        return HTTPStatus.ACCEPTED, {"planificando": True}

    def aplicar_arreglos(self, tid, cuerpo, actor, **_):
        ids = [str(i) for i in (cuerpo.get("ids") or [])]
        if not ids:
            return HTTPStatus.BAD_REQUEST, {"error": "No has indicado qué arreglos aplicar"}
        self.s.aud.registrar(actor, "aplicar_arreglos", tid, ids=ids)
        return self.s.aplicar_arreglos(tid, ids, actor=actor)

    def descartar_arreglo(self, tid, cuerpo, actor, **_):
        aid = str(cuerpo.get("id") or "")
        self.s.aud.registrar(actor, "descartar_arreglo", tid, arreglo=aid)
        return self.s.descartar_arreglo(tid, aid)

    def servidores(self, **_):
        return {"servidores": self.s.servidores.listar()}

    def guardar_servidor(self, cuerpo, actor, **_):
        srv = self.s.servidores.guardar(cuerpo)
        self.s.aud.registrar(actor, "servidor_guardado", srv["id"], nombre=srv["nombre"], host=srv["host"],
                             usuario=srv["usuario"], sudo=srv["sudo"])
        return srv

    def eliminar_servidor(self, sid, actor, **_):
        if not self.s.servidores.eliminar(sid):
            raise KeyError(sid)
        self.s.aud.registrar(actor, "servidor_eliminado", sid)
        return {"ok": True}

    def probar_servidor(self, sid, **_):
        srv = self.s.servidores.obtener(sid)
        if srv is None:
            raise KeyError(sid)
        try:
            return probar_conexion(srv)
        except ErrorConexion as e:
            return {"ok": False, "error": str(e)}

    def crear_auditoria(self, cuerpo, actor, **_):
        tarea = self.s.crear_auditoria(str(cuerpo.get("servidor") or ""), modelos=cuerpo.get("modelos") or None, actor=actor)
        if not tarea.get("duplicada"):
            self.s.lanzar(tarea["id"])
        return HTTPStatus.ACCEPTED, {"id": tarea["id"], "estado": tarea["estado"], "duplicada": bool(tarea.get("duplicada")),
                                     "conversacion_id": tarea.get("conversacion_id") or tarea["id"]}

    def tarea(self, tid, cliente=None, **_):
        t = self.s.tarea(tid)
        if t is None:
            raise KeyError(tid)
        if self._publico and (t.get("cliente") or None) != (cliente or None):
            raise KeyError(tid)
        e = self.s.expediente(tid)
        if e is None:
            raise KeyError(tid)
        return e

    def revision(self, tid, cuerpo, actor, cliente=None, **_):
        if self._publico and ((self.s.tarea(tid) or {}).get("cliente") or None) != (cliente or None):
            raise KeyError(tid)
        return self.s.revision_humana(tid, str(cuerpo.get("decision", "")), str(cuerpo.get("nota", "")), actor=actor)

    def elecciones(self, **_):
        return self.s.elecciones_resumen()

    def extraordinaria(self, cuerpo, actor, **_):
        motivo = str(cuerpo.get("motivo") or "Convocada manualmente")[:300]
        self.s.convocar_eleccion(motivo, actor=actor)
        return HTTPStatus.ACCEPTED, {"convocada": True, "motivo": motivo}

    def aprendizaje(self, **_):
        return self.s.aprendizaje_resumen()

    def confirmar_error(self, cid, cuerpo, actor, **_):
        return self.s.aprendizaje.confirmar_humano(cid, str(cuerpo.get("evidencia", "")), actor)

    def descartar_error(self, cid, cuerpo, actor, **_):
        return self.s.aprendizaje.descartar_humano(cid, str(cuerpo.get("motivo", "")), actor)

    def lanzar_recuperacion(self, mid, actor, **_):
        return HTTPStatus.ACCEPTED, self.s.lanzar_recuperacion(mid, actor=actor)

    def auditoria(self, query, **_):
        limite = min(1000, max(1, int((query.get("limite") or ["200"])[0])))
        return {"entradas": self.s.aud.listar(limite)}

    def verificar(self, **_):
        return self.s.aud.verificar()

    def metricas(self, **_):
        return self.s.metricas.resumen(self.s)

    def config(self, **_):
        return self.s.cfg.publico()

    # -- agente -----------------------------------------------------------------------------
    def _exigir_agente(self) -> None:
        ok, motivo = self.agente_permitido()
        if not ok:
            raise ErrorValidacion(motivo, 403)

    def agente_entorno(self, **_):
        ok, motivo = self.agente_permitido()
        if not ok:
            return {"disponible": False, "motivo": motivo}
        return {"disponible": True, "entorno": agente_mod.entorno(), "carpeta_defecto": str(agente_mod.carpeta_defecto()),
                "modo_defecto": self.s.cfg["agente"]["modo_defecto"], "modos": list(agente_mod.MODOS),
                "max_pasos": self.s.cfg["agente"]["max_pasos"]}

    def crear_agente(self, cuerpo, actor, **_):
        self._exigir_agente()
        t = self.s.agente.crear(
            str(cuerpo.get("peticion") or ""), carpeta=cuerpo.get("carpeta") or None, modo=cuerpo.get("modo") or None,
            modelos=cuerpo.get("modelos") or None, conversacion=cuerpo.get("conversacion") or None,
            presupuesto_usd=cuerpo.get("presupuesto_usd"), sensibilidad=cuerpo.get("sensibilidad", "normal"), actor=actor)
        if not t.get("duplicada"):
            self.s.agente.lanzar(t["id"])
        return HTTPStatus.ACCEPTED, {"id": t["id"], "estado": t["estado"], "duplicada": bool(t.get("duplicada")),
                                     "conversacion_id": t.get("conversacion_id") or t["id"]}

    def agente_aprobar(self, tid, cuerpo, actor, **_):
        self._exigir_agente()
        self.s.agente.aprobar(tid, str(cuerpo.get("paso") or ""), actor=actor, todo=bool(cuerpo.get("todo")))
        return HTTPStatus.ACCEPTED, {"ok": True}

    def agente_descartar(self, tid, cuerpo, actor, **_):
        self._exigir_agente()
        self.s.agente.descartar(tid, str(cuerpo.get("paso") or ""), str(cuerpo.get("motivo") or ""), actor=actor)
        return HTTPStatus.ACCEPTED, {"ok": True}

    def agente_responder(self, tid, cuerpo, actor, **_):
        self._exigir_agente()
        self.s.agente.responder(tid, str(cuerpo.get("paso") or ""), str(cuerpo.get("texto") or ""), actor=actor)
        return HTTPStatus.ACCEPTED, {"ok": True}

    def agente_modo(self, tid, cuerpo, actor, **_):
        self._exigir_agente()
        self.s.agente.cambiar_modo(tid, str(cuerpo.get("modo") or ""), actor=actor)
        return {"ok": True}

    def agente_detener(self, tid, actor, **_):
        self._exigir_agente()
        self.s.agente.detener(tid, actor=actor)
        return {"ok": True}

    def agente_continuar(self, tid, actor, **_):
        self._exigir_agente()
        self.s.agente.continuar(tid, actor=actor)
        return HTTPStatus.ACCEPTED, {"ok": True}


def crear_manejador(app: Aplicacion):
    s = app.s
    max_cuerpo = int(s.cfg["limites"]["max_cuerpo_bytes"])

    class Manejador(BaseHTTPRequestHandler):
        server_version = f"SARA/{__version__}"
        sys_version = ""

        def log_message(self, formato, *args):  # silencia el log por defecto en stderr
            _log.debug("%s %s", self.address_string(), formato % args)

        # -- respuestas --------------------------------------------------------------------
        def _enviar(self, codigo: int, cuerpo: bytes, tipo: str, cache: bool = False) -> None:
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.send_header("Cache-Control", "public, max-age=300" if cache else "no-store")
            for k, v in CABECERAS_SEGURIDAD.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(cuerpo)
            s.metricas.registrar_http(codigo)

        def _json(self, codigo: int, datos) -> None:
            cuerpo = json.dumps(datos, ensure_ascii=False, default=str).encode("utf-8")
            self._enviar(codigo, cuerpo, "application/json; charset=utf-8")

        def _error(self, codigo: int, mensaje: str) -> None:
            self._json(codigo, {"error": mensaje})

        # -- estáticos ---------------------------------------------------------------------
        def _estatico(self, ruta: str) -> None:
            if ruta in ("/", "/index.html"):
                fichero = WEB / "index.html"
            elif ruta.startswith("/static/"):
                fichero = (WEB / ruta[len("/static/"):]).resolve()
                if WEB.resolve() not in fichero.parents:
                    return self._error(404, "No encontrado")
            elif ruta == "/favicon.ico":
                fichero = WEB / "favicon.svg"
            else:
                return self._error(404, "No encontrado")
            if not fichero.is_file():
                return self._error(404, "No encontrado")
            tipo = mimetypes.guess_type(fichero.name)[0] or "application/octet-stream"
            if fichero.suffix == ".js":
                tipo = "text/javascript"
            if tipo.startswith("text/") or tipo in ("image/svg+xml", "text/javascript"):
                tipo += "; charset=utf-8"
            self._enviar(200, fichero.read_bytes(), tipo, cache=fichero.name != "index.html")

        # -- blindaje local ----------------------------------------------------------------
        def _origen_no_permitido(self) -> str | None:
            """Sin token y en este equipo, nadie más que la propia interfaz puede llamar a SARA.

            Evita que una web cualquiera abierta en tu navegador use SARA a tus espaldas (CSRF) o
            se haga pasar por localhost con un DNS trucado (DNS rebinding). Con token, el token protege.
            """
            if app._publico or not app._sin_token:
                return None
            host = (self.headers.get("Host") or "").strip().lower()
            if app._enlace_local:
                nombre = host.split("]")[0] + "]" if host.startswith("[") else host.rsplit(":", 1)[0]
                if nombre not in _LOOPBACK:
                    return "Host no permitido: abre SARA en http://127.0.0.1"
            origen = self.headers.get("Origin")
            if origen is not None and (origen == "null" or urlparse(origen).netloc.lower() != host):
                return "Petición bloqueada: viene de otra web"
            if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
                return "Petición bloqueada: viene de otra web"
            return None

        # -- despacho ----------------------------------------------------------------------
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            self._despachar("GET")

        def do_POST(self):
            self._despachar("POST")

        def _despachar(self, metodo: str) -> None:
            url = urlparse(self.path)
            ruta = url.path
            if ruta == "/metrics" and metodo == "GET":
                if not s.seguridad.autorizado(self.headers):
                    return self._error(401, "Falta el token de acceso")
                texto = s.metricas.prometheus(s).encode("utf-8")
                return self._enviar(200, texto, "text/plain; version=0.0.4; charset=utf-8")
            bloqueo = self._origen_no_permitido()
            if bloqueo:
                return self._error(403, bloqueo)
            if not ruta.startswith("/api/"):
                if metodo != "GET":
                    return self._error(405, "Método no permitido")
                return self._estatico(ruta)
            for r in app.rutas:
                m = r.regex.match(ruta)
                if not m:
                    continue
                if r.metodo != metodo:
                    continue
                if not r.publica and not s.seguridad.autorizado(self.headers, admin=r.admin):
                    return self._error(401 if not r.admin else 403,
                                       "Falta el token de acceso" if not r.admin else "Hace falta el token de administración")
                cuerpo = {}
                if metodo == "POST":
                    longitud = int(self.headers.get("Content-Length") or 0)
                    if longitud > max_cuerpo:
                        return self._error(413, "Petición demasiado grande")
                    if not s.seguridad.permitir(self.client_address[0]):
                        return self._error(429, "Demasiadas peticiones: espera un minuto")
                    if longitud:
                        try:
                            cuerpo = json.loads(self.rfile.read(longitud).decode("utf-8"))
                        except (ValueError, UnicodeDecodeError):
                            return self._error(400, "El cuerpo no es JSON válido")
                        if not isinstance(cuerpo, dict):
                            return self._error(400, "El cuerpo debe ser un objeto JSON")
                actor = "admin" if r.admin else "usuario"
                cliente, ficha = None, None
                if app._publico:
                    cliente = (self.headers.get("X-SARA-Cliente") or "").strip()[:64] or None
                    cfg_usuario = {}
                    bruto = self.headers.get("X-SARA-Config")
                    if bruto:
                        try:
                            cfg_usuario = json.loads(base64.b64decode(bruto).decode("utf-8"))
                            if not isinstance(cfg_usuario, dict):
                                cfg_usuario = {}
                        except Exception:
                            cfg_usuario = {}
                    if cliente:
                        s._sesiones[cliente] = cfg_usuario  # solo en memoria; nunca se escribe en disco
                    ficha = USUARIO.set(cfg_usuario)
                try:
                    resultado = r.funcion(**m.groupdict(), cuerpo=cuerpo, query=parse_qs(url.query),
                                          actor=actor, cliente=cliente)
                except ErrorValidacion as e:
                    return self._error(e.codigo, str(e))
                except ErrorAgente as e:
                    return self._error(e.codigo, str(e))
                except (ValueError,) as e:
                    return self._error(400, str(e))
                except KeyError as e:
                    return self._error(404, f"No existe: {e.args[0] if e.args else ''}")
                except Exception as e:
                    _log.exception("Error en %s %s", metodo, ruta)
                    return self._error(500, f"Error interno: {type(e).__name__}")
                finally:
                    if ficha is not None:
                        USUARIO.reset(ficha)
                if isinstance(resultado, tuple):
                    codigo, datos = resultado
                    return self._json(int(codigo), datos)
                return self._json(200, resultado)
            return self._error(404, "Ruta no encontrada")

    return Manejador


def es_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def abrir_navegador(url: str) -> None:
    def abrir():
        try:
            if es_wsl():
                for cmd in (["wslview", url], ["explorer.exe", url], ["cmd.exe", "/c", "start", "", url]):
                    try:
                        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return
                    except FileNotFoundError:
                        continue
            webbrowser.open(url)
        except Exception:
            pass

    threading.Timer(0.8, abrir).start()


def _puerto_no_disponible(e: OSError) -> bool:
    """Ocupado (EADDRINUSE / 10048) o, en Windows, reservado o tomado en exclusiva (10013, WSAEACCES)."""
    return (e.errno in (errno.EADDRINUSE, errno.EACCES, getattr(errno, "WSAEADDRINUSE", -1), 10048)
            or getattr(e, "winerror", None) in (10048, 10013))


def _abrir_puerto(sistema: Sara, host: str, puerto: int, manejador, explicito: bool = False):
    """Abre el servidor en un puerto que se pueda usar.

    Windows reserva bloques enteros de puertos para WSL, Hyper-V o Docker, y esos bloques cambian
    con cada arranque del equipo. Si el puerto habitual y sus vecinos no se pueden usar, se prueban
    otras zonas y, como último recurso, un puerto libre que asigna el sistema. El puerto que funcione
    se recuerda en data/puerto.txt para que la dirección de SARA no cambie en cada arranque.
    """
    recordatorio = None
    if sistema.bd.ruta and sistema.bd.ruta != ":memory:":
        recordatorio = Path(sistema.bd.ruta).parent / "puerto.txt"
    candidatos: list[int] = []
    if not explicito and recordatorio and recordatorio.is_file():
        try:
            candidatos.append(int(recordatorio.read_text(encoding="utf-8").strip()))
        except ValueError:
            pass
    candidatos += [puerto + i for i in range(11)]
    if not explicito:
        candidatos += [base + i for base in (18765, 28765, 38765) for i in range(5)] + [0]
    fallidos: list[int] = []
    for candidato in dict.fromkeys(candidatos):
        try:
            servidor = ThreadingHTTPServer((host, candidato), manejador)
        except OSError as e:
            if not _puerto_no_disponible(e):
                raise
            fallidos.append(candidato)
            continue
        elegido = servidor.server_address[1]
        if fallidos:
            print(f"[SARA] Los puertos {_rangos(fallidos)} no están disponibles (otro programa los usa o Windows los "
                  f"tiene reservados); uso el {elegido}.", file=sys.stderr)
        if recordatorio and not explicito:
            try:
                if elegido == puerto:
                    recordatorio.unlink(missing_ok=True)   # el habitual vuelve a funcionar
                else:
                    recordatorio.write_text(str(elegido), encoding="utf-8")
            except OSError:
                pass
        return servidor, elegido
    return None, puerto


def _rangos(puertos: list[int]) -> str:
    partes, inicio, previo = [], None, None
    for p in sorted(set(puertos)):
        if inicio is None:
            inicio = previo = p
        elif p == previo + 1:
            previo = p
        else:
            partes.append(f"{inicio}-{previo}" if previo != inicio else str(inicio))
            inicio = previo = p
    if inicio is not None:
        partes.append(f"{inicio}-{previo}" if previo != inicio else str(inicio))
    return ", ".join(partes)


def servir(sistema: Sara, host: str | None = None, puerto: int | None = None, abrir: bool | None = None) -> None:
    cfg = sistema.cfg
    host = host or cfg["servidor"]["host"]
    explicito = bool(puerto or os.environ.get("SARA_PUERTO") or os.environ.get("PORT"))
    puerto = int(puerto or cfg["servidor"]["puerto"])
    abrir = cfg["servidor"].get("abrir_navegador", True) if abrir is None else abrir
    local = host in ("127.0.0.1", "localhost", "::1")
    if not local and not cfg.token and os.environ.get("SARA_PERMITIR_SIN_TOKEN") != "1" and not cfg["publico"]:
        print("\n[SARA] Por seguridad no se abre a la red sin token.\n"
              "       Define SARA_TOKEN en el archivo .env o usa SARA_HOST=127.0.0.1.\n", file=sys.stderr)
        sys.exit(2)

    app = Aplicacion(sistema)
    manejador = crear_manejador(app)
    servidor, puerto = _abrir_puerto(sistema, host, puerto, manejador, explicito=explicito)
    if servidor is None:
        print(f"[SARA] No hay ningún puerto libre para SARA. Prueba con SARA_PUERTO=otro.", file=sys.stderr)
        sys.exit(1)
    servidor.daemon_threads = True

    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{puerto}"
    demo = sistema.reg.modo_demo_activo()
    disponibles = sistema.reg.disponibles()
    print("\n" + "=" * 64)
    print("  SARA · Sistema de Agentes con Revisión y Aprendizaje")
    print("=" * 64)
    print(f"  Abre en el navegador:  {url}")
    if demo:
        print("  Modo DEMOSTRACIÓN: modelos simulados (no son IA reales).")
        for linea in textwrap.wrap(sistema.reg.motivo_demo() or "", 58):
            print(f"    {linea}")
    print(f"  Modelos disponibles:   {', '.join(m.nombre for m in disponibles) or 'ninguno'}")
    print(f"  Datos:                 {sistema.bd.ruta}")
    print("  Para detener SARA pulsa Ctrl+C")
    print("=" * 64 + "\n")
    evento(_log, "Servidor iniciado", url=url, demo=demo)
    sistema.iniciar_planificador()
    if abrir:
        abrir_navegador(url)
    try:
        servidor.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n[SARA] Deteniendo...")
    finally:
        servidor.server_close()
