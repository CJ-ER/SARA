"""Observabilidad: métricas, formato Prometheus y alertas sencillas."""

from __future__ import annotations

import threading
import time
from collections import Counter, deque

from . import costs


class Metricas:
    def __init__(self):
        self._lock = threading.Lock()
        self.inicio = time.time()
        self.llamadas = Counter()  # (proveedor, estado)
        self.recientes: dict[str, deque] = {}  # proveedor -> últimos estados
        self.http = Counter()  # código HTTP de la API de SARA

    def registrar_llamada(self, resp) -> None:
        with self._lock:
            self.llamadas[(resp.proveedor, resp.estado)] += 1
            self.recientes.setdefault(resp.proveedor, deque(maxlen=30)).append(resp.estado)

    def registrar_http(self, codigo: int) -> None:
        with self._lock:
            self.http[codigo] += 1

    def alertas(self, sistema) -> list[dict]:
        alertas = []
        with self._lock:
            for prov, estados in self.recientes.items():
                if len(estados) >= 5:
                    fallos = sum(1 for e in estados if e != "ok")
                    if fallos / len(estados) > 0.5:
                        alertas.append({"nivel": "aviso", "tipo": "proveedor",
                                        "mensaje": f"El proveedor '{prov}' falla en {fallos} de sus últimas {len(estados)} llamadas"})
        r = costs.resumen(sistema.bd, sistema.cfg)
        if r["uso_presupuesto_diario"] is not None and r["uso_presupuesto_diario"] >= 0.8:
            alertas.append({"nivel": "aviso", "tipo": "coste",
                            "mensaje": f"Gasto de hoy al {r['uso_presupuesto_diario']:.0%} del presupuesto diario"})
        if not sistema.elecciones.vigente():
            alertas.append({"nivel": "info", "tipo": "jueza", "mensaje": "Todavía no hay jueza elegida para el periodo actual"})
        bloqueados = sistema.bd.todos("SELECT modelo_id FROM modelos_estado WHERE estado = 'requiere_revision_humana'")
        for b in bloqueados:
            alertas.append({"nivel": "aviso", "tipo": "aprendizaje",
                            "mensaje": f"{b['modelo_id']} agotó sus intentos de recuperación y espera revisión humana"})
        return alertas

    def resumen(self, sistema) -> dict:
        bd = sistema.bd
        tareas = {f["estado"]: f["n"] for f in bd.todos("SELECT estado, COUNT(*) AS n FROM tareas GROUP BY estado")}
        llamadas = bd.todos(
            "SELECT modelo_id, proveedor, COUNT(*) AS n, AVG(latencia_ms) AS latencia, "
            "SUM(CASE WHEN estado != 'ok' THEN 1 ELSE 0 END) AS fallos, COALESCE(SUM(coste_usd),0) AS coste "
            "FROM llamadas GROUP BY modelo_id, proveedor ORDER BY modelo_id"
        )
        return {
            "segundos_en_marcha": int(time.time() - self.inicio),
            "tareas_por_estado": tareas,
            "llamadas_por_modelo": [{**l, "latencia": round(l["latencia"] or 0), "coste": round(l["coste"], 6)} for l in llamadas],
            "costes": costs.resumen(bd, sistema.cfg),
            "alertas": self.alertas(sistema),
        }

    def prometheus(self, sistema) -> str:
        r = self.resumen(sistema)
        lineas = [
            "# HELP sara_tareas Tareas por estado", "# TYPE sara_tareas gauge",
        ]
        for estado, n in r["tareas_por_estado"].items():
            lineas.append(f'sara_tareas{{estado="{estado}"}} {n}')
        lineas += ["# HELP sara_llamadas_total Llamadas a modelos", "# TYPE sara_llamadas_total counter"]
        for l in r["llamadas_por_modelo"]:
            lineas.append(f'sara_llamadas_total{{modelo="{l["modelo_id"]}",proveedor="{l["proveedor"]}"}} {l["n"]}')
            lineas.append(f'sara_llamadas_fallidas_total{{modelo="{l["modelo_id"]}"}} {l["fallos"]}')
            lineas.append(f'sara_latencia_media_ms{{modelo="{l["modelo_id"]}"}} {l["latencia"]}')
            lineas.append(f'sara_coste_usd_total{{modelo="{l["modelo_id"]}"}} {l["coste"]}')
        lineas.append(f"sara_coste_hoy_usd {r['costes']['gasto_hoy_usd']}")
        lineas.append(f"sara_alertas {len(r['alertas'])}")
        lineas.append(f"sara_segundos_en_marcha {r['segundos_en_marcha']}")
        return "\n".join(lineas) + "\n"
