"""JUDGE: supervisión de la jueza en ejercicio (apartado 4.3).

Este módulo solo prepara la consulta y valida la respuesta de la jueza. No
tiene acceso de escritura a la memoria: quien registra las decisiones es el
CORE, y los registros históricos están protegidos por triggers. Así la jueza no
puede borrar el historial, cambiar votos ni modificar las reglas.
"""

from __future__ import annotations

from . import prompts
from .util import clamp, extraer_json
from .workers import llamar, opciones


class RespuestaInvalida(ValueError):
    pass


def _lista_dicts(valor) -> list[dict]:
    return [v for v in (valor or []) if isinstance(v, dict)] if isinstance(valor, list) else []


def validar(datos: dict | None, etiquetas: set[str], evaluadoras: set[str], puede_corregir: bool) -> dict:
    """Comprueba y normaliza la decisión de la jueza."""
    if not isinstance(datos, dict):
        raise RespuestaInvalida("La jueza no devolvió un objeto JSON")
    accion = str(datos.get("accion") or "").strip().lower()
    solicitudes = []
    vistas = set()
    for s in _lista_dicts(datos.get("solicitudes")):
        etiqueta = str(s.get("propuesta") or "").strip().upper()
        texto = str(s.get("peticion") or "").strip()
        if etiqueta in etiquetas and texto and etiqueta not in vistas:
            solicitudes.append({"propuesta": etiqueta, "peticion": texto[:1500]})
            vistas.add(etiqueta)
    conclusion = str(datos.get("conclusion") or "").strip()

    if accion == "solicitar_correcciones":
        if not puede_corregir:
            raise RespuestaInvalida("La jueza pidió correcciones cuando ya no quedaban rondas")
        if not solicitudes:
            if conclusion:
                accion = "resolver"
            else:
                raise RespuestaInvalida("Solicitud de correcciones sin solicitudes válidas")
    elif accion != "resolver":
        if conclusion:
            accion = "resolver"
        else:
            raise RespuestaInvalida(f"Acción desconocida: {accion!r}")
    if accion == "resolver" and not conclusion:
        raise RespuestaInvalida("La resolución no tiene conclusión")

    def filtrar(lista: list[dict], campos: tuple[str, ...]) -> list[dict]:
        salida = []
        for item in lista:
            limpio = {c: str(item.get(c) or "")[:2000] for c in campos}
            if "propuesta" in limpio:
                limpio["propuesta"] = limpio["propuesta"].strip().upper()
                if limpio["propuesta"] and limpio["propuesta"] not in etiquetas:
                    continue
            salida.append(limpio)
        return salida

    errores = []
    for e in _lista_dicts(datos.get("errores_confirmados")):
        etiqueta = str(e.get("propuesta") or "").strip().upper()
        if etiqueta not in etiquetas:
            continue
        categoria = str(e.get("categoria") or "conocimiento").lower()
        errores.append({
            "propuesta": etiqueta,
            "categoria": categoria if categoria in prompts.CATEGORIAS else "conocimiento",
            "descripcion": str(e.get("descripcion") or "")[:1000],
            "evidencia": str(e.get("evidencia") or "").strip()[:2000],
        })
    calidad = {}
    if isinstance(datos.get("calidad_evaluadoras"), dict):
        for k, v in datos["calidad_evaluadoras"].items():
            k = str(k).strip().upper()
            if k in evaluadoras:
                try:
                    calidad[k] = round(clamp(float(v), 0, 10), 2)
                except (TypeError, ValueError):
                    pass
    try:
        confianza = round(clamp(float(datos.get("confianza", 0.5)), 0, 1), 3)
    except (TypeError, ValueError):
        confianza = 0.5
    return {
        "accion": accion,
        "solicitudes": solicitudes if accion == "solicitar_correcciones" else [],
        "conclusion": conclusion,
        "aportaciones_aceptadas": filtrar(_lista_dicts(datos.get("aportaciones_aceptadas")), ("propuesta", "elemento", "motivo")),
        "correcciones": filtrar(_lista_dicts(datos.get("correcciones")), ("propuesta", "error", "cambio")),
        "errores_confirmados": errores,
        "desacuerdos_pendientes": filtrar(_lista_dicts(datos.get("desacuerdos_pendientes")), ("tema", "detalle")),
        "confianza": confianza,
        "justificacion_confianza": str(datos.get("justificacion_confianza") or "")[:1000],
        "calidad_evaluadoras": calidad,
    }


def etiqueta_confianza(valor: float) -> str:
    if valor >= 0.8:
        return "alta"
    if valor >= 0.5:
        return "media"
    return "baja"


async def consultar(sistema, jueza_id: str, tarea: dict, propuestas: list[dict], resumen: list[dict],
                    evidencias: list[dict], evaluadoras: list[str], ronda: int, puede_corregir: bool,
                    historial: list[dict]) -> tuple[dict | None, str]:
    """Pide una decisión a la jueza. Devuelve (decisión validada o None, motivo del fallo)."""
    mostradas = []
    for p in propuestas:
        item = {"etiqueta": p["etiqueta"], "texto": p["texto"], "version": p["version"]}
        if p.get("texto_original") is not None:
            item["texto_original"] = p["texto_original"]
        mostradas.append(item)
    # En el texto, la versión original y la corregida aparecen juntas.
    para_prompt = []
    for p in mostradas:
        texto = p["texto"]
        if "texto_original" in p:
            texto = f"[Versión original independiente]\n{p['texto_original']}\n\n[Versión corregida]\n{p['texto']}"
        para_prompt.append({**p, "texto": texto})
    prompt, context = prompts.jueza(tarea.get("entrada") or tarea["peticion"], para_prompt, resumen, evidencias, evaluadoras,
                                    ronda, puede_corregir, historial,
                                    prompts.REGLAS_JUEZA_AUDITORIA if tarea.get("tipo") == "auditoria" else "")
    context["datos"]["propuestas"] = mostradas
    etiquetas = {p["etiqueta"] for p in propuestas}
    intentos = 1 + int(sistema.cfg["tareas"].get("reintentos_jueza_json", 1))
    motivo = ""
    for intento in range(intentos):
        p = prompt if intento == 0 else (
            prompt + "\n\nIMPORTANTE: tu respuesta anterior no era un JSON válido con el formato pedido. "
                     "Responde SOLO con el objeto JSON."
        )
        resp, _ = await llamar(sistema, jueza_id, p, context, opciones(sistema, "jueza", tarea), tarea_id=tarea["id"])
        if not resp.ok:
            return None, f"{resp.estado}: {resp.error}"  # fallo técnico: se pasa a la suplente
        try:
            return validar(extraer_json(resp.texto), etiquetas, set(evaluadoras), puede_corregir), ""
        except RespuestaInvalida as e:
            motivo = str(e)
            if "ya no quedaban rondas" in motivo:
                prompt = prompt.replace("\"accion\": \"solicitar_correcciones\"", "\"accion\": \"resolver\"")
    return None, f"Respuesta inválida: {motivo}"
