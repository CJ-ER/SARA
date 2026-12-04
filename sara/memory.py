"""MEMORY: historial, perfiles de rendimiento, estado de los modelos y retención.

La memoria separa tres cosas (apartado 5.2):
- los datos de cada tarea (se borran o anonimizan al expirar su retención);
- las estadísticas de los modelos (se conservan, sin contenido de usuario);
- las correcciones reutilizables (lecciones), que nunca salen de tareas sensibles.
"""

from __future__ import annotations

from datetime import timedelta

from .db import BD
from .util import TOMBSTONE, ahora_iso, ahora_utc, pearson


class Memoria:
    def __init__(self, bd: BD, cfg):
        self.bd = bd
        self.cfg = cfg

    # -- estado de los modelos ----------------------------------------------------
    def estado_modelo(self, modelo_id: str) -> dict:
        fila = self.bd.uno("SELECT * FROM modelos_estado WHERE modelo_id = ?", (modelo_id,))
        return fila or {"modelo_id": modelo_id, "estado": "activo", "desde": None, "reincorporado_en": None, "nota": None}

    def fijar_estado(self, modelo_id: str, estado: str, nota: str | None = None, reincorporado: bool = False) -> None:
        actual = self.estado_modelo(modelo_id)
        datos = {
            "modelo_id": modelo_id,
            "estado": estado,
            "desde": ahora_iso(),
            "reincorporado_en": ahora_iso() if reincorporado else actual.get("reincorporado_en"),
            "nota": nota,
        }
        self.bd.ejecutar(
            "INSERT INTO modelos_estado(modelo_id, estado, desde, reincorporado_en, nota) VALUES (?,?,?,?,?) "
            "ON CONFLICT(modelo_id) DO UPDATE SET estado=excluded.estado, desde=excluded.desde, "
            "reincorporado_en=excluded.reincorporado_en, nota=excluded.nota",
            (datos["modelo_id"], datos["estado"], datos["desde"], datos["reincorporado_en"], datos["nota"]),
        )

    def lecciones_activas(self, modelo_id: str, limite: int | None = None) -> list[dict]:
        limite = limite or int(self.cfg["aprendizaje"]["max_lecciones_contexto"])
        return self.bd.todos(
            "SELECT * FROM lecciones WHERE modelo_id = ? AND activa = 1 ORDER BY creada_en DESC LIMIT ?",
            (modelo_id, limite),
        )

    # -- métricas como evaluadora (para la elección) -------------------------------
    def metricas_evaluadora(self, modelo_id: str, ventana_dias: int | None = None) -> dict:
        ventana_dias = ventana_dias or int(self.cfg["eleccion"]["ventana_dias"])
        desde = (ahora_utc() - timedelta(days=ventana_dias)).isoformat()
        evals = self.bd.todos(
            "SELECT e.*, (SELECT COUNT(*) FROM casos_error c WHERE c.propuesta_id = e.propuesta_id "
            "AND c.estado = 'confirmado') AS confirmados, "
            "(SELECT t.estado FROM tareas t WHERE t.id = e.tarea_id) AS estado_tarea "
            "FROM evaluaciones e WHERE e.evaluadora_id = ? AND e.creada_en >= ? AND e.abstencion = 0",
            (modelo_id, desde),
        )
        evals = [e for e in evals if e["estado_tarea"] not in (None, "recibida", "en_curso")]
        n = len(evals)
        con_error = [e for e in evals if e["confirmados"]]
        senaladas = [e for e in evals if e["senala_error"]]
        deteccion = sum(1 for e in con_error if e["senala_error"]) / len(con_error) if con_error else None
        precision = sum(1 for e in senaladas if e["confirmados"]) / len(senaladas) if senaladas else None
        falsos_positivos = sum(1 for e in senaladas if not e["confirmados"])
        calidades = [e["calidad_jueza"] for e in evals if e["calidad_jueza"] is not None]
        justificacion = (sum(calidades) / len(calidades)) / 10 if calidades else None

        # Consistencia: distancia a la media de las demás evaluadoras en la misma propuesta.
        desviaciones = []
        for e in evals:
            otras = self.bd.todos(
                "SELECT puntuacion_total FROM evaluaciones WHERE propuesta_id = ? AND evaluadora_id != ? "
                "AND abstencion = 0 AND puntuacion_total IS NOT NULL",
                (e["propuesta_id"], modelo_id),
            )
            if otras and e["puntuacion_total"] is not None:
                media = sum(o["puntuacion_total"] for o in otras) / len(otras)
                desviaciones.append(abs(e["puntuacion_total"] - media))
        consistencia = 1 - (sum(desviaciones) / len(desviaciones)) / 10 if desviaciones else None

        # Imparcialidad: ¿puntúa mejor lo que se parece a lo suyo o lo de su mismo origen?
        pares = [(e["similitud_con_propia"], e["puntuacion_total"]) for e in evals
                 if e["similitud_con_propia"] is not None and e["puntuacion_total"] is not None]
        corr = pearson([p[0] for p in pares], [p[1] for p in pares]) if len(pares) >= 5 else None
        mismo = [e["puntuacion_total"] for e in evals if e["mismo_origen"] == 1 and e["puntuacion_total"] is not None]
        otro = [e["puntuacion_total"] for e in evals if e["mismo_origen"] == 0 and e["puntuacion_total"] is not None]
        sesgo_origen = None
        if len(mismo) >= 3 and len(otro) >= 3:
            sesgo_origen = (sum(mismo) / len(mismo) - sum(otro) / len(otro)) / 10
        imparcialidad = 1.0 - 0.5 * max(0.0, corr or 0.0) - 0.5 * max(0.0, sesgo_origen or 0.0)

        return {
            "casos": n,
            "ventana_dias": ventana_dias,
            "deteccion": deteccion,
            "precision": precision,
            "falsos_positivos": falsos_positivos,
            "justificacion": justificacion,
            "consistencia": consistencia,
            "imparcialidad": round(imparcialidad, 4),
            "correlacion_autosimilitud": corr,
            "sesgo_mismo_origen": sesgo_origen,
        }

    # -- historial de jueza -----------------------------------------------------------
    def mandatos(self, modelo_id: str) -> int:
        return int(self.bd.escalar("SELECT COUNT(*) FROM elecciones WHERE jueza_id = ?", (modelo_id,)) or 0)

    def mandatos_consecutivos(self, modelo_id: str, periodo_actual: str) -> int:
        filas = self.bd.todos(
            "SELECT periodo, jueza_id FROM elecciones WHERE periodo < ? AND estado = 'completada' "
            "ORDER BY periodo DESC, creada_en DESC",
            (periodo_actual,),
        )
        vistos, cuenta = set(), 0
        for f in filas:
            if f["periodo"] in vistos:
                continue  # la última elección de cada periodo es la que cuenta
            vistos.add(f["periodo"])
            if f["jueza_id"] != modelo_id:
                break
            cuenta += 1
        return cuenta

    # -- perfil completo ---------------------------------------------------------------
    def perfil(self, modelo_id: str) -> dict:
        trab = self.bd.uno(
            "SELECT COUNT(*) AS propuestas, SUM(CASE WHEN estado = 'ok' THEN 1 ELSE 0 END) AS validas "
            "FROM propuestas WHERE modelo_id = ? AND version = 1",
            (modelo_id,),
        ) or {}
        errores = int(self.bd.escalar(
            "SELECT COUNT(DISTINCT propuesta_id) FROM casos_error WHERE modelo_id = ? AND estado = 'confirmado'",
            (modelo_id,),
        ) or 0)
        nota = self.bd.escalar(
            "SELECT AVG(e.puntuacion_total) FROM evaluaciones e JOIN propuestas p ON p.id = e.propuesta_id "
            "WHERE p.modelo_id = ? AND e.abstencion = 0",
            (modelo_id,),
        )
        llamadas = self.bd.uno(
            "SELECT COUNT(*) AS n, AVG(latencia_ms) AS latencia, SUM(coste_usd) AS coste, "
            "SUM(CASE WHEN estado != 'ok' THEN 1 ELSE 0 END) AS fallos FROM llamadas WHERE modelo_id = ?",
            (modelo_id,),
        ) or {}
        jueza = self.bd.uno(
            "SELECT COUNT(*) AS tareas, SUM(CASE WHEN accion = 'resolver' AND valida = 1 THEN 1 ELSE 0 END) AS resueltas, "
            "SUM(CASE WHEN accion = 'solicitar_correcciones' THEN 1 ELSE 0 END) AS correcciones, "
            "SUM(CASE WHEN valida = 0 THEN 1 ELSE 0 END) AS invalidas "
            "FROM revisiones_jueza WHERE jueza_id = ?",
            (modelo_id,),
        ) or {}
        apelados = int(self.bd.escalar(
            "SELECT COUNT(*) FROM casos_error WHERE confirmado_por = ? AND estado = 'descartado'", (modelo_id,)
        ) or 0)
        validas = int(trab.get("validas") or 0)
        return {
            "como_trabajadora": {
                "propuestas": int(trab.get("propuestas") or 0),
                "validas": validas,
                "errores_confirmados": errores,
                "tasa_error": round(errores / validas, 3) if validas else None,
                "nota_media_recibida": round(nota, 2) if nota is not None else None,
            },
            "como_evaluadora": self.metricas_evaluadora(modelo_id),
            "como_jueza": {
                "mandatos": self.mandatos(modelo_id),
                "decisiones": int(jueza.get("tareas") or 0),
                "resoluciones": int(jueza.get("resueltas") or 0),
                "rondas_de_correccion": int(jueza.get("correcciones") or 0),
                "respuestas_invalidas": int(jueza.get("invalidas") or 0),
                "errores_confirmados_luego_descartados": apelados,
            },
            "tecnico": {
                "llamadas": int(llamadas.get("n") or 0),
                "fallos": int(llamadas.get("fallos") or 0),
                "latencia_media_ms": round(llamadas["latencia"]) if llamadas.get("latencia") else None,
                "coste_total_usd": round(llamadas.get("coste") or 0, 6),
            },
            "lecciones_activas": int(self.bd.escalar(
                "SELECT COUNT(*) FROM lecciones WHERE modelo_id = ? AND activa = 1", (modelo_id,)
            ) or 0),
        }

    # -- retención -------------------------------------------------------------------------
    def purgar_expirados(self) -> int:
        """Anonimiza el contenido de las tareas cuya retención ha vencido. Conserva las métricas."""
        ahora = ahora_iso()
        tareas = self.bd.todos(
            "SELECT id FROM tareas WHERE contenido_eliminado = 0 AND expira_en IS NOT NULL AND expira_en <= ? "
            "AND estado NOT IN ('recibida', 'en_curso')",
            (ahora,),
        )
        for t in tareas:
            tid = t["id"]
            with self.bd.transaccion():
                self.bd.ejecutar(
                    "UPDATE tareas SET peticion = ?, respuesta_final = ?, resolucion = NULL, contenido_eliminado = 1, "
                    "actualizada_en = ? WHERE id = ?",
                    (TOMBSTONE, TOMBSTONE, ahora, tid),
                )
                self.bd.ejecutar("UPDATE propuestas SET texto = ? WHERE tarea_id = ? AND texto IS NOT ?", (TOMBSTONE, tid, TOMBSTONE))
                self.bd.ejecutar("UPDATE llamadas SET texto = ? WHERE tarea_id = ? AND texto IS NOT ?", (TOMBSTONE, tid, TOMBSTONE))
                self.bd.ejecutar("UPDATE evidencias_servidor SET salida = ? WHERE tarea_id = ? AND salida IS NOT ?", (TOMBSTONE, tid, TOMBSTONE))
                self.bd.ejecutar("UPDATE arreglos SET salida_antes = ?, salida_despues = ? WHERE tarea_id = ? AND salida_despues IS NOT ?",
                                 (TOMBSTONE, TOMBSTONE, tid, TOMBSTONE))
                self.bd.ejecutar(
                    "UPDATE evaluaciones SET justificacion = ?, errores_senalados = '[]' WHERE tarea_id = ? AND justificacion IS NOT ?",
                    (TOMBSTONE, tid, TOMBSTONE),
                )
                self.bd.ejecutar("UPDATE revisiones_jueza SET contenido = ? WHERE tarea_id = ? AND contenido IS NOT ?", (TOMBSTONE, tid, TOMBSTONE))
                self.bd.ejecutar(
                    "UPDATE casos_error SET descripcion = ?, evidencia = ? WHERE tarea_id = ?", (TOMBSTONE, TOMBSTONE, tid)
                )
        return len(tareas)
