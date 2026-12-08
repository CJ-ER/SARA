"""CORE: orquesta el ciclo de una petición (apartado 2).

1. Recepción       – identificador, validaciones y parámetros.
2. Preparación     – modelos habilitados, jueza del periodo, contexto común.
3. Distribución    – la misma petición a todas las trabajadoras, en paralelo.
4. Respuestas      – propuestas independientes, congeladas al llegar.
5. Evaluación      – revisión cruzada anónima con rúbrica común.
6. Supervisión     – la jueza revisa, puede pedir correcciones (rondas limitadas).
7. Consolidación   – conclusión, aportaciones, correcciones, desacuerdos y confianza.
8. Entrega/aprendizaje – respuesta final, errores confirmados, regla de consecutivos.

El CORE no juzga la calidad por sí mismo: coordina, aplica límites y registra.
Regla de integridad: una tarea solo se presenta como evaluación multiagente
completa si todas las trabajadoras respondieron de forma independiente, cada
propuesta recibió evaluación cruzada y la jueza resolvió.
"""

from __future__ import annotations

import asyncio
import shlex
import time
from pathlib import Path
import threading
from collections import Counter
from datetime import timedelta

from . import costs, evaluation, judge, prompts, servidores, verifiers, workers
from .agente_ciclo import MotorAgente
from .audit import Auditoria
from .config import Config
from .db import BD
from .election import Elecciones
from .learning import Aprendizaje
from .logs import evento, log
from .memory import Memoria
from .metrics import Metricas
from .providers import ErrorProveedor, Registro
from .providers.registry import USUARIO
from .security import Seguridad
from .util import ahora_iso, ahora_utc, extraer_json, nuevo_id, recortar, sha256

_log = log("core")

FASES = [
    ("recepcion", "Recepción"),
    ("preparacion", "Preparación"),
    ("distribucion", "Distribución paralela"),
    ("respuestas", "Respuestas independientes"),
    ("evaluacion", "Evaluación entre iguales"),
    ("supervision", "Supervisión de la jueza"),
    ("consolidacion", "Consolidación"),
    ("entrega", "Entrega y aprendizaje"),
]
ESTADOS_MODELO = {"en_recuperacion": "está en recuperación", "deshabilitado": "deshabilitado",
                  "requiere_revision_humana": "pendiente de revisión humana tras agotar la recuperación"}
ESTADOS_FINALES = ("completada", "completada_parcial", "pendiente_revision_humana", "rechazada_por_humano", "fallida")


# Intercambios anteriores de la conversación que reciben los modelos como contexto.
MAX_INTERCAMBIOS_CONTEXTO = 4

class ErrorValidacion(ValueError):
    def __init__(self, mensaje: str, codigo: int = 400):
        super().__init__(mensaje)
        self.codigo = codigo


