"""WORKERS: llamadas a los modelos y generación de propuestas independientes.

Garantías de independencia (apartado 2.3):
- todas las trabajadoras reciben exactamente el mismo contenido de usuario
  (se guarda su hash en cada propuesta para poder comprobarlo);
- cada una trabaja en una llamada aislada, en paralelo, sin ver nada de las demás;
- cada respuesta queda congelada (inmutable en la base de datos) en cuanto llega,
  antes de que empiece la evaluación cruzada.
"""

from __future__ import annotations

import asyncio
import random

from . import prompts
from .providers.base import ModelResponse
from .util import ahora_iso, nuevo_id, sha256


async def llamar(sistema, modelo_id: str, prompt: str, context: dict, options: dict, *,
                 tarea_id: str | None = None, eleccion_id: str | None = None,
                 recuperacion_id: str | None = None) -> tuple[ModelResponse, str]:
    """Llama a un modelo y registra la llamada (coste, latencia, estado) en la memoria."""
    adaptador = sistema.reg.adaptador(modelo_id)
    resp = await adaptador.generate(prompt, context, options)
    llamada_id = nuevo_id("ll")
    meta_error = resp.error
    if resp.metadatos.get("aviso_modelo"):
        meta_error = (meta_error + " | " if meta_error else "") + resp.metadatos["aviso_modelo"]
    sistema.bd.insertar("llamadas", {
        "id": llamada_id,
        "ts_inicio": resp.ts_inicio,
        "ts_fin": resp.ts_fin,
        "tarea_id": tarea_id,
        "eleccion_id": eleccion_id,
        "recuperacion_id": recuperacion_id,
        "modelo_id": modelo_id,
        "proveedor": resp.proveedor,
        "modelo_api": resp.modelo_api,
        "modelo_reportado": resp.modelo_reportado,
        "rol": context.get("rol", "desconocido"),
        "estado": resp.estado,
        "error": meta_error,
        "latencia_ms": resp.latencia_ms,
        "tokens_entrada": resp.tokens_entrada,
        "tokens_salida": resp.tokens_salida,
        "coste_usd": resp.coste_usd,
        "hash_contexto": sha256((context.get("sistema") or "") + "\n" + prompt),
        "texto": resp.texto,
    })
    if tarea_id and resp.coste_usd:
        sistema.bd.ejecutar("UPDATE tareas SET coste_usd = coste_usd + ? WHERE id = ?", (resp.coste_usd, tarea_id))
    sistema.metricas.registrar_llamada(resp)
    return resp, llamada_id


def opciones(sistema, rol: str, tarea: dict | None = None) -> dict:
    t = sistema.cfg["tareas"]
    max_tokens = {
        "trabajadora": t["max_tokens_respuesta"],
        "correccion": t["max_tokens_respuesta"],
        "evaluadora": t["max_tokens_evaluacion"],
        "jueza": t["max_tokens_jueza"],
        "investigadora": 1500,
        "arreglos_proponer": max(t["max_tokens_respuesta"], 6000),
        "arreglos_plan": max(t["max_tokens_jueza"], 4000),
        "agente": int(sistema.cfg["agente"]["max_tokens_paso"]),
        "agente_jueza": int(sistema.cfg["agente"]["max_tokens_jueza"]),
    }.get(rol, t["max_tokens_evaluacion"])
    temperatura = t["temperatura"] if rol in ("trabajadora", "correccion") else (0.2 if rol == "agente" else 0.1)
    timeout = t["timeout_s"]
    if tarea and tarea.get("tipo") == "auditoria":
        a = sistema.cfg["auditoria"]
        timeout = max(timeout, a["timeout_s"])
        if rol in ("trabajadora", "correccion"):
            max_tokens = max(max_tokens, a["max_tokens_informe"])
        elif rol == "jueza":
            max_tokens = max(max_tokens, a["max_tokens_informe"] + 4000)
    return {"max_tokens": max_tokens, "temperatura": temperatura, "timeout_s": timeout}


