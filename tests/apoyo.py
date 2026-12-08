"""Utilidades comunes de las pruebas: sistemas aislados y un servidor de API falso."""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

# Las pruebas nunca usan claves reales ni esperan latencias simuladas.
os.environ["SARA_DEMO_RAPIDO"] = "1"
for _var in ("SARA_MODO_DEMO", "SARA_TOKEN", "SARA_TOKEN_ADMIN", "SARA_HOST", "SARA_PUERTO", "SARA_BD"):
    os.environ.pop(_var, None)

from sara.config import Config  # noqa: E402
from sara.core import Sara  # noqa: E402
from sara.db import BD  # noqa: E402

PERFILES = {
    "atenea": {"error": 0.0, "habilidad_evaluadora": 1.0, "falsos_positivos": 0.0},
    "minerva": {"error": 0.0, "habilidad_evaluadora": 1.0, "falsos_positivos": 0.0},
    "hermes": {"error": 0.0, "habilidad_evaluadora": 0.9, "falsos_positivos": 0.0},
}


def modelo(ident: str, perfil: dict | None = None, **extra) -> dict:
    datos = {
        "id": ident, "nombre": ident.capitalize(), "proveedor": "demo", "modelo_api": ident,
        "familia": f"fam-{ident}", "origen": f"Origen {ident}", "privado": True,
        "precio_entrada_1m": 1.0, "precio_salida_1m": 2.0,
        "perfil_demo": {"latencia_ms": [0, 0], **(perfil or {"error": 0.0, "habilidad_evaluadora": 1.0, "falsos_positivos": 0.0})},
    }
    datos.update(extra)
    return datos


def sistema(modelos: list[dict] | None = None, proveedores: dict | None = None, **ajustes) -> Sara:
    with open(RAIZ / "config" / "sara.json", encoding="utf-8") as f:
        datos = json.load(f)
    datos["modo_demo"] = "auto"
    for seccion, valores in ajustes.items():
        if isinstance(valores, dict) and isinstance(datos.get(seccion), dict):
            datos[seccion] = {**datos[seccion], **valores}
        else:
            datos[seccion] = valores
    provs = {"demo": {"tipo": "demo"}}
    provs.update(proveedores or {})
    catalogo = {
        "proveedores": provs,
        "modelos": copy.deepcopy(modelos) if modelos is not None else [modelo(n, p) for n, p in PERFILES.items()]
        + [modelo("icaro", {"error": 0.0, "habilidad_evaluadora": 0.9, "falsos_positivos": 0.0})],
    }
    cfg = Config(datos=datos, catalogo=catalogo, cargar_dotenv=False)
    return Sara(cfg, bd=BD(":memory:"), autodetectar=False)


def respuesta_llm(cuerpo: dict) -> str:
    """Imita a un modelo de lenguaje que solo ve TEXTO (como uno real): deduce su papel del prompt."""
    mensajes = cuerpo["messages"]
    sistema = mensajes[0]["content"] if mensajes[0]["role"] == "system" else ""
    usuario = mensajes[-1]["content"]
    if sistema.startswith("Eres evaluadora"):
        etiquetas = re.findall(r"### (?:Propuesta|Caso) ([PK]\d+)", usuario)
        return json.dumps({"evaluaciones": [
            {"propuesta": e, "abstencion": False,
             "puntuaciones": {"exactitud": 8, "razonamiento": 8, "cumplimiento": 8, "evidencias": 7, "claridad": 9},
             "justificacion": "Correcta y clara.", "errores": []} for e in etiquetas], "desacuerdos": []})
    if sistema.startswith("Eres la jueza de SARA durante"):
        etiquetas = sorted(set(re.findall(r"### Propuesta (P\d+)", usuario)))
        bloque = re.search(r"evaluadoras anónimas: ([^)]*)", usuario)
        evaluadoras = re.findall(r"E\d+", bloque.group(1)) if bloque else []
        return "Esta es mi decisión:\n```json\n" + json.dumps({
            "accion": "resolver", "conclusion": "Conclusión consolidada por la jueza.",
            "aportaciones_aceptadas": [{"propuesta": etiquetas[0], "elemento": "Respuesta", "motivo": "Coinciden"}],
            "correcciones": [], "errores_confirmados": [], "desacuerdos_pendientes": [],
            "confianza": 0.8, "justificacion_confianza": "Las propuestas coinciden.",
            "calidad_evaluadoras": {e: 8 for e in evaluadoras}}) + "\n```"
    if sistema.startswith("Participas en la elección"):
        etiquetas = re.findall(r'"etiqueta": "(C\d+)"', usuario)
        return json.dumps({"abstencion": False, "ranking": etiquetas, "justificacion": "Por métricas."})
    return "Respuesta normal de un modelo de lenguaje.\n\nConfianza: media"


