"""ELECTION: elección diaria de la jueza (apartado 4.2).

Proceso (reglas versionadas y publicadas antes de votar):
1. Candidatas: todos los modelos disponibles y activos (no en recuperación).
2. Métricas objetivas de su trabajo como evaluadoras en la ventana configurada
   (detección de errores, precisión, calidad de justificación, consistencia,
   imparcialidad) + una prueba común de calibración con respuestas conocidas.
3. Elegibilidad: superar la calibración mínima y no exceder el límite de
   mandatos consecutivos.
4. Votación: cada modelo activo ordena a las candidatas a partir de expedientes
   anónimos. Nadie se vota a sí mismo (conflicto declarado).
5. Resultado = peso_metricas · métricas + peso_votos · votos (Borda normalizado).
6. Desempate predeterminado: mejor calibración → menos mandatos → orden fijo por hash.
7. La segunda clasificada es la suplente.

Las elecciones y los votos quedan en registros que no se pueden modificar.
"""

from __future__ import annotations

import asyncio
import random
import threading
from datetime import datetime, timedelta

from . import prompts
from .evaluation import anonimizar, normalizar_evaluacion
from .logs import evento, log
from .util import ahora_iso, ahora_utc, extraer_json, nuevo_id, recortar, sha256
from .workers import llamar, opciones

_log = log("eleccion")

REINTENTO_MIN = 10  # tras una elección sin candidatas, no se repite automáticamente antes de este plazo

DESEMPATE = ("1) mayor puntuación en la calibración; 2) menos mandatos ejercidos en total; "
             "3) orden fijo dado por sha256(periodo + id del modelo)")