async def generar_propuestas(sistema, tarea: dict, trabajadoras: list[str], conflicto_jueza: str | None = None) -> list[dict]:
    """Distribución paralela: la misma petición a todas las trabajadoras."""
    peticion = tarea.get("entrada") or tarea["peticion"]
    hash_peticion = sha256(peticion)
    etiquetas = [f"P{i + 1}" for i in range(len(trabajadoras))]
    random.SystemRandom().shuffle(etiquetas)  # la etiqueta no delata el orden ni el modelo
    asignacion = dict(zip(trabajadoras, etiquetas))
    opts = opciones(sistema, "trabajadora", tarea)

    async def una(modelo_id: str) -> dict:
        lecciones = sistema.memoria.lecciones_activas(modelo_id)
        prompt, context = prompts.trabajadora(peticion, [l["texto"] for l in lecciones])
        resp, llamada_id = await llamar(sistema, modelo_id, prompt, context, opts, tarea_id=tarea["id"])
        texto = resp.texto if resp.ok else ""
        propuesta = {
            "id": nuevo_id("pr"),
            "tarea_id": tarea["id"],
            "modelo_id": modelo_id,
            "llamada_id": llamada_id,
            "etiqueta": asignacion[modelo_id],
            "version": 1,
            "padre_id": None,
            "solicitud_correccion": None,
            "hash_peticion": hash_peticion,
            "contexto_aplicado": {
                "sha_instruccion_sistema": sha256(context["sistema"]),
                "lecciones": [l["id"] for l in lecciones],
                "parametros": opts,
                "nota": "Instrucción común; solo cambian las lecciones propias del modelo" if lecciones else "Instrucción común",
            },
            "texto": texto,
            "hash_respuesta": sha256(texto),
            "estado": resp.estado,
            "error": resp.error,
            "conflicto_jueza": int(modelo_id == conflicto_jueza),
            "creada_en": ahora_iso(),
            "congelada_en": ahora_iso(),  # congelada en cuanto llega
        }
        sistema.bd.insertar("propuestas", propuesta)
        return propuesta

    return list(await asyncio.gather(*(una(m) for m in trabajadoras)))


async def corregir(sistema, tarea: dict, propuesta: dict, solicitud: str) -> dict:
    """Nueva versión de una propuesta a petición de la jueza (la original sigue congelada)."""
    lecciones = sistema.memoria.lecciones_activas(propuesta["modelo_id"])
    prompt, context = prompts.correccion(tarea.get("entrada") or tarea["peticion"], propuesta["texto"], solicitud, [l["texto"] for l in lecciones])
    resp, llamada_id = await llamar(sistema, propuesta["modelo_id"], prompt, context,
                                    opciones(sistema, "correccion", tarea), tarea_id=tarea["id"])
    texto = resp.texto if resp.ok else ""
    nueva = {
        "id": nuevo_id("pr"),
        "tarea_id": tarea["id"],
        "modelo_id": propuesta["modelo_id"],
        "llamada_id": llamada_id,
        "etiqueta": propuesta["etiqueta"],
        "version": int(propuesta["version"]) + 1,
        "padre_id": propuesta["id"],
        "solicitud_correccion": solicitud,
        "hash_peticion": propuesta["hash_peticion"],
        "contexto_aplicado": {"sha_instruccion_sistema": sha256(context["sistema"]),
                              "lecciones": [l["id"] for l in lecciones], "tipo": "correccion"},
        "texto": texto,
        "hash_respuesta": sha256(texto),
        "estado": resp.estado,
        "error": resp.error,
        "conflicto_jueza": propuesta.get("conflicto_jueza", 0),
        "creada_en": ahora_iso(),
        "congelada_en": ahora_iso(),
    }
    sistema.bd.insertar("propuestas", nueva)
    return nueva