def respuesta_cuenta(cuerpo: dict, terca: bool = False) -> str:
    """Como respuesta_llm, pero ante «¿Cuánto es 17 × 24?»: una trabajadora se equivoca (418) y la
    jueza le da la razón. Al ver que su conclusión no cuadra con la comprobación exacta, la corrige
    (salvo la jueza «terca», que insiste)."""
    mensajes = cuerpo["messages"]
    sistema = mensajes[0]["content"] if mensajes[0]["role"] == "system" else ""
    usuario = mensajes[-1]["content"]
    if sistema.startswith("Eres la jueza de SARA durante"):
        datos = json.loads(re.search(r"```json\n(.*)\n```", respuesta_llm(cuerpo), re.S).group(1))
        if "comprobacion_conclusion" in usuario and not terca:
            datos["conclusion"] = "Revisado: 17 × 24 = 408.\n\nRESPUESTA: 408"
        else:
            datos["conclusion"] = "Me quedo con la propuesta que da 418.\n\nRESPUESTA: 418"
        datos["confianza"] = 0.9
        return "```json\n" + json.dumps(datos, ensure_ascii=False) + "\n```"
    if sistema.startswith(("Eres evaluadora", "Participas en la elección")):
        return respuesta_llm(cuerpo)
    if cuerpo["model"].endswith("-0"):
        return "17 × 24 = 418.\n\nRESPUESTA: 418"
    return "17 × 20 = 340 y 17 × 4 = 68, así que 408.\n\nRESPUESTA: 408"


class ApiFalsa:
    """Servidor HTTP local que imita a OpenAI, Anthropic y Gemini para probar los adaptadores."""

    def __init__(self):
        self.modo = "ok"
        self.peticiones: list[dict] = []
        padre = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                padre.peticiones.append({"ruta": self.path, "cuerpo": cuerpo, "cabeceras": dict(self.headers)})
                modo = padre.modo
                if modo == "lento":
                    time.sleep(3)
                if modo == "cuota":
                    return self._resp(429, {"error": {"message": "Rate limit exceeded"}})
                if modo == "caido":
                    return self._resp(503, {"error": {"message": "Service unavailable"}})
                if modo == "clave":
                    return self._resp(401, {"error": {"message": "Invalid API key"}})
                if modo == "basura":
                    datos = b"<html>esto no es JSON</html>"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(datos)))
                    self.end_headers()
                    self.wfile.write(datos)
                    return
                if modo == "vacia":
                    return self._resp(200, {"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
                                            "usage": {"prompt_tokens": 5, "completion_tokens": 0}})
                if modo == "sin_system" and any(m["role"] == "system" for m in cuerpo.get("messages", [])):
                    return self._resp(400, {"error": {"message": "Developer instruction is not enabled for this model"}})
                if modo == "pensamiento":
                    return self._resp(200, {"id": "c", "model": cuerpo["model"],
                                            "choices": [{"message": {"content": "<think>razono en voz alta</think>\nRespuesta limpia"},
                                                         "finish_reason": "stop"}], "usage": {}})
                if modo == "coste":
                    return self._resp(200, {"id": "c", "model": cuerpo["model"],
                                            "choices": [{"message": {"content": "Hola"}, "finish_reason": "stop"}],
                                            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.00042}})
                if modo in ("cuenta", "cuenta_terca"):
                    texto = respuesta_cuenta(cuerpo, terca=modo == "cuenta_terca")
                    return self._resp(200, {"id": "c", "model": cuerpo["model"],
                                            "choices": [{"message": {"content": texto}, "finish_reason": "stop"}],
                                            "usage": {"prompt_tokens": 100, "completion_tokens": 50}})
                if modo == "llm":
                    return self._resp(200, {"id": "c", "model": cuerpo["model"],
                                            "choices": [{"message": {"content": respuesta_llm(cuerpo)}, "finish_reason": "stop"}],
                                            "usage": {"prompt_tokens": 100, "completion_tokens": 50}})
                if "/messages" in self.path:
                    return self._resp(200, {"id": "msg_1", "type": "message", "model": cuerpo["model"],
                                            "content": [{"type": "text", "text": "Respuesta de Anthropic falsa"}],
                                            "usage": {"input_tokens": 10, "output_tokens": 4}, "stop_reason": "end_turn"})
                if ":generateContent" in self.path:
                    return self._resp(200, {"candidates": [{"content": {"parts": [{"text": "Respuesta de Gemini falsa"}]},
                                                            "finishReason": "STOP"}],
                                            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
                                            "modelVersion": "gemini-falso"})
                texto = "Respuesta falsa compatible con OpenAI"
                return self._resp(200, {"id": "cmpl_1", "model": cuerpo["model"],
                                        "choices": [{"message": {"content": texto}, "finish_reason": "stop"}],
                                        "usage": {"prompt_tokens": 12, "completion_tokens": 6}})

            def _resp(self, codigo, datos):
                crudo = json.dumps(datos).encode()
                try:
                    self.send_response(codigo)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(crudo)))
                    self.end_headers()
                    self.wfile.write(crudo)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # el cliente ya se fue (prueba de tiempo agotado)

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.servidor.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()
