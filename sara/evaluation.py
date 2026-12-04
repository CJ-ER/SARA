"""EVALUATION: evaluación entre iguales (apartado 4.1).

Protocolo:
1. Las respuestas ya están congeladas.
2. Se usan etiquetas neutras (P1, P2...) y se borran del texto los nombres que
   delatarían al autor. Cada evaluadora recibe las propuestas en orden aleatorio.
3. Todas usan la misma rúbrica e instrucciones.
4. Se pide puntuación por criterio, justificación y errores concretos.
5. Se registra quién evaluó qué y el hash exacto de la versión evaluada.
6. Se permite abstenerse o declarar conflicto.
7. El agregado no borra los desacuerdos minoritarios.

Una evaluadora nunca puntúa su propia propuesta (separación de la autoevaluación).
"""

from __future__ import annotations

import asyncio
import random
import re
import statistics

from . import prompts
from .util import ahora_iso, clamp, extraer_json, normalizar, nuevo_id, similitud_jaccard
from .workers import llamar, opciones

OCULTO = "[autor oculto]"


def anonimizar(texto: str, terminos: list[str]) -> str:
    for t in sorted(set(terminos), key=len, reverse=True):
        if len(t) < 4:
            continue
        texto = re.sub(rf"(?i)(?<![\w-]){re.escape(t)}(?![\w-])", OCULTO, texto)
    return texto


def puntuacion_total(puntuaciones: dict, rubrica: dict) -> float | None:
    criterios = rubrica["criterios"]
    suma = pesos = 0.0
    for nombre, c in criterios.items():
        v = puntuaciones.get(nombre)
        if v is None:
            continue
        suma += c["peso"] * v
        pesos += c["peso"]
    if pesos < 0.5:  # faltan demasiados criterios para que la nota signifique algo
        return None
    return round(suma / pesos, 3)


def normalizar_evaluacion(entrada: dict, rubrica: dict) -> dict:
    puntuaciones = {}
    bruto = entrada.get("puntuaciones") if isinstance(entrada.get("puntuaciones"), dict) else {}
    for nombre in rubrica["criterios"]:
        v = bruto.get(nombre)
        try:
            puntuaciones[nombre] = round(clamp(float(v), 0, 10), 2) if v is not None else None
        except (TypeError, ValueError):
            puntuaciones[nombre] = None
    errores = []
    for e in entrada.get("errores") or []:
        if not isinstance(e, dict):
            continue
        categoria = str(e.get("categoria") or "conocimiento").lower()
        if categoria not in prompts.CATEGORIAS:
            categoria = "conocimiento"
        errores.append({
            "afirmacion": str(e.get("afirmacion") or "")[:500],
            "problema": str(e.get("problema") or "")[:800],
            "categoria": categoria,
            "verificable": bool(e.get("verificable", False)),
        })
    abstencion = bool(entrada.get("abstencion"))
    total = None if abstencion else puntuacion_total({k: v for k, v in puntuaciones.items() if v is not None}, rubrica)
    if total is None:
        abstencion = True
    return {
        "puntuaciones": puntuaciones,
        "total": total,
        "justificacion": str(entrada.get("justificacion") or "")[:2000],
        "errores": errores,
        "abstencion": abstencion,
        "conflicto": entrada.get("conflicto") or None,
    }


