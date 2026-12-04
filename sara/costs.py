"""Costes y límites operativos (apartado 6.3)."""

from __future__ import annotations

from datetime import datetime, time, timezone


def gasto_tarea(bd, tarea_id: str) -> float:
    return float(bd.escalar("SELECT COALESCE(SUM(coste_usd), 0) FROM llamadas WHERE tarea_id = ?", (tarea_id,)) or 0)


def inicio_dia_utc() -> str:
    local = datetime.now().astimezone()
    inicio_local = datetime.combine(local.date(), time.min, tzinfo=local.tzinfo)
    return inicio_local.astimezone(timezone.utc).isoformat()


def gasto_hoy(bd) -> float:
    return float(bd.escalar("SELECT COALESCE(SUM(coste_usd), 0) FROM llamadas WHERE ts_inicio >= ?", (inicio_dia_utc(),)) or 0)


def gasto_por_proveedor(bd) -> dict[str, float]:
    filas = bd.todos("SELECT proveedor, COALESCE(SUM(coste_usd), 0) AS coste FROM llamadas GROUP BY proveedor")
    return {f["proveedor"] or "?": round(f["coste"], 6) for f in filas}


def resumen(bd, cfg) -> dict:
    hoy = gasto_hoy(bd)
    limite = float(cfg["tareas"]["presupuesto_diario_usd"])
    return {
        "gasto_hoy_usd": round(hoy, 6),
        "presupuesto_diario_usd": limite,
        "uso_presupuesto_diario": round(hoy / limite, 4) if limite > 0 else None,
        "presupuesto_tarea_usd": float(cfg["tareas"]["presupuesto_tarea_usd"]),
        "por_proveedor": gasto_por_proveedor(bd),
    }
