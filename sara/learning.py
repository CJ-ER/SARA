"""LEARNING: errores confirmados, regla de errores consecutivos y recuperación (apartado 5.1).

- Solo cuenta como error lo que se ha podido comprobar. Una señal de una
  evaluadora es una sospecha; la jueza puede confirmarla aportando evidencia y
  siempre que haya corroboración independiente (otra evaluadora o una
  comprobación determinista). Un error no confirmado nunca sanciona.
- Si un modelo comete errores confirmados en N tareas seguidas (N = 2 por
  defecto), pasa a recuperación: no trabaja con normalidad hasta superarla.
- Recuperación: la jueza explica la causa, aporta la corrección, prepara
  ejercicios nuevos de la misma competencia, el modelo los resuelve con la
  lección en su contexto y la jueza los califica. Si supera el umbral, se
  reincorpora.

En modelos de API "aprender" significa ajustar instrucciones, contexto y
ejemplos (lecciones): SARA no cambia los pesos de ningún modelo externo.
"""

from __future__ import annotations

import asyncio

from . import prompts, verifiers
from .logs import evento, log
from .util import ahora_iso, extraer_json, nuevo_id
from .workers import llamar, opciones

_log = log("aprendizaje")


class Aprendizaje:
    def __init__(self, sistema):
        self.s = sistema

    # -- registro de errores ------------------------------------------------------------
    def registrar_errores(self, tarea: dict, originales: dict[str, dict], filas_eval: list[dict],
                          evidencias: list[dict], decision: dict | None, jueza_id: str | None) -> list[dict]:
        """Crea los casos de error de una tarea. `originales`: etiqueta -> propuesta versión 1."""
        sensible = int(tarea.get("sensibilidad") == "sensible")
        ahora = ahora_iso()
        casos: list[dict] = []
        confirmadas: set[str] = set()

        senales: dict[str, list[dict]] = {}
        for f in filas_eval:
            prop = next((p for p in originales.values() if p["id"] == f["propuesta_id"]), None)
            if prop is None or not f["senala_error"]:
                continue
            senales.setdefault(prop["etiqueta"], []).append(f)
        deterministas = {e["propuesta"]: e for e in evidencias
                         if e.get("veredicto") == "incorrecta" and e.get("version", 1) == 1}

        def nuevo(etiqueta: str, categoria: str, descripcion: str, evidencia: str, estado: str,
                  origen: str, confirmado_por: str | None, nota: str | None) -> None:
            p = originales[etiqueta]
            caso = {
                "id": nuevo_id("er"), "tarea_id": tarea["id"], "propuesta_id": p["id"], "modelo_id": p["modelo_id"],
                "categoria": categoria, "descripcion": descripcion, "evidencia": evidencia, "estado": estado,
                "origen": origen, "senalado_por": [f["etiqueta_evaluadora"] for f in senales.get(etiqueta, [])],
                "confirmado_por": confirmado_por, "sensible": sensible, "nota": nota,
                "creado_en": ahora, "actualizado_en": ahora,
            }
            self.s.bd.insertar("casos_error", caso)
            casos.append(caso)
            if estado == "confirmado":
                confirmadas.add(etiqueta)
            self.s.aud.registrar(confirmado_por or "sistema", f"error_{estado}", caso["id"],
                                 modelo=p["modelo_id"], tarea=tarea["id"], categoria=categoria, origen=origen)

        # 1) errores que confirma la jueza (con evidencia y corroboración)
        for e in (decision or {}).get("errores_confirmados", []):
            etiqueta = e["propuesta"]
            if etiqueta not in originales or etiqueta in confirmadas:
                continue
            autora = originales[etiqueta]["modelo_id"]
            n_senales = len(senales.get(etiqueta, []))
            hay_det = etiqueta in deterministas
            requisito = 2 if autora == jueza_id else 1  # si la jueza es la autora, más exigencia
            if not e["evidencia"]:
                nuevo(etiqueta, e["categoria"], e["descripcion"], "", "sospechoso", "jueza", None,
                      "La jueza lo señaló sin aportar evidencia: no cuenta como error confirmado.")
            elif hay_det or n_senales >= requisito:
                origen = "jueza+verificador" if hay_det else "jueza+evaluadoras"
                evidencia = e["evidencia"] + (f"\n{deterministas[etiqueta]['detalle']}" if hay_det else "")
                nuevo(etiqueta, e["categoria"], e["descripcion"], evidencia, "confirmado", origen, jueza_id, None)
            else:
                nuevo(etiqueta, e["categoria"], e["descripcion"], e["evidencia"], "sospechoso", "jueza", None,
                      "Sin corroboración independiente (ninguna evaluadora ni comprobación automática lo señaló).")

        # 2) comprobaciones deterministas que la jueza no recogió
        for etiqueta, ev in deterministas.items():
            if etiqueta in confirmadas or etiqueta not in originales:
                continue
            nuevo(etiqueta, "razonamiento", ev.get("error") or "Resultado numérico incorrecto", ev["detalle"],
                  "confirmado", "verificador", "verificador_determinista", None)

        # 3) sospechas de las evaluadoras que nadie confirmó: se registran, no sancionan
        ya = {c["propuesta_id"] for c in casos}
        for etiqueta, filas in senales.items():
            if etiqueta in confirmadas or originales[etiqueta]["id"] in ya:
                continue
            primer = next((e for f in filas for e in f["errores_senalados"] if e.get("verificable")), {})
            nuevo(etiqueta, primer.get("categoria", "conocimiento"),
                  (primer.get("problema") or "Señalado por una evaluadora")[:1000], "", "sospechoso", "evaluadoras",
                  None, "Señalado por evaluadoras pero no confirmado: no tiene consecuencias.")

        # Lecciones reutilizables (nunca a partir de tareas sensibles)
        if not sensible:
            for c in casos:
                if c["estado"] == "confirmado" and c["evidencia"]:
                    self.s.bd.insertar("lecciones", {
                        "id": nuevo_id("le"), "modelo_id": c["modelo_id"], "caso_error_id": c["id"],
                        "recuperacion_id": None,
                        "texto": f"[{c['categoria']}] {c['descripcion']}. Evidencia: {c['evidencia'][:400]}",
                        "activa": 1, "creada_en": ahora_iso(),
                    })
        return casos

    # -- regla de errores consecutivos -----------------------------------------------------------
    def racha(self, modelo_id: str) -> list[dict]:
        """Últimas N participaciones del modelo (versión original), desde su última reincorporación."""
        n = int(self.s.cfg["aprendizaje"]["errores_consecutivos"])
        desde = self.s.memoria.estado_modelo(modelo_id).get("reincorporado_en") or ""
        filas = self.s.bd.todos(
            "SELECT p.id, p.tarea_id, p.creada_en, p.hash_peticion, "
            "(SELECT COUNT(*) FROM casos_error c WHERE c.propuesta_id = p.id AND c.estado = 'confirmado') AS errores "
            "FROM propuestas p JOIN tareas t ON t.id = p.tarea_id "
            "WHERE p.modelo_id = ? AND p.version = 1 AND p.estado = 'ok' AND p.creada_en > ? "
            "AND t.estado NOT IN ('recibida', 'en_curso', 'fallida') "
            "ORDER BY p.creada_en DESC LIMIT ?",
            (modelo_id, desde, n * 10),
        )
        # La misma petición repetida (p. ej. enviada dos veces) cuenta una sola vez.
        vistas, racha = set(), []
        for f in filas:
            if f["hash_peticion"] in vistas:
                continue
            vistas.add(f["hash_peticion"])
            racha.append(f)
            if len(racha) == n:
                break
        return racha

    def comprobar_consecutivos(self, modelo_id: str) -> dict | None:
        n = int(self.s.cfg["aprendizaje"]["errores_consecutivos"])
        if self.s.memoria.estado_modelo(modelo_id)["estado"] != "activo":
            return None
        ultimas = self.racha(modelo_id)
        if len(ultimas) < n or not all(u["errores"] for u in ultimas):
            return None
        errores = self.s.bd.todos(
            "SELECT id FROM casos_error WHERE estado = 'confirmado' AND propuesta_id IN (%s)"
            % ",".join("?" for _ in ultimas),
            [u["id"] for u in ultimas],
        )
        previas = int(self.s.bd.escalar("SELECT COUNT(*) FROM recuperaciones WHERE modelo_id = ?", (modelo_id,)) or 0)
        rec = {
            "id": nuevo_id("rc"), "modelo_id": modelo_id, "errores": [e["id"] for e in errores],
            "estado": "pendiente", "intento": 1, "jueza_id": None, "explicacion": None, "leccion": None,
            "puntuacion": None, "nota": f"{n} errores confirmados en tareas consecutivas (recuperación nº {previas + 1})",
            "creada_en": ahora_iso(), "cerrada_en": None,
        }
        self.s.bd.insertar("recuperaciones", rec)
        self.s.memoria.fijar_estado(modelo_id, "en_recuperacion", rec["nota"])
        self.s.aud.registrar("sistema", "recuperacion_iniciada", rec["id"], modelo=modelo_id, errores=rec["errores"])
        evento(_log, "Modelo en recuperación", modelo=modelo_id, recuperacion=rec["id"])
        return rec

    # -- revisión humana de errores ---------------------------------------------------------------
    def confirmar_humano(self, caso_id: str, evidencia: str, actor: str) -> dict:
        caso = self.s.bd.uno("SELECT * FROM casos_error WHERE id = ?", (caso_id,))
        if not caso:
            raise KeyError(caso_id)
        if not evidencia.strip():
            raise ValueError("Para confirmar un error hace falta una evidencia")
        self.s.bd.actualizar("casos_error", caso_id, {
            "estado": "confirmado", "origen": f"{caso['origen']}+humano", "confirmado_por": actor,
            "evidencia": ((caso.get("evidencia") or "") + "\n[Revisión humana] " + evidencia.strip()).strip(),
            "actualizado_en": ahora_iso(),
        })
        self.s.aud.registrar(actor, "error_confirmado_humano", caso_id, modelo=caso["modelo_id"])
        self.comprobar_consecutivos(caso["modelo_id"])
        return self.s.bd.uno("SELECT * FROM casos_error WHERE id = ?", (caso_id,))

    def descartar_humano(self, caso_id: str, motivo: str, actor: str) -> dict:
        caso = self.s.bd.uno("SELECT * FROM casos_error WHERE id = ?", (caso_id,))
        if not caso:
            raise KeyError(caso_id)
        self.s.bd.actualizar("casos_error", caso_id, {
            "estado": "descartado", "nota": f"Descartado por revisión humana: {motivo.strip()}"[:1000],
            "actualizado_en": ahora_iso(),
        })
        self.s.bd.ejecutar("UPDATE lecciones SET activa = 0 WHERE caso_error_id = ?", (caso_id,))
        self.s.aud.registrar(actor, "error_descartado_humano", caso_id, modelo=caso["modelo_id"])
        # Si el modelo estaba pendiente de recuperación por este error, se anula.
        pendiente = self.s.bd.uno(
            "SELECT * FROM recuperaciones WHERE modelo_id = ? AND estado IN ('pendiente', 'no_superada_reintentable') "
            "ORDER BY creada_en DESC LIMIT 1",
            (caso["modelo_id"],),
        )
        if pendiente and caso_id in (pendiente.get("errores") or []):
            self.s.bd.actualizar("recuperaciones", pendiente["id"], {
                "estado": "anulada", "nota": "Anulada: uno de los errores se descartó en revisión humana",
                "cerrada_en": ahora_iso()})
            self.s.memoria.fijar_estado(caso["modelo_id"], "activo", "Recuperación anulada tras revisión humana")
            self.s.aud.registrar(actor, "recuperacion_anulada", pendiente["id"], modelo=caso["modelo_id"])
        return self.s.bd.uno("SELECT * FROM casos_error WHERE id = ?", (caso_id,))

    # -- proceso de recuperación ------------------------------------------------------------------
    def pendientes(self) -> list[dict]:
        return self.s.bd.todos(
            "SELECT * FROM recuperaciones WHERE estado IN ('pendiente', 'no_superada_reintentable') ORDER BY creada_en"
        )

    async def ejecutar(self, recuperacion_id: str) -> dict:
        s = self.s
        rec = s.bd.uno("SELECT * FROM recuperaciones WHERE id = ?", (recuperacion_id,))
        if not rec or rec["estado"] not in ("pendiente", "no_superada_reintentable"):
            return rec or {}
        modelo_id = rec["modelo_id"]
        eleccion = await s.elecciones.asegurar()
        jueza = None
        if eleccion:
            for candidata in (eleccion["jueza_id"], eleccion["suplente_id"]):
                if candidata and candidata != modelo_id and s.reg.disponibilidad(s.reg.modelos[candidata])[0] \
                        and s.memoria.estado_modelo(candidata)["estado"] == "activo":
                    jueza = candidata
                    break
        if jueza is None:
            s.bd.actualizar("recuperaciones", rec["id"], {"nota": "Esperando a que haya una jueza disponible"})
            return s.bd.uno("SELECT * FROM recuperaciones WHERE id = ?", (rec["id"],))
        s.bd.actualizar("recuperaciones", rec["id"], {"estado": "en_curso", "jueza_id": jueza})
        s.aud.registrar("sistema", "recuperacion_en_curso", rec["id"], modelo=modelo_id, jueza=jueza, intento=rec["intento"])

        errores = []
        for eid in rec.get("errores") or []:
            c = s.bd.uno("SELECT c.*, t.peticion, t.sensibilidad FROM casos_error c LEFT JOIN tareas t ON t.id = c.tarea_id "
                         "WHERE c.id = ?", (eid,))
            if c:
                errores.append({
                    "categoria": c["categoria"], "descripcion": c["descripcion"], "evidencia": c["evidencia"],
                    # el contenido de tareas sensibles no se reutiliza
                    "peticion": None if c.get("sensibilidad") == "sensible" or (c.get("peticion") or "").startswith("[eliminado")
                    else c.get("peticion"),
                })
        n = int(s.cfg["aprendizaje"]["ejercicios_recuperacion"])
        prompt, context = prompts.recuperacion_generar(errores, n)
        resp, _ = await llamar(s, jueza, prompt, context, opciones(s, "jueza"), recuperacion_id=rec["id"])
        plan = extraer_json(resp.texto) if resp.ok else None
        ejercicios = [e for e in (plan or {}).get("ejercicios", []) if isinstance(e, dict) and e.get("enunciado")][:n]
        if not ejercicios:
            s.bd.actualizar("recuperaciones", rec["id"], {"estado": "pendiente", "nota": "La jueza no generó ejercicios válidos; se reintentará"})
            return s.bd.uno("SELECT * FROM recuperaciones WHERE id = ?", (rec["id"],))
        explicacion = str(plan.get("explicacion") or "")[:3000]
        leccion = str(plan.get("leccion") or "")[:1000]
        s.bd.actualizar("recuperaciones", rec["id"], {"explicacion": explicacion, "leccion": leccion})
        if leccion:
            s.bd.insertar("lecciones", {"id": nuevo_id("le"), "modelo_id": modelo_id, "caso_error_id": None,
                                        "recuperacion_id": rec["id"], "texto": f"[Recuperación] {leccion}",
                                        "activa": 1, "creada_en": ahora_iso()})

        # El modelo resuelve los ejercicios con sus lecciones en el contexto.
        lecciones = [l["texto"] for l in s.memoria.lecciones_activas(modelo_id)]

        async def resolver(i: int, ej: dict) -> dict:
            p, ctx = prompts.trabajadora(str(ej["enunciado"]), lecciones)
            r, _ = await llamar(s, modelo_id, p, ctx, opciones(s, "trabajadora"), recuperacion_id=rec["id"])
            return {"numero": i + 1, "enunciado": str(ej["enunciado"])[:2000], "criterio": str(ej.get("criterio") or "")[:1000],
                    "respuesta": r.texto if r.ok else ""}

        resueltos = list(await asyncio.gather(*(resolver(i, e) for i, e in enumerate(ejercicios))))
        prompt, context = prompts.recuperacion_calificar(resueltos)
        resp, _ = await llamar(s, jueza, prompt, context, opciones(s, "jueza"), recuperacion_id=rec["id"])
        notas = {}
        for r in (extraer_json(resp.texto) or {}).get("resultados", []) if resp.ok else []:
            if isinstance(r, dict):
                try:
                    notas[int(r.get("ejercicio"))] = (bool(r.get("aprobada")), str(r.get("justificacion") or "")[:1000])
                except (TypeError, ValueError):
                    pass
        aprobadas = 0
        for e in resueltos:
            aprobada, justificacion = notas.get(e["numero"], (False, "Sin calificación de la jueza"))
            # Si el ejercicio es una cuenta, manda la comprobación determinista.
            expr = verifiers.extraer_expresion(e["enunciado"])
            if expr:
                veredicto, detalle = verifiers.comprobar_propuesta(e["respuesta"], expr, verifiers.calcular(expr))
                if veredicto != "indeterminada":
                    aprobada, justificacion = veredicto == "correcta", f"{justificacion} [Comprobación determinista: {detalle}]".strip()
            aprobadas += int(aprobada)
            s.bd.insertar("pruebas_recuperacion", {
                "id": nuevo_id("pz"), "recuperacion_id": rec["id"], "numero": e["numero"], "enunciado": e["enunciado"],
                "criterio": e["criterio"], "respuesta": e["respuesta"], "aprobada": int(aprobada),
                "justificacion": justificacion, "creada_en": ahora_iso(),
            })
        puntuacion = round(aprobadas / len(resueltos), 3)
        umbral = float(s.cfg["aprendizaje"]["umbral_aprobado"])
        max_intentos = int(s.cfg["aprendizaje"]["max_intentos"])
        if puntuacion >= umbral:
            s.bd.actualizar("recuperaciones", rec["id"], {"estado": "superada", "puntuacion": puntuacion, "cerrada_en": ahora_iso()})
            s.memoria.fijar_estado(modelo_id, "activo", f"Reincorporado tras superar la recuperación ({puntuacion:.0%})", reincorporado=True)
            s.aud.registrar(jueza, "recuperacion_superada", rec["id"], modelo=modelo_id, puntuacion=puntuacion)
        elif rec["intento"] < max_intentos:
            s.bd.actualizar("recuperaciones", rec["id"], {"estado": "no_superada", "puntuacion": puntuacion, "cerrada_en": ahora_iso()})
            nueva = {**{k: rec[k] for k in ("modelo_id", "errores")}, "id": nuevo_id("rc"), "estado": "no_superada_reintentable",
                     "intento": rec["intento"] + 1, "jueza_id": None, "explicacion": None, "leccion": None, "puntuacion": None,
                     "nota": f"Reintento tras no superar el intento {rec['intento']} ({puntuacion:.0%})",
                     "creada_en": ahora_iso(), "cerrada_en": None}
            s.bd.insertar("recuperaciones", nueva)
            s.aud.registrar(jueza, "recuperacion_no_superada", rec["id"], modelo=modelo_id, puntuacion=puntuacion, reintento=nueva["id"])
        else:
            s.bd.actualizar("recuperaciones", rec["id"], {"estado": "no_superada", "puntuacion": puntuacion, "cerrada_en": ahora_iso(),
                                                          "nota": "Agotados los intentos: requiere revisión humana"})
            s.memoria.fijar_estado(modelo_id, "requiere_revision_humana", "Agotó los intentos de recuperación")
            s.aud.registrar(jueza, "recuperacion_agotada", rec["id"], modelo=modelo_id, puntuacion=puntuacion)
        evento(_log, "Recuperación evaluada", modelo=modelo_id, puntuacion=puntuacion)
        return s.bd.uno("SELECT * FROM recuperaciones WHERE id = ?", (rec["id"],))