class Elecciones:
    def __init__(self, sistema):
        self.s = sistema
        self._lock = threading.Lock()

    # -- periodo ----------------------------------------------------------------------
    def _ahora_local(self) -> datetime:
        nombre = self.s.cfg["eleccion"].get("zona_horaria")
        try:
            from zoneinfo import ZoneInfo

            return datetime.now(ZoneInfo(nombre))
        except Exception:  # Windows sin base de zonas horarias: hora local del sistema
            return datetime.now().astimezone()

    def periodo_actual(self) -> str:
        try:
            h, m = (int(x) for x in str(self.s.cfg["eleccion"].get("hora", "00:00")).split(":"))
        except ValueError:
            h, m = 0, 0
        return (self._ahora_local() - timedelta(hours=h, minutes=m)).date().isoformat()

    def reglas(self) -> dict:
        e = self.s.cfg["eleccion"]
        return {
            "version_reglas": e["version_reglas"],
            "periodicidad": f"diaria, a las {e['hora']} ({e['zona_horaria']})",
            "peso_metricas": e["peso_metricas"],
            "peso_votos": e["peso_votos"],
            "pesos_metricas": e["pesos_metricas"],
            "calibracion_minima": e["calibracion_minima"],
            "max_mandatos_consecutivos": e["max_mandatos_consecutivos"],
            "ventana_dias": e["ventana_dias"],
            "casos_calibracion": len(self.s.cfg.get("calibracion") or []),
            "electorado": "todos los modelos activos, incluida la jueza saliente; nadie se vota a sí mismo",
            "voto": "ranking completo; puntos Borda normalizados entre 0 y 1; se permite la abstención",
            "desempate": DESEMPATE,
            "suplente": "la segunda clasificada",
            "metricas_sin_datos": "valor neutro 0,5 (imparcialidad: 1,0 si no hay indicios de favoritismo)",
        }

    def intentada(self, periodo: str | None = None) -> bool:
        """¿Se ha intentado ya alguna elección en este periodo (aunque fallara)?"""
        return bool(self.s.bd.escalar("SELECT COUNT(*) FROM elecciones WHERE periodo = ?",
                                      (periodo or self.periodo_actual(),)))

    def reintento_permitido(self) -> bool:
        """No repetir elecciones fallidas seguidas antes de REINTENTO_MIN (ahorra cuota)."""
        ultima = self.s.bd.uno(
            "SELECT estado, creada_en FROM elecciones WHERE periodo = ? ORDER BY creada_en DESC LIMIT 1",
            (self.periodo_actual(),),
        )
        if not ultima or ultima["estado"] == "completada":
            return True
        return ultima["creada_en"] <= (ahora_utc() - timedelta(minutes=REINTENTO_MIN)).isoformat()

    def ultima_fallida(self) -> dict | None:
        if self.vigente():
            return None
        return self.s.bd.uno(
            "SELECT * FROM elecciones WHERE periodo = ? AND estado != 'completada' ORDER BY creada_en DESC LIMIT 1",
            (self.periodo_actual(),),
        )

    def vigente(self, periodo: str | None = None) -> dict | None:
        return self.s.bd.uno(
            "SELECT * FROM elecciones WHERE periodo = ? AND estado = 'completada' ORDER BY creada_en DESC LIMIT 1",
            (periodo or self.periodo_actual(),),
        )

    async def asegurar(self) -> dict | None:
        """Devuelve la elección vigente del periodo; si no la hay, la celebra."""
        e = self.vigente()
        if e:
            return e
        await asyncio.to_thread(self._lock.acquire)
        try:
            e = self.vigente()
            if e:
                return e
            fallida = self.s.bd.uno(
                "SELECT creada_en FROM elecciones WHERE periodo = ? AND estado != 'completada' ORDER BY creada_en DESC LIMIT 1",
                (self.periodo_actual(),),
            )
            if fallida and fallida["creada_en"] > (ahora_utc() - timedelta(minutes=REINTENTO_MIN)).isoformat():
                return None  # se intentó hace poco y no hubo candidatas: no se gasta cuota repitiéndola
            return await self._celebrar("ordinaria", None, ())
        finally:
            self._lock.release()

    async def reelegir_si_hace_falta(self, hay_jueza, motivo: str) -> dict | None:
        """Elección extraordinaria solo si, ya con el cerrojo, la vigente sigue sin jueza disponible.

        Evita que dos tareas (o una tarea y la interfaz) celebren elecciones seguidas.
        """
        await asyncio.to_thread(self._lock.acquire)
        try:
            vigente = self.vigente()
            if vigente and hay_jueza(vigente):
                return vigente
            if not self.reintento_permitido():
                return vigente
            return await self._celebrar("extraordinaria", motivo, ())
        finally:
            self._lock.release()

    async def celebrar(self, tipo: str = "extraordinaria", motivo: str | None = None, excluir: tuple = ()) -> dict:
        await asyncio.to_thread(self._lock.acquire)
        try:
            return await self._celebrar(tipo, motivo, excluir)
        finally:
            self._lock.release()

    # -- calibración ----------------------------------------------------------------------
    async def _calibrar(self, eid: str, modelo_id: str) -> tuple[float | None, list[dict]]:
        casos = list(self.s.cfg.get("calibracion") or [])
        if not casos:
            return 0.5, []
        random.SystemRandom().shuffle(casos)
        etiquetados = [{"etiqueta": f"K{i + 1}", "peticion": c["peticion"], "texto": c["propuesta"], "_caso": c}
                       for i, c in enumerate(casos)]
        prompt, context = prompts.calibracion(etiquetados, self.s.cfg["rubrica"])
        resp, _ = await llamar(self.s, modelo_id, prompt, context, opciones(self.s, "evaluadora"), eleccion_id=eid)
        if not resp.ok:
            return None, [{"motivo": f"{resp.estado}: {resp.error}"}]
        datos = extraer_json(resp.texto)
        if not datos or not isinstance(datos.get("evaluaciones"), list):
            return None, [{"motivo": "Respuesta de calibración sin JSON válido"}]
        por_etiqueta = {str(e.get("propuesta", "")).strip().upper(): e for e in datos["evaluaciones"] if isinstance(e, dict)}
        detalle, total = [], 0.0
        for c in etiquetados:
            ev = normalizar_evaluacion(por_etiqueta.get(c["etiqueta"], {"abstencion": True}), self.s.cfg["rubrica"])
            exactitud = ev["puntuaciones"].get("exactitud")
            senala = any(e["verificable"] for e in ev["errores"]) or (exactitud is not None and exactitud <= 4)
            duda = any(not e["verificable"] for e in ev["errores"])
            if ev["abstencion"]:
                puntos, resultado = 0.25, "abstención"
            elif c["_caso"].get("tiene_error"):
                puntos, resultado = (1.0, "detectó el error") if senala else (0.0, "no detectó el error")
            elif senala:
                puntos, resultado = 0.0, "falso positivo"
            elif duda:
                puntos, resultado = 0.5, "duda sin fundamento"
            else:
                puntos, resultado = 1.0, "correcta"
            total += puntos
            detalle.append({"caso": c["_caso"]["id"], "resultado": resultado, "puntos": puntos})
        return round(total / len(etiquetados), 4), detalle

    # -- votación -----------------------------------------------------------------------------
    async def _votar(self, eid: str, votante: str, papeleta: list[dict]) -> dict:
        reglas = self.reglas()
        prompt, context = prompts.votante([{k: v for k, v in c.items() if not k.startswith("_")} for c in papeleta], reglas)
        resp, _ = await llamar(self.s, votante, prompt, context, opciones(self.s, "votante"), eleccion_id=eid)
        voto = {"id": nuevo_id("vo"), "eleccion_id": eid, "votante_id": votante, "ranking": [], "puntos": {},
                "justificacion": "", "abstencion": 0, "valido": 0, "creada_en": ahora_iso()}
        if not resp.ok:
            voto["justificacion"] = f"Sin voto: {resp.estado}"
            return voto
        datos = extraer_json(resp.texto) or {}
        voto["justificacion"] = str(datos.get("justificacion") or "")[:1500]
        if datos.get("abstencion"):
            voto["abstencion"], voto["valido"] = 1, 1
            return voto
        mapa = {c["etiqueta"]: c["_modelo"] for c in papeleta}
        ranking = []
        for etiqueta in datos.get("ranking") or []:
            mid = mapa.get(str(etiqueta).strip().upper())
            if mid and mid not in ranking:
                ranking.append(mid)
        if not ranking:
            voto["justificacion"] = voto["justificacion"] or "Voto nulo: ranking vacío o ilegible"
            return voto
        k = len(papeleta)
        puntos = {c["_modelo"]: 0.0 for c in papeleta}
        for i, mid in enumerate(ranking):
            puntos[mid] = 1.0 if k == 1 else (k - 1 - i) / (k - 1)
        voto.update({"ranking": ranking, "puntos": puntos, "valido": 1})
        return voto

    # -- elección completa ------------------------------------------------------------------------
    async def _celebrar(self, tipo: str, motivo: str | None, excluir: tuple) -> dict:
        s = self.s
        cfg_e = s.cfg["eleccion"]
        periodo = self.periodo_actual()
        eid = nuevo_id("el")
        reglas = self.reglas()
        candidatas = [m.id for m in s.reg.disponibles()
                      if s.memoria.estado_modelo(m.id)["estado"] == "activo" and m.id not in excluir]
        evento(_log, "Elección de jueza", tipo=tipo, periodo=periodo, candidatas=len(candidatas))
        base = {"id": eid, "periodo": periodo, "tipo": tipo, "creada_en": ahora_iso(),
                "version_reglas": cfg_e["version_reglas"], "reglas": reglas, "candidatas": candidatas,
                "desempate": None, "motivo": motivo}
        if not candidatas:
            fila = {**base, "elegibilidad": {}, "metricas": {}, "puntuaciones": {}, "estado": "sin_candidatas",
                    "jueza_id": None, "suplente_id": None, "margen": None, "participacion": None,
                    "abstenciones": [], "conflictos": []}
            s.bd.insertar("elecciones", fila)
            s.aud.registrar("sistema", "eleccion_sin_candidatas", eid, periodo=periodo, tipo=tipo)
            return fila

        # 1) métricas objetivas + calibración
        calibraciones = await asyncio.gather(*(self._calibrar(eid, m) for m in candidatas))
        pesos = cfg_e["pesos_metricas"]
        metricas, elegibilidad = {}, {}
        hay_otras = len(candidatas) > 1
        for mid, (cal, detalle) in zip(candidatas, calibraciones):
            hist = s.memoria.metricas_evaluadora(mid)
            valores = {
                "deteccion": hist["deteccion"], "precision": hist["precision"],
                "justificacion": hist["justificacion"], "consistencia": hist["consistencia"],
                "imparcialidad": hist["imparcialidad"], "calibracion": cal,
            }
            usados = {k: (0.5 if v is None else v) for k, v in valores.items()}
            objetiva = sum(pesos[k] * usados[k] for k in pesos) / sum(pesos.values())
            metricas[mid] = {**valores, "objetiva": round(objetiva, 4), "casos_historial": hist["casos"],
                             "calibracion_detalle": detalle, "mandatos": s.memoria.mandatos(mid),
                             "mandatos_consecutivos": s.memoria.mandatos_consecutivos(mid, periodo)}
            motivos = []
            if cal is None:
                causa = (detalle[0].get("motivo") if detalle else "") or "sin respuesta"
                motivos.append(f"no completó la prueba de calibración ({causa})")
            elif cal < float(cfg_e["calibracion_minima"]):
                motivos.append(f"calibración {cal:.2f} por debajo del mínimo {cfg_e['calibracion_minima']}")
            if metricas[mid]["mandatos_consecutivos"] >= int(cfg_e["max_mandatos_consecutivos"]) and hay_otras:
                motivos.append("ha alcanzado el límite de mandatos consecutivos")
            elegibilidad[mid] = {"elegible": not motivos, "motivos": motivos,
                                 "nueva": hist["casos"] == 0}
        elegibles = [m for m in candidatas if elegibilidad[m]["elegible"]]
        if not elegibles:
            # Si el único motivo es el límite de mandatos, se relaja (mejor una jueza que ninguna).
            elegibles = [m for m in candidatas if metricas[m]["calibracion"] is not None
                         and metricas[m]["calibracion"] >= float(cfg_e["calibracion_minima"])]
            for m in elegibles:
                elegibilidad[m] = {"elegible": True, "motivos": ["límite de mandatos relajado: no hay otras elegibles"],
                                   "nueva": elegibilidad[m]["nueva"]}

        # 2) votación con expedientes anónimos
        votos, conflictos, abstenciones = [], [], []
        if elegibles:
            rnd = random.SystemRandom()
            terminos = []
            for mid in candidatas:
                if s.reg.modelos.get(mid):
                    terminos += s.reg.modelos[mid].terminos_identidad()
            expedientes = {}
            for mid in elegibles:
                muestras = s.bd.todos(
                    "SELECT justificacion FROM evaluaciones WHERE evaluadora_id = ? AND abstencion = 0 "
                    "AND justificacion IS NOT NULL AND justificacion != '' ORDER BY creada_en DESC LIMIT 2",
                    (mid,),
                )
                expedientes[mid] = {
                    "_modelo": mid,
                    "metricas": {k: (None if metricas[mid][k] is None else round(metricas[mid][k], 3))
                                 for k in ("deteccion", "precision", "justificacion", "consistencia", "calibracion", "imparcialidad")},
                    "casos_medidos": metricas[mid]["casos_historial"],
                    "puntuacion_metricas": metricas[mid]["objetiva"],
                    "mandatos_previos": metricas[mid]["mandatos"],
                    "ejemplos_de_justificacion": [recortar(anonimizar(m["justificacion"], terminos), 300) for m in muestras],
                }
            tareas_voto = []
            for votante in candidatas:
                papeleta = [dict(expedientes[c]) for c in elegibles if c != votante]
                if any(c == votante for c in elegibles):
                    conflictos.append({"votante": votante, "motivo": "no puede votarse a sí misma"})
                if not papeleta:
                    continue
                rnd.shuffle(papeleta)
                for i, c in enumerate(papeleta):
                    c["etiqueta"] = f"C{i + 1}"
                tareas_voto.append(self._votar(eid, votante, papeleta))
            votos = list(await asyncio.gather(*tareas_voto))
            abstenciones = [v["votante_id"] for v in votos if v["abstencion"]]

        # 3) agregación
        validos = [v for v in votos if v["valido"] and not v["abstencion"]]
        puntuaciones = {}
        hay_votos = any(validos)
        for mid in elegibles:
            recibidos = [v["puntos"][mid] for v in validos if mid in v["puntos"]]
            voto = sum(recibidos) / len(recibidos) if recibidos else None
            if hay_votos:
                final = cfg_e["peso_metricas"] * metricas[mid]["objetiva"] + cfg_e["peso_votos"] * (0.5 if voto is None else voto)
            else:
                final = metricas[mid]["objetiva"]
            puntuaciones[mid] = {"objetiva": metricas[mid]["objetiva"],
                                 "votos": None if voto is None else round(voto, 4),
                                 "votos_recibidos": len(recibidos), "final": round(final, 6)}

        def clave(mid: str):
            return (-round(puntuaciones[mid]["final"], 9), -(metricas[mid]["calibracion"] or 0),
                    metricas[mid]["mandatos"], sha256(periodo + mid))

        orden = sorted(elegibles, key=clave)
        desempate = None
        if len(orden) >= 2 and round(puntuaciones[orden[0]]["final"], 9) == round(puntuaciones[orden[1]]["final"], 9):
            a, b = orden[0], orden[1]
            if (metricas[a]["calibracion"] or 0) != (metricas[b]["calibracion"] or 0):
                criterio = "mejor calibración"
            elif metricas[a]["mandatos"] != metricas[b]["mandatos"]:
                criterio = "menos mandatos ejercidos"
            else:
                criterio = "orden fijo por hash"
            desempate = f"Empate en la puntuación final entre las dos primeras; decide: {criterio}."
        for i, mid in enumerate(orden):
            puntuaciones[mid]["puesto"] = i + 1
        jueza = orden[0] if orden else None
        suplente = orden[1] if len(orden) > 1 else None
        margen = round(puntuaciones[orden[0]]["final"] - puntuaciones[orden[1]]["final"], 6) if len(orden) > 1 else None
        votantes = len([v for v in votos])
        participacion = round(len([v for v in votos if v["valido"]]) / votantes, 4) if votantes else None
        fila = {
            **base,
            "elegibilidad": elegibilidad,
            "metricas": metricas,
            "puntuaciones": {"por_modelo": puntuaciones, "orden": orden,
                             "nota": None if hay_votos else "Sin votos válidos: decide solo la parte de métricas"},
            "jueza_id": jueza,
            "suplente_id": suplente,
            "margen": margen,
            "participacion": participacion,
            "abstenciones": abstenciones,
            "conflictos": conflictos,
            "desempate": desempate,
            "estado": "completada" if jueza else "sin_candidatas",
            "motivo": motivo if jueza else (motivo or "Ninguna candidata superó la calibración mínima"),
        }
        with s.bd.transaccion():
            s.bd.insertar("elecciones", fila)
            for v in votos:
                s.bd.insertar("votos", v)
        s.aud.registrar("sistema", "eleccion_celebrada", eid, periodo=periodo, tipo=tipo, jueza=jueza,
                        suplente=suplente, margen=margen, participacion=participacion,
                        version_reglas=cfg_e["version_reglas"], motivo=motivo)
        evento(_log, "Jueza elegida", jueza=jueza, suplente=suplente, periodo=periodo)
        return fila