class Sara:
    def __init__(self, cfg: Config | None = None, bd: BD | None = None, registro: Registro | None = None,
                 autodetectar: bool = True):
        self.cfg = cfg or Config()
        self.bd = bd or BD(self.cfg.ruta(self.cfg["datos"]["ruta_bd"]))
        self.aud = Auditoria(self.bd)
        self.reg = registro or Registro(self.cfg, autodetectar=autodetectar)
        self.memoria = Memoria(self.bd, self.cfg)
        self.metricas = Metricas()
        self.elecciones = Elecciones(self)
        self.aprendizaje = Aprendizaje(self)
        self.seguridad = Seguridad(self.cfg)
        self.servidores = servidores.Servidores(Path(self.cfg.ruta(self.cfg["datos"]["ruta_bd"])).parent / "servidores.json")
        self._sem = threading.BoundedSemaphore(max(1, int(self.cfg["tareas"]["max_tareas_concurrentes"])))
        self._sesiones: dict[str, dict] = {}  # modo público: claves/modelos por usuario, solo en memoria
        self._lock_recuperacion = threading.Lock()
        self._hilos: set[threading.Thread] = set()
        self.agente = MotorAgente(self)
        self._recuperar_interrumpidas()

    # ======================================================================================
    # Tareas
    # ======================================================================================
    def _recuperar_interrumpidas(self) -> None:
        self.agente.recuperar_interrumpidas()  # las tareas del agente quedan en pausa, no fallidas
        for t in self.bd.todos("SELECT id FROM tareas WHERE estado IN ('recibida', 'en_curso')"):
            self.bd.actualizar("tareas", t["id"], {"estado": "fallida", "error": "Interrumpida por un reinicio de SARA",
                                                   "terminada_en": ahora_iso(), "actualizada_en": ahora_iso()})
            self.aud.registrar("sistema", "tarea_interrumpida", t["id"])
        # Una recuperación cortada por un reinicio vuelve a la cola y se repite entera.
        for r in self.bd.todos("SELECT id FROM recuperaciones WHERE estado = 'en_curso'"):
            self.bd.actualizar("recuperaciones", r["id"], {"estado": "pendiente",
                                                           "nota": "Interrumpida por un reinicio: se repetirá"})
            self.aud.registrar("sistema", "recuperacion_interrumpida", r["id"])

    def crear_tarea(self, peticion: str, modelos: list[str] | None = None, sensibilidad: str = "normal",
                    retencion_dias: int | None = None, alto_impacto: bool = False,
                    presupuesto_usd: float | None = None, actor: str = "usuario",
                    conversacion: str | None = None, tipo: str | None = None, objetivo: str | None = None,
                    cliente: str | None = None) -> dict:
        t_cfg = self.cfg["tareas"]
        peticion = (peticion or "").strip()
        if not peticion:
            raise ErrorValidacion("La petición está vacía")
        if len(peticion) > int(t_cfg["max_caracteres_peticion"]):
            raise ErrorValidacion(f"La petición supera el máximo de {t_cfg['max_caracteres_peticion']} caracteres")
        if sensibilidad not in ("normal", "sensible"):
            raise ErrorValidacion("La sensibilidad debe ser 'normal' o 'sensible'")
        try:
            retencion = int(retencion_dias if retencion_dias is not None else t_cfg["retencion_dias_defecto"])
        except (TypeError, ValueError):
            raise ErrorValidacion("La retención debe ser un número de días") from None
        if not 1 <= retencion <= 3650:
            raise ErrorValidacion("La retención debe estar entre 1 y 3650 días")
        if modelos:
            if not isinstance(modelos, list) or not all(isinstance(m, str) for m in modelos):
                raise ErrorValidacion("'modelos' debe ser una lista de identificadores")
            desconocidos = [m for m in modelos if m not in self.reg.modelos]
            if desconocidos:
                raise ErrorValidacion(f"Modelos desconocidos: {', '.join(desconocidos)}")
            modelos = list(dict.fromkeys(modelos))
        conv_id = None
        if conversacion:
            if not isinstance(conversacion, str):
                raise ErrorValidacion("'conversacion' debe ser el identificador de una tarea")
            previa = self.bd.uno("SELECT id, conversacion_id FROM tareas WHERE id = ?", (conversacion,))
            if previa is None:
                raise ErrorValidacion("La conversación no existe")
            conv_id = previa["conversacion_id"] or previa["id"]
            # Si algo de la conversación fue sensible, la continuación también lo es: el contexto
            # previo no puede acabar en un proveedor externo.
            if self.bd.uno("SELECT 1 AS x FROM tareas WHERE (conversacion_id = ? OR id = ?) AND sensibilidad = 'sensible'",
                           (conv_id, conv_id)):
                sensibilidad = "sensible"
        hash_peticion = sha256(peticion if conv_id is None else f"{conv_id}\n{peticion}")
        presupuesto = float(presupuesto_usd if presupuesto_usd is not None else t_cfg["presupuesto_tarea_usd"])
        if presupuesto < 0 or presupuesto > float(t_cfg["presupuesto_diario_usd"]):
            raise ErrorValidacion("El presupuesto de la tarea debe estar entre 0 y el presupuesto diario")
        # La misma petición, con las mismas opciones, ya en marcha: no se lanza otra vez (doble clic).
        en_marcha = self.bd.todos(
            "SELECT id, modelos_solicitados, sensibilidad FROM tareas WHERE hash_peticion = ? "
            "AND estado IN ('recibida', 'en_curso') ORDER BY creada_en DESC",
            (hash_peticion,),
        )
        for t in en_marcha:
            if (t["modelos_solicitados"] or []) == (modelos or []) and t["sensibilidad"] == sensibilidad:
                return {**self.tarea(t["id"]), "duplicada": True}
        gastado = costs.gasto_hoy(self.bd)
        if gastado >= float(t_cfg["presupuesto_diario_usd"]):
            raise ErrorValidacion(f"Se ha alcanzado el presupuesto diario ({gastado:.4f} USD). Inténtalo mañana o súbelo en config/sara.json", 429)

        ahora = ahora_utc()
        tid = nuevo_id("t")
        fases = [{"clave": c, "nombre": n, "estado": "pendiente", "inicio": None, "fin": None, "detalle": None} for c, n in FASES]
        tarea = {
            "id": tid, "creada_en": ahora.isoformat(timespec="milliseconds"), "actualizada_en": ahora_iso(),
            "terminada_en": None, "peticion": peticion, "hash_peticion": hash_peticion, "estado": "recibida",
            "fase": "recepcion", "fases": fases, "sensibilidad": sensibilidad, "alto_impacto": int(bool(alto_impacto)),
            "retencion_dias": retencion, "expira_en": (ahora + timedelta(days=retencion)).isoformat(timespec="milliseconds"),
            "contenido_eliminado": 0, "modelos_solicitados": modelos or [], "trabajadoras": [], "jueza_id": None,
            "eleccion_id": None, "presupuesto_usd": presupuesto, "coste_usd": 0.0, "integridad": None,
            "motivos_integridad": [], "avisos": [], "respuesta_final": None, "confianza": None,
            "confianza_etiqueta": None, "resolucion": None, "error": None, "revision_humana": None,
            "conversacion_id": conv_id or tid, "contexto": None, "tipo": tipo, "objetivo": objetivo, "cliente": cliente,
        }
        self.bd.insertar("tareas", tarea)
        self.aud.registrar(actor, "tarea_creada", tid, sensibilidad=sensibilidad, alto_impacto=bool(alto_impacto),
                           retencion_dias=retencion, modelos=modelos or "todos", hash_peticion=tarea["hash_peticion"],
                           conversacion=tarea["conversacion_id"])
        self._fase(tid, "recepcion", "hecha", "Petición validada y registrada")
        return tarea

    def tarea(self, tid: str) -> dict | None:
        return self.bd.uno("SELECT * FROM tareas WHERE id = ?", (tid,))

    # ---------------------------------------------------------------- auditoría de servidores
    def crear_auditoria(self, servidor_id: str, modelos: list[str] | None = None, actor: str = "usuario") -> dict:
        srv = self.servidores.obtener(servidor_id)
        if srv is None:
            raise ErrorValidacion("Ese servidor no está configurado")
        return self.crear_tarea(
            f"Auditoría de seguridad del servidor «{srv['nombre']}»", modelos=modelos,
            presupuesto_usd=min(float(self.cfg["auditoria"]["presupuesto_usd"]), float(self.cfg["tareas"]["presupuesto_diario_usd"])),
            actor=actor, tipo="auditoria", objetivo=servidor_id)

    def evidencias(self, tid: str) -> list[dict]:
        return self.bd.todos("SELECT * FROM evidencias_servidor WHERE tarea_id = ? ORDER BY ronda, orden", (tid,))

    def _guardar_evidencias(self, tid: str, ronda: int, comandos: list[dict], resultados: dict) -> None:
        for n, c in enumerate(comandos):
            r = resultados.get(c["id"], {})
            self.bd.insertar("evidencias_servidor", {
                "id": nuevo_id("ev"), "tarea_id": tid, "ronda": ronda, "orden": n, "area": c.get("area"),
                "titulo": c.get("titulo"), "comando": c.get("original") or c["comando"], "pedido_por": c.get("pedido_por"),
                "motivo": c.get("motivo"), "estado": c.get("estado") or ("ejecutado" if r.get("codigo") is not None else "fallido"),
                "codigo": r.get("codigo"), "salida": r.get("salida") if "salida" in r else c.get("salida"), "ts": ahora_iso(),
            })

    def _texto_evidencias(self, tid: str) -> str:
        """Los datos tal como los ven los modelos: sin decir qué IA pidió cada comando ni por qué."""
        filas = self.evidencias(tid)
        ejecutadas = [f for f in filas if f["estado"] != "rechazado"]
        rechazadas = [f for f in filas if f["estado"] == "rechazado"]
        limite = int(self.cfg["auditoria"]["max_caracteres_datos"])
        tope = max(1500, limite // max(1, len(ejecutadas)))
        largo = sum(len(f["salida"] or "") for f in ejecutadas) > limite
        bloques = []
        for f in ejecutadas:
            salida = f["salida"] or "(sin salida)"
            if largo and len(salida) > tope:
                salida = salida[:tope] + "\n[… recortado para no superar el tamaño máximo …]"
            area = servidores.AREAS.get(f["area"], f["area"] or "")
            titulo = f"{area}: {f['titulo']}" if f["ronda"] == 0 else f"Investigación (ronda {f['ronda']})"
            bloques.append(f"### {titulo}\n$ {f['comando']}  (código de salida {f['codigo']})\n```\n{salida}\n```")
        if rechazadas:
            bloques.append("### Comandos pedidos y rechazados por no ser de solo lectura o por poder leer secretos\n"
                           + "\n".join(f"- `{f['comando']}`: {f['salida']}" for f in rechazadas))
        return "\n\n".join(bloques)

    async def _preparar_auditoria(self, t: dict, trabajadoras: list[str]) -> str:
        tid = t["id"]
        srv = self.servidores.obtener(t.get("objetivo") or "")
        if srv is None:
            raise servidores.ErrorConexion("El servidor de esta auditoría ya no está configurado en SARA.")
        a_cfg = self.cfg["auditoria"]
        comandos = [{"id": f"c{i}", "comando": c, "root": root, "area": area, "titulo": titulo, "pedido_por": "catálogo"}
                    for i, (area, titulo, c, root) in enumerate(servidores.CATALOGO)]
        self._fase(tid, "preparacion", "en_curso",
                   f"Recogiendo datos de «{srv['nombre']}» por SSH ({len(comandos)} comprobaciones de solo lectura)")
        res = await asyncio.to_thread(servidores.ejecutar_lote, srv, comandos)
        self._guardar_evidencias(tid, 0, comandos, {r["id"]: r for r in res})
        vistos = {c["comando"] for c in comandos}
        rondas = int(a_cfg["rondas_investigacion"])
        for ronda in range(1, rondas + 1):
            self._fase(tid, "preparacion", "en_curso", f"Ronda de investigación {ronda} de {rondas}: las IA piden más datos")
            prompt, context = prompts.investigadora(self._texto_evidencias(tid), srv["nombre"], ronda, int(a_cfg["max_comandos_por_ia"]))
            llamadas = await asyncio.gather(*[
                workers.llamar(self, mid, prompt, context, workers.opciones(self, "investigadora", t), tarea_id=tid)
                for mid in trabajadoras])
            pedidos = []
            for mid, (resp, _) in zip(trabajadoras, llamadas):
                datos = extraer_json(resp.texto or "") if resp.estado == "ok" else None
                lista = (datos or {}).get("comandos") or []
                for item in lista[: int(a_cfg["max_comandos_por_ia"])]:
                    if not isinstance(item, dict):
                        continue
                    comando = " ".join(str(item.get("comando") or "").split())
                    if comando and comando not in vistos:
                        vistos.add(comando)
                        pedidos.append({"original": comando, "motivo": str(item.get("motivo") or "")[:300],
                                        "pedido_por": self.nombre(mid)})
            pedidos = pedidos[: int(a_cfg["max_comandos_por_ronda"])]
            if not pedidos:
                break
            aceptados = []
            for n, p in enumerate(pedidos):
                valido, razon = servidores.validar_comando(p["original"])
                root = p["original"].startswith("sudo -n ")
                p.update({"id": f"r{ronda}_{n}", "area": "investigacion", "titulo": p["motivo"],
                          "comando": p["original"][len("sudo -n "):] if root else p["original"], "root": root})
                if valido:
                    aceptados.append(p)
                else:
                    p.update({"estado": "rechazado", "salida": razon})
            res = await asyncio.to_thread(servidores.ejecutar_lote, srv, aceptados) if aceptados else []
            self._guardar_evidencias(tid, ronda, pedidos, {r["id"]: r for r in res})
        filas = self.evidencias(tid)
        ejecutados = sum(1 for f in filas if f["estado"] == "ejecutado")
        rechazados = sum(1 for f in filas if f["estado"] == "rechazado")
        self._fase(tid, "preparacion", "hecha",
                   f"{ejecutados} comandos ejecutados en «{srv['nombre']}»" + (f", {rechazados} rechazados" if rechazados else "")
                   + f" · {len(trabajadoras)} trabajadoras")
        descripcion = f"Descripción que da el responsable: {srv['descripcion']}\n" if srv.get("descripcion") else ""
        return prompts.INSTRUCCIONES_AUDITORIA.format(nombre=srv["nombre"], descripcion=descripcion,
                                                       datos=self._texto_evidencias(tid))

    # -- arreglos (SARA aplica las correcciones, con aprobación y red de seguridad) ------------
    def arreglos(self, tid: str) -> list[dict]:
        return self.bd.todos("SELECT * FROM arreglos WHERE tarea_id = ? ORDER BY orden", (tid,))

    def _normalizar_arreglo(self, a: dict) -> dict | None:
        """Valida un arreglo propuesto por un modelo. Lo que no se pueda aplicar con seguridad queda como manual."""
        if not isinstance(a, dict):
            return None
        comandos = [" ".join(str(c).split()) for c in (a.get("comandos") or []) if str(c).strip()]
        manual = bool(a.get("manual"))
        nota_manual = str(a.get("nota_manual") or "")[:1000]
        if not comandos and not manual:
            return None
        motivos = []
        for c in comandos:
            ok, motivo = servidores.validar_arreglo(c)
            if not ok:
                motivos.append(f"«{c}»: {motivo}")
        if motivos:  # algún comando no es aplicable automáticamente → a mano, explicando por qué
            manual = True
            nota_manual = (nota_manual + "\n" if nota_manual else "") + "SARA no lo aplica sola porque: " + "; ".join(motivos)
        verificar = " ".join(str(a.get("verificar") or "").split())
        if verificar:
            base = verificar[len("sudo -n "):] if verificar.startswith("sudo -n ") else verificar
            if not servidores.validar_comando(base.replace("sudo -n ", ""))[0]:
                verificar = ""
        return {
            "hallazgo": str(a.get("hallazgo") or "Arreglo")[:200],
            "gravedad": str(a.get("gravedad") or "media")[:20],
            "categoria": str(a.get("categoria") or "otro")[:30],
            "descripcion": str(a.get("descripcion") or "")[:1500],
            "comandos": comandos,
            "ficheros": [str(f) for f in (a.get("ficheros") or []) if str(f).startswith("/")][:12],
            "verificar": verificar,
            "espera": str(a.get("espera") or "")[:200],
            "recargar": " ".join(str(a.get("recargar") or "").split())[:300],
            "acceso_critico": bool(a.get("acceso_critico")),
            "manual": manual,
            "nota_manual": nota_manual,
        }

    async def _planificar_arreglos(self, tid: str) -> list[dict]:
        t = self.tarea(tid)
        if not t or t.get("tipo") != "auditoria":
            raise ErrorValidacion("Esta tarea no es una auditoría")
        if not t.get("respuesta_final"):
            raise ErrorValidacion("La auditoría todavía no tiene informe")
        srv = self.servidores.obtener(t.get("objetivo") or "")
        if srv is None:
            raise ErrorValidacion("El servidor de esta auditoría ya no está configurado")
        trabajadoras = [m for m in (t.get("trabajadoras") or []) if m in self.reg.modelos]
        if not trabajadoras:
            raise ErrorValidacion("No hay modelos disponibles para proponer arreglos")
        self.bd.ejecutar("DELETE FROM arreglos WHERE tarea_id = ?", (tid,))
        informe, datos = t["respuesta_final"], self._texto_evidencias(tid)
        prompt, ctx = prompts.arreglos_trabajadora(informe, datos)
        llamadas = await asyncio.gather(*[
            workers.llamar(self, m, prompt, ctx, workers.opciones(self, "arreglos_proponer", t), tarea_id=tid)
            for m in trabajadoras])
        candidatos = []
        for mid, (resp, _) in zip(trabajadoras, llamadas):
            if resp.estado != "ok":
                continue
            datos_json = extraer_json(resp.texto or "") or {}
            for a in (datos_json.get("arreglos") or [])[:20]:
                norm = self._normalizar_arreglo(a)
                if norm:
                    norm["propuesto_por"] = self.nombre(mid)
                    candidatos.append(norm)
        for i, c in enumerate(candidatos):
            c["id"] = f"a{i + 1}"
        plan = candidatos
        jueza = t.get("jueza_id") if t.get("jueza_id") in self.reg.modelos else None
        if jueza and candidatos:
            resumen = [{k: c[k] for k in ("id", "hallazgo", "gravedad", "categoria", "descripcion", "comandos", "manual")}
                       for c in candidatos]
            pj, cj = prompts.arreglos_jueza(informe, resumen)
            rj, _ = await workers.llamar(self, jueza, pj, cj, workers.opciones(self, "arreglos_plan", t), tarea_id=tid)
            dj = extraer_json(rj.texto or "") if rj.estado == "ok" else None
            if dj and isinstance(dj.get("plan"), list):
                por_id, elegidos = {c["id"]: c for c in candidatos}, []
                for item in dj["plan"]:
                    c = por_id.get((item or {}).get("id"))
                    if c and c not in elegidos:
                        if item.get("gravedad"):
                            c["gravedad"] = str(item["gravedad"])[:20]
                        c["nota_plan"] = str(item.get("nota") or "")[:300]
                        elegidos.append(c)
                if elegidos:
                    plan = elegidos
        if plan is candidatos:  # sin jueza: quita duplicados por hallazgo
            plan, vistos = [], set()
            for c in candidatos:
                clave = c["hallazgo"].lower().strip()
                if clave not in vistos:
                    vistos.add(clave)
                    plan.append(c)
        unico, claves = [], set()  # quita duplicados (mismos comandos o mismo hallazgo)
        for c in plan:
            clave = " | ".join(c["comandos"]).lower() if c["comandos"] else c["hallazgo"].lower().strip()
            if clave not in claves:
                claves.add(clave)
                unico.append(c)
        plan = unico
        _ORDEN = {"critica": 0, "alta": 1, "media": 2, "baja": 3}
        plan.sort(key=lambda c: (c["manual"], _ORDEN.get(c["gravedad"], 4)))
        for n, c in enumerate(plan):
            self.bd.insertar("arreglos", {
                "id": nuevo_id("arr"), "tarea_id": tid, "orden": n, "hallazgo": c["hallazgo"], "gravedad": c["gravedad"],
                "categoria": c["categoria"], "descripcion": c["descripcion"], "comandos": c["comandos"],
                "ficheros": c["ficheros"], "verificar": c["verificar"], "espera": c["espera"], "recargar": c["recargar"],
                "acceso_critico": c["acceso_critico"], "manual": c["manual"], "nota_manual": c["nota_manual"],
                "estado": "manual" if c["manual"] else "propuesto", "ts": ahora_iso(),
            })
        self.aud.registrar("sistema", "plan_arreglos", tid, total=len(plan),
                           automaticos=sum(1 for c in plan if not c["manual"]))
        return self.arreglos(tid)

    def planificar_arreglos(self, tid: str) -> list[dict]:
        with self._sem:
            return asyncio.run(self._planificar_arreglos(tid))

    def _ssh_arreglo(self, srv: dict, comandos: list[str], prefijo: str) -> list[dict]:
        """Ejecuta comandos (ya validados o propios de SARA) en el servidor y devuelve [{comando, codigo, salida}]."""
        lote = []
        for i, c in enumerate(comandos):
            root = c.startswith("sudo -n ")
            lote.append({"id": f"{prefijo}{i}", "comando": c[len("sudo -n "):] if root else c, "root": root})
        res = {r["id"]: r for r in servidores.ejecutar_lote(srv, lote)}
        return [{"comando": comandos[i], **res.get(f"{prefijo}{i}", {"codigo": None, "salida": "(sin resultado)"})}
                for i in range(len(comandos))]

    def _verificar_arreglo(self, srv: dict, a: dict) -> str:
        if not a.get("verificar"):
            return ""
        return self._ssh_arreglo(srv, [a["verificar"]], "v")[0]["salida"] or ""

    def aplicar_arreglos(self, tid: str, ids: list[str], actor: str = "usuario") -> dict:
        t = self.tarea(tid)
        if not t or t.get("tipo") != "auditoria":
            raise ErrorValidacion("Esta tarea no es una auditoría")
        srv = self.servidores.obtener(t.get("objetivo") or "")
        if srv is None:
            raise ErrorValidacion("El servidor de esta auditoría ya no está configurado")
        with self._sem:
            for aid in ids:
                a = self.bd.uno("SELECT * FROM arreglos WHERE id = ? AND tarea_id = ?", (aid, tid))
                if a and not a["manual"] and a["estado"] in ("propuesto", "fallido"):
                    self._aplicar_un_arreglo(srv, a)
        return {"arreglos": self.arreglos(tid)}

    def _aplicar_un_arreglo(self, srv: dict, a: dict) -> None:
        aid, sufijo = a["id"], f".sara-bak-{time.strftime('%Y%m%d-%H%M%S')}"
        comandos = a.get("comandos") or []
        for c in comandos:  # defensa en profundidad: se revalida justo antes de ejecutar
            ok, motivo = servidores.validar_arreglo(c)
            if not ok:
                self._marcar_arreglo(aid, "fallido", salida_despues=f"No se aplica: «{c}» ({motivo})")
                return
        ficheros = [f for f in (a.get("ficheros") or []) if str(f).startswith("/")]
        respaldo = {f: f + sufijo for f in ficheros}
        try:
            antes = self._verificar_arreglo(srv, a)
            if ficheros:  # 1) copia de seguridad de cada fichero que se va a tocar
                self._ssh_arreglo(srv, [f"cp -a {shlex.quote(f)} {shlex.quote(b)}" for f, b in respaldo.items()], "cp")
            # 2) aplica los comandos
            res = self._ssh_arreglo(srv, comandos, "c")
            fallo = next((r for r in res if r.get("codigo") not in (0, None)), None)
            salida = "\n".join(f"$ {r['comando']}\n{r['salida']}" for r in res)
            if a.get("recargar"):
                rec = self._ssh_arreglo(srv, [a["recargar"]], "r")[0]
                salida += f"\n$ {rec['comando']}\n{rec['salida']}"
                fallo = fallo or (rec if rec.get("codigo") not in (0, None) else None)
            despues = self._verificar_arreglo(srv, a)
            # 3) ¿quedó bien?
            bien = fallo is None
            if bien and a.get("espera"):
                bien = a["espera"].lower() in (despues or "").lower()
            # 4) si toca el acceso, comprobar que SARA sigue entrando
            aviso_acceso = ""
            if bien and a.get("acceso_critico"):
                try:
                    servidores.probar_conexion(srv)
                except servidores.ErrorConexion as exc:
                    bien, aviso_acceso = False, f"\n[Se perdió el acceso tras el cambio: {exc}]"
            if bien:
                self._marcar_arreglo(aid, "aplicado", salida_antes=antes, salida_despues=salida + "\n\n[verificación]\n" + despues,
                                     respaldo=respaldo)
            else:
                vuelta = self._revertir(srv, a, respaldo)
                self._marcar_arreglo(aid, "fallido", salida_antes=antes,
                                     salida_despues=salida + aviso_acceso + "\n\n[Revertido]\n" + vuelta, respaldo=respaldo)
        except servidores.ErrorConexion as exc:
            self._marcar_arreglo(aid, "fallido", salida_despues=f"No se pudo ejecutar en el servidor: {exc}")

    def _revertir(self, srv: dict, a: dict, respaldo: dict) -> str:
        pasos = [f"cp -a {shlex.quote(b)} {shlex.quote(f)}" for f, b in respaldo.items()]
        if a.get("recargar"):
            pasos.append(a["recargar"])
        if not pasos:
            return "Nada que revertir automáticamente (el arreglo no cambiaba ficheros). Revísalo a mano."
        try:
            res = self._ssh_arreglo(srv, pasos, "rb")
            return "\n".join(f"$ {r['comando']} (código {r['codigo']})" for r in res)
        except servidores.ErrorConexion as exc:
            return f"No se pudo revertir automáticamente: {exc}"

    def descartar_arreglo(self, tid: str, aid: str) -> dict:
        a = self.bd.uno("SELECT * FROM arreglos WHERE id = ? AND tarea_id = ?", (aid, tid))
        if not a:
            raise ErrorValidacion("Ese arreglo no existe")
        if a["estado"] in ("propuesto", "fallido", "manual"):
            self.bd.actualizar("arreglos", aid, {"estado": "descartado"})
        return {"arreglos": self.arreglos(tid)}

    def _marcar_arreglo(self, aid: str, estado: str, **datos) -> None:
        self.bd.actualizar("arreglos", aid, {"estado": estado, "aplicado_en": ahora_iso(), **datos})

    def validar_claves(self) -> dict:
        """Comprueba, con una llamada mínima, que las claves del usuario funcionan (modo público)."""
        disponibles = self.reg.disponibles()
        reales = [m for m in disponibles if m.proveedor != "demo"]
        opts = {**workers.opciones(self, "trabajadora"), "max_tokens": 4}
        resultados, vistos = {}, set()
        for m in reales:
            if m.proveedor in vistos:
                continue
            vistos.add(m.proveedor)
            try:
                self.reg.proveedor(m.proveedor).llamar(m, "ping", {}, opts)
                resultados[m.proveedor] = "ok"
            except ErrorProveedor as e:
                resultados[m.proveedor] = e.tipo
            except Exception:
                resultados[m.proveedor] = "error"
        return {"proveedores": resultados, "modelos_reales": len(reales), "demo": len(disponibles) - len(reales)}

    def entrada_modelos(self, t: dict) -> tuple[str, dict | None]:
        """Texto que reciben los modelos: la pregunta y, si sigue una conversación, los intercambios previos.

        El contexto se construye al ejecutar a partir de las tareas anteriores que aún conservan su
        contenido, así que no se copia texto de una tarea a otra y la retención de cada una se respeta.
        Las comprobaciones automáticas siguen usando solo la pregunta actual.
        """
        conv = t.get("conversacion_id")
        if not conv or conv == t["id"]:
            return t["peticion"], None
        previas = self.bd.todos(
            "SELECT id, peticion, respuesta_final, tipo FROM tareas WHERE (conversacion_id = ? OR id = ?) AND creada_en < ? "
            "AND contenido_eliminado = 0 AND respuesta_final IS NOT NULL "
            "AND estado IN ('completada', 'completada_parcial') ORDER BY creada_en",
            (conv, conv, t["creada_en"]),
        )[-MAX_INTERCAMBIOS_CONTEXTO:]
        if not previas:
            return t["peticion"], None
        bloques = [f"Usuario: {recortar(p['peticion'], 1500)}\n"
                   f"SARA: {recortar(p['respuesta_final'], 16000 if p.get('tipo') == 'auditoria' else 3000)}" for p in previas]
        texto = ("### Conversación previa\n"
                 "Úsala solo para entender la pregunta actual. Puede contener errores: no la des por verificada.\n\n"
                 + "\n\n".join(bloques) + f"\n\n### Pregunta actual\n{t['peticion']}")
        return texto, {"tareas": [p["id"] for p in previas], "intercambios": len(previas), "hash": sha256(texto)}

    def _act(self, tid: str, **datos) -> None:
        datos["actualizada_en"] = ahora_iso()
        self.bd.actualizar("tareas", tid, datos)

    def _fase(self, tid: str, clave: str, estado: str, detalle: str | None = None) -> None:
        with self.bd.lock:
            t = self.bd.uno("SELECT fases FROM tareas WHERE id = ?", (tid,))
            fases = t["fases"] if t and isinstance(t["fases"], list) else []
            for f in fases:
                if f["clave"] == clave:
                    if estado == "en_curso" or (f["inicio"] is None and estado != "pendiente"):
                        f["inicio"] = f["inicio"] or ahora_iso()
                    if estado in ("hecha", "omitida", "fallida"):
                        f["fin"] = ahora_iso()
                    f["estado"] = estado
                    if detalle is not None:
                        f["detalle"] = detalle
            self._act(tid, fases=fases, fase=clave)

    # -- ejecución --------------------------------------------------------------------------
    def lanzar(self, tid: str) -> None:
        """Ejecuta la tarea en segundo plano."""
        hilo = threading.Thread(target=self.ejecutar, args=(tid,), name=f"tarea-{tid}", daemon=True)
        self._hilos.add(hilo)
        hilo.start()

    def ejecutar(self, tid: str) -> dict:
        ficha = None
        if self.cfg["publico"]:
            t0 = self.tarea(tid) or {}
            ficha = USUARIO.set(self._sesiones.get(t0.get("cliente")) or {})
        try:
            return self._ejecutar(tid)
        finally:
            if ficha is not None:
                USUARIO.reset(ficha)

    def _ejecutar(self, tid: str) -> dict:
        with self._sem:
            try:
                recuperaciones = asyncio.run(self._ciclo(tid))
            except Exception as e:  # nunca debe ocurrir, pero la tarea no puede quedarse colgada
                _log.exception("Fallo inesperado en la tarea %s", tid)
                self._fallar(tid, f"Error interno: {type(e).__name__}: {e}")
                recuperaciones = []
        if recuperaciones and self.cfg["aprendizaje"].get("recuperacion_automatica", True):
            for rec in recuperaciones:
                self.ejecutar_recuperacion(rec["id"])
        hilo = threading.current_thread()
        self._hilos.discard(hilo)
        return self.expediente(tid)

    def preguntar(self, peticion: str, **opciones) -> dict:
        """Crea y ejecuta una tarea de forma síncrona (CLI y pruebas)."""
        tarea = self.crear_tarea(peticion, **opciones)
        if tarea.get("duplicada"):
            return self.expediente(tarea["id"])
        return self.ejecutar(tarea["id"])

    def _fallar(self, tid: str, mensaje: str) -> None:
        t = self.tarea(tid) or {}
        fases = t.get("fases") or []
        actual = next((f["clave"] for f in fases if f["estado"] == "en_curso"), t.get("fase") or "recepcion")
        self._fase(tid, actual, "fallida", mensaje)
        self._act(tid, estado="fallida", error=mensaje, terminada_en=ahora_iso(), integridad="parcial")
        self.aud.registrar("sistema", "tarea_fallida", tid, motivo=recortar(mensaje, 300))
        evento(_log, "Tarea fallida", tarea=tid, motivo=mensaje)

    def _juezas_para(self, eleccion: dict | None, sensible: bool) -> tuple[list[str], list[str]]:
        """Orden de juezas para esta tarea (jueza del día, suplente, siguientes) y avisos."""
        if not eleccion:
            return [], []
        orden = (eleccion.get("puntuaciones") or {}).get("orden") or [eleccion.get("jueza_id")]
        avisos, lista = [], []
        for mid in orden:
            m = self.reg.modelos.get(mid)
            if not m or not self.reg.disponibilidad(m)[0] or self.memoria.estado_modelo(mid)["estado"] != "activo":
                continue
            if sensible and not m.privado:
                continue
            lista.append(mid)
        if sensible and lista and lista[0] != eleccion.get("jueza_id"):
            avisos.append(f"Petición sensible: actúa como jueza {self.reg.modelos[lista[0]].nombre}, "
                          "la candidata privada mejor clasificada.")
        elif lista and lista[0] != eleccion.get("jueza_id"):
            avisos.append(f"La jueza del día no está disponible: actúa {self.reg.modelos[lista[0]].nombre}.")
        return lista[:3], avisos

    async def _ciclo(self, tid: str) -> list[dict]:
        t = self.tarea(tid)
        if t is None:
            return []
        cfg_t = self.cfg["tareas"]
        rubrica = self.cfg["rubrica"]
        avisos: list[str] = []
        motivos: list[str] = []
        entrada, contexto = self.entrada_modelos(t)
        self._act(tid, estado="en_curso", contexto=contexto)

        # ---- 2. Preparación ------------------------------------------------------------------
        self._fase(tid, "preparacion", "en_curso", "Seleccionando modelos y jueza")
        sensible = t["sensibilidad"] == "sensible"
        disponibles = {m.id for m in self.reg.disponibles()}
        solicitados = t["modelos_solicitados"] or [m for m in self.reg.modelos if m in disponibles]
        candidatos = []
        for mid in solicitados:
            m = self.reg.modelos.get(mid)
            if m is None:
                avisos.append(f"{mid}: no existe en el catálogo")
                continue
            if mid not in disponibles:
                avisos.append(f"{m.nombre}: {self.reg.disponibilidad(m)[1]}")
                continue
            if sensible and not m.privado:
                avisos.append(f"{m.nombre}: excluido porque la petición es sensible y no es un modelo privado")
                continue
            estado = self.memoria.estado_modelo(mid)["estado"]
            if estado != "activo":
                avisos.append(f"{m.nombre}: no participa ({ESTADOS_MODELO.get(estado, estado)})")
                continue
            candidatos.append(mid)

        if self.cfg["publico"]:
            # Multiusuario: no hay elección diaria global (sería de otro usuario o de la demo).
            # La jueza se elige entre los propios modelos del usuario, rotando por tarea.
            eleccion = None
            juezas = [candidatos[sum(map(ord, tid)) % len(candidatos)]] if candidatos else []
        else:
            if not self.elecciones.vigente():
                self._fase(tid, "preparacion", "en_curso", "Primera petición del periodo: celebrando la elección de la jueza")
            eleccion = await self.elecciones.asegurar()
            juezas, avisos_jueza = self._juezas_para(eleccion, sensible)
            if (not juezas and eleccion and eleccion.get("estado") == "completada" and not sensible
                    and len(candidatos) >= 2 and self.elecciones.reintento_permitido()):
                # p. ej. se cambió el catálogo y la jueza del día ya no existe o está en pausa
                self._fase(tid, "preparacion", "en_curso", "La jueza del periodo ya no está disponible: elección extraordinaria")
                eleccion = await self.elecciones.reelegir_si_hace_falta(
                    lambda e: bool(self._juezas_para(e, sensible)[0]),
                    "La jueza y la suplente del periodo ya no estaban disponibles")
                juezas, avisos_jueza = self._juezas_para(eleccion, sensible)
            avisos += avisos_jueza
        jueza_id = juezas[0] if juezas else None
        if jueza_id and not self.cfg["tareas"].get("jueza_tambien_trabaja"):
            trabajadoras = [m for m in candidatos if m != jueza_id]
        else:
            trabajadoras = list(candidatos)
        conflicto = None
        minimo = int(cfg_t["min_trabajadoras"])
        if jueza_id and jueza_id in candidatos and jueza_id not in trabajadoras and len(trabajadoras) < minimo:
            trabajadoras.append(jueza_id)
            conflicto = jueza_id
            avisos.append("No hay modelos suficientes: la jueza también responde como trabajadora. "
                          "Para confirmar un error en su propia propuesta se exige doble corroboración.")
        elif jueza_id and jueza_id in trabajadoras:
            conflicto = jueza_id
        trabajadoras = trabajadoras[: int(cfg_t["max_trabajadoras"])]
        if len(trabajadoras) < minimo:
            self._act(tid, avisos=avisos)
            self._fallar(tid, f"Hacen falta al menos {minimo} modelos disponibles para trabajar en paralelo "
                              f"y solo hay {len(trabajadoras)}. Revisa config/modelos.json y las claves del archivo .env.")
            return []
        familias = Counter(self.reg.modelos[m].familia for m in trabajadoras if self.reg.modelos[m].familia)
        repetidas = [f for f, n in familias.items() if n > 1]
        if repetidas:
            avisos.append(f"Diversidad reducida: varias trabajadoras son de la misma familia ({', '.join(repetidas)}). "
                          "Pueden compartir errores.")
        if not jueza_id:
            avisos.append("No hay jueza elegida: la respuesta no tendrá supervisión.")
        self._act(tid, trabajadoras=trabajadoras, jueza_id=jueza_id, eleccion_id=(eleccion or {}).get("id"), avisos=avisos)
        nombre_jueza = self.reg.modelos[jueza_id].nombre if jueza_id else "ninguna"
        self._fase(tid, "preparacion", "hecha", f"{len(trabajadoras)} trabajadoras · jueza: {nombre_jueza}")

        if t.get("tipo") == "auditoria":
            try:
                entrada = await self._preparar_auditoria(t, trabajadoras)
            except servidores.ErrorConexion as exc:
                self._act(tid, avisos=avisos)
                self._fallar(tid, str(exc))
                return []

        # ---- 3-4. Distribución y respuestas independientes ---------------------------------------
        self._fase(tid, "distribucion", "hecha", f"Misma petición enviada a {len(trabajadoras)} modelos en paralelo")
        self._fase(tid, "respuestas", "en_curso", "Esperando respuestas independientes")
        t = {**self.tarea(tid), "entrada": entrada}
        propuestas = await workers.generar_propuestas(self, t, trabajadoras, conflicto)
        validas = sorted([p for p in propuestas if p["estado"] == "ok"], key=lambda p: p["etiqueta"])
        for p in propuestas:
            if p["estado"] != "ok":
                motivos.append(f"{p['etiqueta']} no generó una respuesta independiente ({p['estado']}: {p['error']})")
        self._fase(tid, "respuestas", "hecha" if validas else "fallida",
                   f"{len(validas)} de {len(propuestas)} respuestas válidas y congeladas")
        if not validas:
            self._act(tid, motivos_integridad=motivos)
            self._fallar(tid, "Ningún modelo generó una respuesta válida. " + " · ".join(motivos))
            return []
        evid_originales = [{**e, "version": 1} for e in verifiers.comprobar(t["peticion"], validas)]

        # ---- 5. Evaluación entre iguales -----------------------------------------------------------
        if len(validas) >= 2:
            self._fase(tid, "evaluacion", "en_curso", "Evaluación cruzada anónima con rúbrica común")
            ev = await evaluation.evaluar(self, t, validas, [p["modelo_id"] for p in validas])
            for r in ev["agregado"]:
                if r["evaluaciones_validas"] == 0:
                    motivos.append(f"{r['propuesta']} no recibió ninguna evaluación válida")
            for f in ev["fallos"]:
                avisos.append(f"Evaluadora {f['evaluadora']}: {f['motivo']}")
            self._fase(tid, "evaluacion", "hecha",
                       f"{len([f for f in ev['filas'] if not f['abstencion']])} evaluaciones válidas")
        else:
            ev = {"etiquetas_evaluadoras": {}, "filas": [], "agregado": evaluation.agregar(validas, [], rubrica),
                  "desacuerdos": [], "fallos": []}
            motivos.append("No hubo evaluación cruzada: hacen falta al menos dos respuestas válidas")
            self._fase(tid, "evaluacion", "omitida", "Solo hay una respuesta válida")
        self._act(tid, avisos=avisos, motivos_integridad=motivos)
        etiquetas_eval = sorted(ev["etiquetas_evaluadoras"].values())
        resumen_jueza = [{k: v for k, v in r.items() if k != "propuesta_id"} for r in ev["agregado"]]
        desacuerdos = [{"tipo": "desacuerdo_senalado", **d} for d in ev["desacuerdos"]]

        # ---- 6. Supervisión de la jueza --------------------------------------------------------------
        originales = {p["etiqueta"]: p for p in validas}
        actuales = dict(originales)
        decision, jueza_actual, ronda, historial = None, None, 1, []
        max_rondas = int(cfg_t["max_rondas_correccion"])
        if not juezas:
            motivos.append("No hubo supervisión de una jueza")
            self._fase(tid, "supervision", "omitida", "No hay jueza disponible")
        else:
            self._fase(tid, "supervision", "en_curso", f"Revisión de {self.reg.modelos[juezas[0]].nombre}")
            indice = 0
            while indice < len(juezas):
                jueza_actual = juezas[indice]
                presupuesto_ok = costs.gasto_tarea(self.bd, tid) < float(t["presupuesto_usd"])
                if ronda <= max_rondas and not presupuesto_ok:
                    aviso = "Presupuesto de la tarea alcanzado: la jueza no puede pedir más correcciones"
                    if aviso not in avisos:
                        avisos.append(aviso)
                puede = ronda <= max_rondas and presupuesto_ok
                mostradas = []
                for etiqueta, p in sorted(actuales.items()):
                    item = {"etiqueta": etiqueta, "texto": p["texto"], "version": p["version"]}
                    if p["version"] > 1:
                        item["texto_original"] = originales[etiqueta]["texto"]
                    mostradas.append(item)
                evid_actuales = [{**e, "version": actuales[e["propuesta"]]["version"]}
                                 for e in verifiers.comprobar(t["peticion"], list(actuales.values()))]
                decision_r, motivo = await judge.consultar(
                    self, jueza_actual, t, mostradas, resumen_jueza, evid_actuales + desacuerdos,
                    etiquetas_eval, ronda, puede, historial)
                self.bd.insertar("revisiones_jueza", {
                    "id": nuevo_id("rv"), "tarea_id": tid, "jueza_id": jueza_actual, "ronda": ronda,
                    "accion": decision_r["accion"] if decision_r else "fallo",
                    "contenido": decision_r if decision_r else {"motivo": motivo},
                    "valida": int(decision_r is not None), "creada_en": ahora_iso(),
                })
                if decision_r is None:
                    papel = "suplente" if indice else "jueza"
                    avisos.append(f"La {papel} ({self.reg.modelos[jueza_actual].nombre}) no dio una decisión válida: {motivo}")
                    self._comprobar_jueza_fallida(jueza_actual)
                    indice += 1
                    if indice < len(juezas):
                        self._fase(tid, "supervision", "en_curso",
                                   f"Contingencia: revisa la suplente {self.reg.modelos[juezas[indice]].nombre}")
                    continue
                if decision_r["accion"] == "solicitar_correcciones":
                    etiquetas = ", ".join(s["propuesta"] for s in decision_r["solicitudes"])
                    self._fase(tid, "supervision", "en_curso", f"Ronda {ronda}: la jueza pide correcciones a {etiquetas}")
                    nuevas = await asyncio.gather(*(
                        workers.corregir(self, t, actuales[s["propuesta"]], s["peticion"]) for s in decision_r["solicitudes"]
                    ))
                    for s, nueva in zip(decision_r["solicitudes"], nuevas):
                        ok = nueva["estado"] == "ok"
                        historial.append({"ronda": ronda, "propuesta": s["propuesta"], "solicitud": s["peticion"],
                                          "resultado": "nueva versión recibida" if ok else f"sin respuesta ({nueva['estado']})"})
                        if ok:
                            actuales[s["propuesta"]] = nueva
                    ronda += 1
                    continue
                decision = decision_r
                break
            if decision is None:
                motivos.append("Ni la jueza ni la suplente dieron una decisión válida")
                self._fase(tid, "supervision", "fallida", "Sin decisión válida de la jueza")
            else:
                self._fase(tid, "supervision", "hecha",
                           f"Resuelto por {self.reg.modelos[jueza_actual].nombre} en {ronda} ronda(s)")

        # ---- 6 bis. La conclusión frente a las comprobaciones exactas -----------------------------
        # Si la petición pide algo que se puede calcular con exactitud y la conclusión de la jueza no
        # coincide, la jueza la revisa una vez con la comprobación delante. Si sigue sin coincidir, se avisa.
        chk = None
        revision_conclusion = None
        if decision and t.get("tipo") != "auditoria":
            chk = verifiers.verificar_conclusion(t["peticion"], decision["conclusion"])
        if chk and chk["veredicto"] == "incorrecta":
            antes = chk
            if costs.gasto_tarea(self.bd, tid) < float(t["presupuesto_usd"]):
                self._fase(tid, "supervision", "en_curso",
                           "La conclusión no coincide con la comprobación exacta: la jueza la revisa")
                mostradas = []
                for etiqueta, p in sorted(actuales.items()):
                    item = {"etiqueta": etiqueta, "texto": p["texto"], "version": p["version"]}
                    if p["version"] > 1:
                        item["texto_original"] = originales[etiqueta]["texto"]
                    mostradas.append(item)
                evid = [{**e, "version": actuales[e["propuesta"]]["version"]}
                        for e in verifiers.comprobar(t["peticion"], list(actuales.values()))]
                aviso_conclusion = {"tipo": "comprobacion_conclusion", "propuesta": "conclusión de la jueza",
                                    "veredicto": "incorrecta", "detalle": chk["detalle"],
                                    "resultado_correcto": chk["resultado_correcto"]}
                nota = {"ronda": ronda, "propuesta": "conclusión de la jueza",
                        "solicitud": "Revisa la conclusión: no coincide con la comprobación exacta.",
                        "resultado": chk["detalle"]}
                decision_r, motivo = await judge.consultar(
                    self, jueza_actual, t, mostradas, resumen_jueza, evid + desacuerdos + [aviso_conclusion],
                    etiquetas_eval, ronda, False, historial + [nota])
                self.bd.insertar("revisiones_jueza", {
                    "id": nuevo_id("rv"), "tarea_id": tid, "jueza_id": jueza_actual, "ronda": ronda,
                    "accion": "revisar_conclusion" if decision_r else "fallo",
                    "contenido": decision_r if decision_r else {"motivo": motivo},
                    "valida": int(decision_r is not None), "creada_en": ahora_iso(),
                })
                if decision_r is not None:
                    decision = decision_r
                    chk = verifiers.verificar_conclusion(t["peticion"], decision["conclusion"])
                self._fase(tid, "supervision", "hecha",
                           f"Resuelto por {self.reg.modelos[jueza_actual].nombre}; conclusión revisada "
                           f"con la comprobación exacta")
                revision_conclusion = {"antes": antes, "despues": chk}
            else:
                avisos.append("Presupuesto de la tarea alcanzado: la jueza no pudo revisar su conclusión.")
            if chk and chk["veredicto"] == "incorrecta":
                avisos.append("La respuesta final no coincide con la comprobación exacta: " + chk["detalle"])

        # ---- 7. Consolidación ------------------------------------------------------------------------
        self._fase(tid, "consolidacion", "en_curso")
        trazabilidad = {
            "propuestas": {e: {"modelo_id": p["modelo_id"], "propuesta_id": p["id"], "version_final": actuales[e]["version"],
                               "propuesta_final_id": actuales[e]["id"]} for e, p in originales.items()},
            "evaluadoras": {etq: mid for mid, etq in ev["etiquetas_evaluadoras"].items()},
            "jueza": jueza_actual if decision else None,
            "eleccion_id": (eleccion or {}).get("id"),
            "version_rubrica": rubrica["version"],
            "version_reglas_eleccion": self.cfg["eleccion"]["version_reglas"],
            "rondas_correccion": len({h["ronda"] for h in historial}),
            "historial_correcciones": historial,
            "comprobaciones_deterministas": evid_originales,
            "comprobacion_conclusion": chk,
            "revision_conclusion": revision_conclusion,
        }
        if decision:
            resolucion = {**decision, "modo": "jueza", "trazabilidad": trazabilidad}
            confianza, ajuste = self.calibrar_confianza(decision["confianza"], chk, list(originales.values()))
            if ajuste:
                resolucion["confianza"] = confianza
                resolucion["justificacion_confianza"] = (
                    f"{decision.get('justificacion_confianza') or ''} {ajuste['motivo']}".strip())
                resolucion["ajuste_confianza"] = ajuste
            for f in ev["filas"]:
                q = decision["calidad_evaluadoras"].get(f["etiqueta_evaluadora"])
                if q is not None:
                    self.bd.actualizar("evaluaciones", f["id"], {"calidad_jueza": q})
        else:
            notas = {r["propuesta"]: r["puntuacion_media"] for r in ev["agregado"]}
            mejor = max(actuales, key=lambda e: (notas.get(e) is not None, notas.get(e) or 0))
            confianza = 0.3
            resolucion = {
                "accion": "sin_jueza", "modo": "sin_supervision",
                "conclusion": actuales[mejor]["texto"],
                "aportaciones_aceptadas": [{"propuesta": mejor, "elemento": "Respuesta completa",
                                            "motivo": "Mejor puntuación en la evaluación entre iguales (sin revisión de jueza)"}],
                "correcciones": [], "errores_confirmados": [],
                "desacuerdos_pendientes": [{"tema": d["tema"], "detalle": str(d.get("posturas") or "")} for d in ev["desacuerdos"]],
                "confianza": confianza,
                "justificacion_confianza": "Sin supervisión de la jueza: es la propuesta mejor valorada, no una respuesta consolidada.",
                "calidad_evaluadoras": {}, "trazabilidad": trazabilidad,
            }
        integridad = "completa" if not motivos else "parcial"
        if integridad == "parcial":
            avisos.append("No es una evaluación multiagente completa: revisa los motivos de integridad.")
        if resolucion.get("desacuerdos_pendientes") and not t["alto_impacto"]:
            avisos.append("Quedan desacuerdos sin resolver: si la decisión es importante, conviene una revisión humana.")
        self._fase(tid, "consolidacion", "hecha", f"Confianza {judge.etiqueta_confianza(confianza)} ({confianza:.0%})")

        # ---- 8. Entrega y aprendizaje -------------------------------------------------------------
        self._fase(tid, "entrega", "en_curso")
        casos = self.aprendizaje.registrar_errores(t, originales, ev["filas"], evid_originales, decision, jueza_actual)
        estado = "pendiente_revision_humana" if t["alto_impacto"] else ("completada" if integridad == "completa" else "completada_parcial")
        self._act(tid, estado=estado, respuesta_final=resolucion["conclusion"], confianza=confianza,
                  confianza_etiqueta=judge.etiqueta_confianza(confianza), resolucion=resolucion, integridad=integridad,
                  motivos_integridad=motivos, avisos=avisos, terminada_en=ahora_iso())
        recuperaciones = []
        for mid in sorted({p["modelo_id"] for p in validas}):
            rec = self.aprendizaje.comprobar_consecutivos(mid)
            if rec:
                recuperaciones.append(rec)
        confirmados = [c for c in casos if c["estado"] == "confirmado"]
        detalle = f"{len(confirmados)} error(es) confirmado(s)"
        if recuperaciones:
            detalle += f" · {len(recuperaciones)} modelo(s) pasan a recuperación"
        self._fase(tid, "entrega", "hecha", detalle)
        self.aud.registrar("sistema", "tarea_completada", tid, estado=estado, integridad=integridad,
                           jueza=jueza_actual if decision else None, errores_confirmados=len(confirmados),
                           coste_usd=round(costs.gasto_tarea(self.bd, tid), 6))
        evento(_log, "Tarea completada", tarea=tid, estado=estado, integridad=integridad)
        return recuperaciones

    @staticmethod
    def calibrar_confianza(confianza: float, chk: dict | None, propuestas: list[dict]) -> tuple[float, dict | None]:
        """Ajusta la confianza de la jueza con lo que se puede medir.

        - Si una comprobación exacta confirma la conclusión, la confianza sube al menos a 0,95.
        - Si la contradice, baja como mucho a 0,3.
        - Si no hay comprobación y las respuestas independientes declaran resultados distintos, la
          confianza no puede pasar de 0,5 + 0,4 × (parte que coincide): 2 de 3 → 0,77; 1 de 3 → 0,63."""
        def ajuste(final: float, motivo: str) -> tuple[float, dict]:
            return final, {"original": confianza, "final": final, "motivo": motivo}

        if chk and chk["veredicto"] == "correcta":
            return ajuste(0.95, "La conclusión coincide con la comprobación exacta.") if confianza < 0.95 else (confianza, None)
        if chk and chk["veredicto"] == "incorrecta":
            return ajuste(0.3, "La conclusión no coincide con la comprobación exacta.") if confianza > 0.3 else (confianza, None)
        ac = verifiers.acuerdo([p.get("texto") or "" for p in propuestas])
        if ac and ac[0] < ac[1]:
            tope = round(0.5 + 0.4 * ac[0] / ac[1], 2)
            if confianza > tope:
                return ajuste(tope, f"Solo {ac[0]} de {ac[1]} respuestas independientes dan el mismo resultado.")
        return confianza, None

    def _comprobar_jueza_fallida(self, jueza_id: str) -> None:
        """Si la jueza falla dos veces en el periodo, se convoca una elección extraordinaria."""
        eleccion = self.elecciones.vigente()
        if not eleccion or eleccion["jueza_id"] != jueza_id:
            return
        fallos = int(self.bd.escalar(
            "SELECT COUNT(*) FROM revisiones_jueza WHERE jueza_id = ? AND valida = 0 AND creada_en >= ?",
            (jueza_id, eleccion["creada_en"]),
        ) or 0)
        if fallos >= 2:
            self.aud.registrar("sistema", "jueza_fuera_de_servicio", eleccion["id"], jueza=jueza_id, fallos=fallos)
            self.convocar_eleccion("Jueza fuera de servicio (fallos repetidos)", actor="sistema", excluir=(jueza_id,))

    # ======================================================================================
    # Consultas para la API
    # ======================================================================================
    def nombre(self, modelo_id: str | None) -> str | None:
        if not modelo_id:
            return None
        m = self.reg.modelos.get(modelo_id)
        return m.nombre if m else modelo_id

    def listar_tareas(self, limite: int = 50, cliente: str | None = None) -> list[dict]:
        cols = ("SELECT id, creada_en, terminada_en, peticion, estado, fase, integridad, confianza, confianza_etiqueta, "
                "coste_usd, sensibilidad, alto_impacto, jueza_id, contenido_eliminado, conversacion_id, tipo, objetivo "
                "FROM tareas ")
        if cliente:
            filas = self.bd.todos(cols + "WHERE cliente = ? ORDER BY creada_en DESC LIMIT ?", (cliente, limite))
        else:
            filas = self.bd.todos(cols + "ORDER BY creada_en DESC LIMIT ?", (limite,))
        for f in filas:
            f["peticion"] = recortar(f["peticion"], 160)
            f["coste_usd"] = round(f["coste_usd"] or 0, 8)
            f["jueza"] = self.nombre(f.pop("jueza_id"))
            f["conversacion_id"] = f["conversacion_id"] or f["id"]
        return filas

    def expediente(self, tid: str) -> dict | None:
        t = self.tarea(tid)
        if t is None:
            return None
        terminada = t["estado"] in ESTADOS_FINALES
        propuestas = self.bd.todos(
            "SELECT p.*, l.latencia_ms, l.coste_usd, l.tokens_entrada, l.tokens_salida, l.modelo_reportado "
            "FROM propuestas p LEFT JOIN llamadas l ON l.id = p.llamada_id WHERE p.tarea_id = ? "
            "ORDER BY p.etiqueta, p.version",
            (tid,),
        )
        evaluaciones = self.bd.todos("SELECT * FROM evaluaciones WHERE tarea_id = ? ORDER BY etiqueta_evaluadora", (tid,))
        mapa_prop = {p["id"]: p["etiqueta"] for p in propuestas}
        for e in evaluaciones:
            e["propuesta"] = mapa_prop.get(e["propuesta_id"])
            e["evaluadora"] = self.nombre(e["evaluadora_id"]) if terminada else None
            if not terminada:
                e.pop("evaluadora_id", None)
        for p in propuestas:
            p["modelo"] = self.nombre(p["modelo_id"]) if terminada else None
            if not terminada:
                p.pop("modelo_id", None)
        revisiones = self.bd.todos("SELECT * FROM revisiones_jueza WHERE tarea_id = ? ORDER BY creada_en", (tid,))
        for r in revisiones:
            r["jueza"] = self.nombre(r["jueza_id"])
        errores = self.bd.todos("SELECT * FROM casos_error WHERE tarea_id = ? ORDER BY creado_en", (tid,))
        for c in errores:
            c["modelo"] = self.nombre(c["modelo_id"])
            c["propuesta"] = mapa_prop.get(c["propuesta_id"])
        llamadas = self.bd.todos(
            "SELECT rol, COUNT(*) AS n, SUM(CASE WHEN estado = 'ok' THEN 1 ELSE 0 END) AS ok, "
            "COALESCE(SUM(coste_usd), 0) AS coste, AVG(latencia_ms) AS latencia FROM llamadas WHERE tarea_id = ? GROUP BY rol",
            (tid,),
        )
        t["jueza"] = self.nombre(t["jueza_id"])
        t["coste_usd"] = round(t["coste_usd"] or 0, 8)
        t["trabajadoras_nombres"] = [self.nombre(m) for m in (t.get("trabajadoras") or [])] if terminada else []
        extra = {}
        if t.get("tipo") == "agente":
            t["trabajadoras_nombres"] = [self.nombre(m) for m in (t.get("trabajadoras") or [])]
            extra["agente"] = {"pasos": self.agente.pasos_publicos(tid), "config": t.get("agente") or {},
                               "trabajando": self.agente.activo(tid)}
        return {
            **extra,
            "tarea": t,
            "terminada": terminada,
            "propuestas": propuestas,
            "evaluaciones": evaluaciones,
            "revisiones": revisiones,
            "errores": errores,
            "llamadas": llamadas,
            "coste_usd": round(costs.gasto_tarea(self.bd, tid), 6),
        }

    def revision_humana(self, tid: str, decision: str, nota: str, actor: str = "humano") -> dict:
        t = self.tarea(tid)
        if t is None:
            raise KeyError(tid)
        if decision not in ("aprobar", "rechazar"):
            raise ErrorValidacion("La decisión debe ser 'aprobar' o 'rechazar'")
        if t["estado"] not in ESTADOS_FINALES or t["estado"] == "fallida":
            raise ErrorValidacion("Solo se pueden revisar tareas terminadas")
        registro = {"decision": decision, "nota": (nota or "")[:2000], "actor": actor, "ts": ahora_iso()}
        estado = "rechazada_por_humano" if decision == "rechazar" else (
            "completada" if t["integridad"] == "completa" else "completada_parcial")
        self._act(tid, revision_humana=registro, estado=estado)
        self.aud.registrar(actor, f"revision_humana_{decision}", tid)
        return self.tarea(tid)

    # ======================================================================================
    # Modelos, elecciones y recuperación
    # ======================================================================================
    def modelos(self) -> list[dict]:
        salida = []
        demo = self.reg.modo_demo_activo()
        for m in self.reg.modelos.values():
            disponible, motivo = self.reg.disponibilidad(m)
            estado = self.memoria.estado_modelo(m.id)
            salida.append({
                **m.publico(), "disponible": disponible, "motivo_disponibilidad": motivo,
                "es_demo": self.reg.es_demo(m.id), "estado": estado["estado"], "estado_nota": estado.get("nota"),
                "perfil": self.memoria.perfil(m.id) if (disponible or not self.reg.es_demo(m.id) or demo) else None,
            })
        return salida

    def fijar_estado_modelo(self, modelo_id: str, estado: str, actor: str = "admin") -> dict:
        if modelo_id not in self.reg.modelos:
            raise KeyError(modelo_id)
        if estado not in ("activo", "deshabilitado"):
            raise ErrorValidacion("Estado permitido: 'activo' o 'deshabilitado'")
        anterior = self.memoria.estado_modelo(modelo_id)["estado"]
        self.memoria.fijar_estado(modelo_id, estado, f"Cambio manual ({actor})", reincorporado=(estado == "activo"))
        if estado == "activo":
            # Decisión humana: se cierran las recuperaciones que tuviera abiertas.
            for r in self.bd.todos(
                "SELECT id FROM recuperaciones WHERE modelo_id = ? AND estado IN ('pendiente', 'no_superada_reintentable')",
                (modelo_id,),
            ):
                self.bd.actualizar("recuperaciones", r["id"], {"estado": "anulada", "cerrada_en": ahora_iso(),
                                                               "nota": f"Anulada: reactivado manualmente ({actor})"})
                self.aud.registrar(actor, "recuperacion_anulada", r["id"], modelo=modelo_id)
        self.aud.registrar(actor, "estado_modelo", modelo_id, anterior=anterior, nuevo=estado)
        return self.memoria.estado_modelo(modelo_id)

    def convocar_eleccion(self, motivo: str, actor: str = "admin", excluir: tuple = (), en_segundo_plano: bool = True):
        self.aud.registrar(actor, "eleccion_convocada", None, motivo=motivo, excluir=list(excluir))

        def correr():
            try:
                return asyncio.run(self.elecciones.celebrar("extraordinaria", motivo, excluir))
            except Exception:
                _log.exception("Fallo en la elección extraordinaria")
                return None

        if en_segundo_plano:
            threading.Thread(target=correr, name="eleccion", daemon=True).start()
            return None
        return correr()

    def ejecutar_recuperacion(self, recuperacion_id: str) -> dict | None:
        with self._lock_recuperacion:
            try:
                return asyncio.run(self.aprendizaje.ejecutar(recuperacion_id))
            except Exception:
                _log.exception("Fallo en la recuperación %s", recuperacion_id)
                return None

    def lanzar_recuperacion(self, modelo_id: str, actor: str = "admin") -> dict:
        pendiente = self.bd.uno(
            "SELECT * FROM recuperaciones WHERE modelo_id = ? AND estado IN ('pendiente', 'no_superada_reintentable') "
            "ORDER BY creada_en DESC LIMIT 1", (modelo_id,))
        if not pendiente:
            raise ErrorValidacion("Ese modelo no tiene ninguna recuperación pendiente")
        self.aud.registrar(actor, "recuperacion_lanzada", pendiente["id"], modelo=modelo_id)
        threading.Thread(target=self.ejecutar_recuperacion, args=(pendiente["id"],), daemon=True).start()
        return pendiente

    def aprendizaje_resumen(self) -> dict:
        errores = self.bd.todos("SELECT * FROM casos_error ORDER BY creado_en DESC LIMIT 200")
        for c in errores:
            c["modelo"] = self.nombre(c["modelo_id"])
        recs = self.bd.todos("SELECT * FROM recuperaciones ORDER BY creada_en DESC LIMIT 100")
        for r in recs:
            r["modelo"] = self.nombre(r["modelo_id"])
            r["jueza"] = self.nombre(r["jueza_id"])
            r["pruebas"] = self.bd.todos("SELECT * FROM pruebas_recuperacion WHERE recuperacion_id = ? ORDER BY numero", (r["id"],))
        lecciones = self.bd.todos("SELECT * FROM lecciones ORDER BY creada_en DESC LIMIT 200")
        for l in lecciones:
            l["modelo"] = self.nombre(l["modelo_id"])
        return {"errores": errores, "recuperaciones": recs, "lecciones": lecciones,
                "regla": f"{self.cfg['aprendizaje']['errores_consecutivos']} errores confirmados seguidos → recuperación"}

    def elecciones_resumen(self, limite: int = 30) -> dict:
        filas = self.bd.todos("SELECT * FROM elecciones ORDER BY creada_en DESC LIMIT ?", (limite,))
        for e in filas:
            e["jueza"] = self.nombre(e["jueza_id"])
            e["suplente"] = self.nombre(e["suplente_id"])
            e["votos"] = self.bd.todos("SELECT * FROM votos WHERE eleccion_id = ? ORDER BY creada_en", (e["id"],))
            for v in e["votos"]:
                v["votante"] = self.nombre(v["votante_id"])
                v["ranking_nombres"] = [self.nombre(m) for m in (v.get("ranking") or [])]
            e["nombres"] = {m: self.nombre(m) for m in (e.get("candidatas") or [])}
        vigente = self.elecciones.vigente()
        return {
            "periodo_actual": self.elecciones.periodo_actual(),
            "vigente": {"id": vigente["id"], "jueza_id": vigente["jueza_id"], "jueza": self.nombre(vigente["jueza_id"]),
                        "suplente": self.nombre(vigente["suplente_id"]), "periodo": vigente["periodo"]} if vigente else None,
            "reglas": self.elecciones.reglas(),
            "elecciones": filas,
        }

    # ======================================================================================
    # Tareas periódicas
    # ======================================================================================
    def mantenimiento(self) -> dict:
        """Elección del periodo si falta, retención y recuperaciones pendientes."""
        resultado = {"purgadas": self.memoria.purgar_expirados(), "eleccion": None, "recuperaciones": 0}
        if self.reg.disponibles() and not self.elecciones.intentada():
            try:
                e = asyncio.run(self.elecciones.asegurar())
                resultado["eleccion"] = e["id"] if e else None
            except Exception:
                _log.exception("Fallo al celebrar la elección del periodo")
        if self.cfg["aprendizaje"].get("recuperacion_automatica", True):
            for rec in self.aprendizaje.pendientes():
                self.ejecutar_recuperacion(rec["id"])
                resultado["recuperaciones"] += 1
        return resultado

    def iniciar_planificador(self, intervalo_s: int = 60) -> threading.Thread:
        def bucle():
            import time as _t

            ultima_completa = 0.0
            while True:
                try:
                    # Solo la elección programada del periodo: si falla, se reintenta al llegar
                    # una petición (o a mano), para no gastar la cuota de los proveedores en vacío.
                    if not self.elecciones.intentada() and self.reg.disponibles():
                        asyncio.run(self.elecciones.asegurar())
                    if _t.time() - ultima_completa > 3600:
                        self.mantenimiento()
                        ultima_completa = _t.time()
                except Exception:
                    _log.exception("Fallo en el planificador")
                _t.sleep(intervalo_s)

        hilo = threading.Thread(target=bucle, name="planificador", daemon=True)
        hilo.start()
        return hilo