async def evaluar(sistema, tarea: dict, propuestas: list[dict], evaluadoras: list[str]) -> dict:
    """Ejecuta la evaluación cruzada y devuelve el agregado."""
    rubrica = sistema.cfg["rubrica"]
    rnd = random.SystemRandom()
    etiquetas_e = [f"E{i + 1}" for i in range(len(evaluadoras))]
    rnd.shuffle(etiquetas_e)
    etiqueta_de = dict(zip(evaluadoras, etiquetas_e))
    participantes = {p["modelo_id"] for p in propuestas} | set(evaluadoras)
    terminos = []
    for mid in participantes:
        m = sistema.reg.modelos.get(mid)
        if m:
            terminos += m.terminos_identidad()
    # Si la petición habla de esa empresa o modelo, el término es contenido y no se oculta.
    pet_norm = normalizar(tarea["peticion"])
    terminos = [t for t in terminos if normalizar(t) not in pet_norm]
    propia = {p["modelo_id"]: p for p in propuestas}
    fallos: list[dict] = []
    desacuerdos: list[dict] = []

    async def una(evaluadora: str) -> list[dict]:
        ajenas = [p for p in propuestas if p["modelo_id"] != evaluadora]
        if not ajenas:
            return []
        rnd.shuffle(ajenas)
        mostradas = [{"etiqueta": p["etiqueta"], "texto": anonimizar(p["texto"], terminos)} for p in ajenas]
        prompt, context = prompts.evaluadora(tarea.get("entrada") or tarea["peticion"], mostradas, rubrica)
        resp, _ = await llamar(sistema, evaluadora, prompt, context, opciones(sistema, "evaluadora", tarea), tarea_id=tarea["id"])
        if not resp.ok:
            fallos.append({"evaluadora": etiqueta_de[evaluadora], "motivo": f"{resp.estado}: {resp.error}"})
            return []
        datos = extraer_json(resp.texto)
        if not datos or not isinstance(datos.get("evaluaciones"), list):
            fallos.append({"evaluadora": etiqueta_de[evaluadora], "motivo": "Respuesta sin JSON válido"})
            return []
        por_etiqueta = {str(e.get("propuesta", "")).strip().upper(): e for e in datos["evaluaciones"] if isinstance(e, dict)}
        for d in datos.get("desacuerdos") or []:
            if isinstance(d, dict) and d.get("tema"):
                desacuerdos.append({"evaluadora": etiqueta_de[evaluadora], "tema": str(d["tema"])[:300],
                                    "posturas": d.get("posturas") if isinstance(d.get("posturas"), dict) else {}})
        filas = []
        mi_origen = (sistema.reg.modelos.get(evaluadora).origen if sistema.reg.modelos.get(evaluadora) else "")
        for p in ajenas:
            entrada = por_etiqueta.get(p["etiqueta"])
            if entrada is None:
                entrada = {"abstencion": True, "justificacion": "La evaluadora no incluyó esta propuesta."}
            ev = normalizar_evaluacion(entrada, rubrica)
            autor = sistema.reg.modelos.get(p["modelo_id"])
            fila = {
                "id": nuevo_id("ev"),
                "tarea_id": tarea["id"],
                "evaluadora_id": evaluadora,
                "etiqueta_evaluadora": etiqueta_de[evaluadora],
                "propuesta_id": p["id"],
                "hash_propuesta": p["hash_respuesta"],
                "version_rubrica": rubrica["version"],
                "puntuaciones": ev["puntuaciones"],
                "puntuacion_total": ev["total"],
                "justificacion": ev["justificacion"],
                "errores_senalados": ev["errores"],
                "senala_error": int(not ev["abstencion"] and any(e["verificable"] for e in ev["errores"])),
                "abstencion": int(ev["abstencion"]),
                "conflicto": ev["conflicto"],
                "similitud_con_propia": (
                    round(similitud_jaccard(propia[evaluadora]["texto"], p["texto"]), 4)
                    if evaluadora in propia and propia[evaluadora].get("texto") else None
                ),
                "mismo_origen": int(bool(mi_origen) and autor is not None and autor.origen == mi_origen),
                "calidad_jueza": None,
                "creada_en": ahora_iso(),
            }
            sistema.bd.insertar("evaluaciones", fila)
            filas.append(fila)
        return filas

    resultados = await asyncio.gather(*(una(e) for e in evaluadoras))
    filas = [f for grupo in resultados for f in grupo]
    return {
        "etiquetas_evaluadoras": etiqueta_de,
        "filas": filas,
        "agregado": agregar(propuestas, filas, rubrica),
        "desacuerdos": desacuerdos,
        "fallos": fallos,
    }


def agregar(propuestas: list[dict], filas: list[dict], rubrica: dict) -> list[dict]:
    """Resumen por propuesta, sin borrar las opiniones minoritarias."""
    resumen = []
    for p in propuestas:
        evs = [f for f in filas if f["propuesta_id"] == p["id"]]
        validas = [f for f in evs if not f["abstencion"] and f["puntuacion_total"] is not None]
        totales = [f["puntuacion_total"] for f in validas]
        por_criterio = {}
        for nombre in rubrica["criterios"]:
            valores = [f["puntuaciones"].get(nombre) for f in validas if f["puntuaciones"].get(nombre) is not None]
            por_criterio[nombre] = round(sum(valores) / len(valores), 2) if valores else None
        con_error = [f for f in validas if f["senala_error"]]
        minoritario = bool(con_error) and len(con_error) < len(validas) / 2
        resumen.append({
            "propuesta": p["etiqueta"],
            "propuesta_id": p["id"],
            "evaluaciones_validas": len(validas),
            "abstenciones": len(evs) - len(validas),
            "puntuacion_media": round(sum(totales) / len(totales), 2) if totales else None,
            "dispersion": round(statistics.pstdev(totales), 2) if len(totales) > 1 else 0.0,
            "por_criterio": por_criterio,
            "evaluadoras_que_senalan_error": [f["etiqueta_evaluadora"] for f in con_error],
            "desacuerdo_minoritario": minoritario,
            "evaluaciones": [
                {
                    "evaluadora": f["etiqueta_evaluadora"],
                    "total": f["puntuacion_total"],
                    "puntuaciones": f["puntuaciones"],
                    "justificacion": f["justificacion"],
                    "errores_verificables": [e for e in f["errores_senalados"] if e["verificable"]],
                    "errores_no_verificables": [e for e in f["errores_senalados"] if not e["verificable"]],
                    "abstencion": bool(f["abstencion"]),
                }
                for f in evs
            ],
        })
    return resumen
