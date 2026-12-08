"""Ejecuta el experimento: ¿acierta SARA más que cada IA por separado?

Cada pregunta del banco pasa por SARA completo (respuestas independientes, evaluación
cruzada y jueza). Se guardan la respuesta final de SARA y la respuesta independiente de
cada modelo: las de las trabajadoras salen del propio SARA y el modelo que hace de jueza
responde además una vez por su cuenta, con la misma instrucción que las trabajadoras.

Aislamiento: usa una base de datos propia dentro de la carpeta de resultados. No toca
data/ (ni tus conversaciones ni las estadísticas de elección de tu SARA) y no lee .env:
las claves las carga SARA como siempre, sin pasar por este script.

Uso:
    python -m experimento.ejecutar                # 60 preguntas, 3 a la vez, tope 1,50 USD
    python -m experimento.ejecutar --demo         # prueba con modelos simulados (sin coste)
    python -m experimento.ejecutar --continuar experimento/resultados/20261208-0100
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from sara import __version__, costs, prompts, workers  # noqa: E402
from sara.config import Config  # noqa: E402
from sara.core import ErrorValidacion, Sara  # noqa: E402
from sara.db import BD  # noqa: E402

from experimento import analizar, preguntas as P  # noqa: E402

MARGEN_USD = 0.05   # no se lanza una pregunta nueva si queda menos que esto hasta el tope


def _segundos(inicio: str | None, fin: str | None) -> float | None:
    try:
        return round((datetime.fromisoformat(fin) - datetime.fromisoformat(inicio)).total_seconds(), 2)
    except (TypeError, ValueError):
        return None


def preparar_sara(carpeta: Path, tope_usd: float, demo: bool) -> Sara:
    cfg = Config()                     # SARA carga sus claves de .env como siempre
    if demo:
        cfg.datos["modo_demo"] = "siempre"
    cfg.datos["datos"]["ruta_bd"] = str(carpeta / "sara-experimento.db")
    cfg.datos["datos"]["ruta_logs"] = str(carpeta / "logs")
    cfg.datos["tareas"]["presupuesto_diario_usd"] = float(tope_usd)
    cfg.datos["tareas"]["presupuesto_tarea_usd"] = min(float(cfg["tareas"]["presupuesto_tarea_usd"]), float(tope_usd))
    # Para comparar en igualdad, todos los modelos responden a todas las preguntas: se desactiva
    # la pausa automática de un modelo tras errores seguidos (en uso normal sí está activa).
    cfg.datos["aprendizaje"]["errores_consecutivos"] = 10 ** 6
    cfg.datos["aprendizaje"]["recuperacion_automatica"] = False
    return Sara(cfg=cfg, bd=BD(cfg.datos["datos"]["ruta_bd"]), autodetectar=False)


class Ejecucion:
    def __init__(self, s: Sara, carpeta: Path, banco: list[dict], tope_usd: float, demo: bool):
        self.s, self.carpeta, self.banco, self.tope, self.demo = s, carpeta, banco, tope_usd, demo
        self.cerrojo = threading.Lock()
        self.modelos = {m.id: m.nombre for m in s.reg.disponibles()}
        self.ruta_respuestas = carpeta / "respuestas.jsonl"
        self.hechas = self._cargar_hechas()
        self.inicio = time.time()
        self.parar = False
        self.ultimo_error = ""

    def _cargar_hechas(self) -> dict[str, dict]:
        hechas = {}
        if self.ruta_respuestas.exists():
            for linea in self.ruta_respuestas.read_text(encoding="utf-8").splitlines():
                if linea.strip():
                    r = json.loads(linea)
                    hechas[r["id"]] = r
        return hechas

    # -- una pregunta ---------------------------------------------------------------------
    def una(self, q: dict) -> dict:
        s = self.s
        registro = {"id": q["id"], "categoria": q["categoria"], "esperado": q["esperado"], "error": None}
        try:
            exp = s.preguntar(q["peticion"])
        except ErrorValidacion as e:
            registro["error"] = str(e)
            if getattr(e, "codigo", 400) == 429:
                self.parar = True          # tope de gasto alcanzado
            return registro
        t = exp["tarea"]
        resolucion = t.get("resolucion") or {}
        traza = resolucion.get("trazabilidad") or {}
        ajuste = resolucion.get("ajuste_confianza") or {}
        registro.update({
            "tarea_id": t["id"], "estado": t["estado"], "integridad": t.get("integridad"),
            "jueza_id": t.get("jueza_id"), "trabajadoras": t.get("trabajadoras") or [],
            "confianza": t.get("confianza"),
            # La confianza que dio la jueza antes de que SARA la ajustara con lo que se puede medir.
            "confianza_jueza": ajuste.get("original", t.get("confianza")) if resolucion.get("modo") == "jueza" else None,
            # Comprobaciones exactas que actuaron en la pregunta y, si la conclusión las contradijo, la revisión.
            "comprobacion": sorted({e.get("tipo") for e in traza.get("comprobaciones_deterministas") or []}),
            "revision_conclusion": traza.get("revision_conclusion"),
            "rondas_correccion": traza.get("rondas_correccion"),
            "coste_sara_usd": exp.get("coste_usd"), "duracion_sara_s": _segundos(t.get("creada_en"), t.get("terminada_en")),
            "sara": {"texto": t.get("respuesta_final"), **P.puntuar(t.get("respuesta_final"), q)},
            "modelos": {},
        })
        if t["estado"] == "fallida":
            registro["error"] = t.get("error")
        for p in exp["propuestas"]:
            if p.get("version") != 1 or not p.get("modelo_id"):
                continue
            registro["modelos"][p["modelo_id"]] = {
                "fuente": "trabajadora", "estado": p.get("estado"), "texto": p.get("texto"),
                "coste_usd": p.get("coste_usd"), "latencia_ms": p.get("latencia_ms"), **P.puntuar(p.get("texto"), q)}
        # El modelo que no ha trabajado (normalmente la jueza) responde una vez por su cuenta,
        # con la misma instrucción que las trabajadoras: así cada modelo tiene su respuesta «sola».
        prompt, contexto = prompts.trabajadora(q["peticion"], [])
        opciones = workers.opciones(s, "trabajadora")
        for mid in self.modelos:
            if mid in registro["modelos"]:
                continue
            resp, _ = asyncio.run(workers.llamar(s, mid, prompt, contexto, opciones))
            texto = resp.texto if resp.ok else ""
            registro["modelos"][mid] = {"fuente": "sola", "estado": resp.estado, "texto": texto,
                                        "coste_usd": resp.coste_usd, "latencia_ms": resp.latencia_ms,
                                        **P.puntuar(texto, q)}
        return registro

    # -- bucle ----------------------------------------------------------------------------
    def _guardar(self, registro: dict) -> None:
        with self.cerrojo:
            with self.ruta_respuestas.open("a", encoding="utf-8") as f:
                f.write(json.dumps(registro, ensure_ascii=False) + "\n")
            self.hechas[registro["id"]] = registro
            if registro.get("error"):
                self.ultimo_error = f"{registro['id']}: {registro['error']}"[:300]
            self._progreso()

    def _progreso(self, final: bool = False) -> None:
        hechas = list(self.hechas.values())
        sara_ok = sum(1 for r in hechas if (r.get("sara") or {}).get("acierto"))
        con_respuesta = sum(1 for r in hechas if r.get("sara"))
        gasto = costs.gasto_hoy(self.s.bd)
        minutos = (time.time() - self.inicio) / 60
        lineas = [
            f"{'TERMINADO' if final else 'En marcha'} · {len(hechas)}/{len(self.banco)} preguntas · "
            f"{minutos:.1f} min · gasto {gasto:.4f} USD (tope {self.tope:.2f})",
            f"SARA acierta {sara_ok} de {con_respuesta}",
        ]
        if self.ultimo_error:
            lineas.append(f"Último aviso: {self.ultimo_error}")
        (self.carpeta / "progreso.txt").write_text("\n".join(lineas) + "\n", encoding="utf-8")
        print(" | ".join(lineas), flush=True)

    def _queda_presupuesto(self) -> bool:
        return costs.gasto_hoy(self.s.bd) < self.tope - MARGEN_USD

    def correr(self, concurrencia: int) -> None:
        pendientes = [q for q in self.banco if q["id"] not in self.hechas]
        self._progreso()
        if pendientes and not self.hechas:
            # La primera va sola: si no hay jueza del periodo, la elección se celebra una vez.
            self._guardar(self.una(pendientes.pop(0)))
        with ThreadPoolExecutor(max_workers=max(1, concurrencia)) as pool:
            futuros = {}
            cola = list(pendientes)
            while cola or futuros:
                while cola and len(futuros) < concurrencia and not self.parar and self._queda_presupuesto():
                    q = cola.pop(0)
                    futuros[pool.submit(self.una, q)] = q
                if not futuros:
                    break
                listo = next(as_completed(futuros))
                q = futuros.pop(listo)
                try:
                    self._guardar(listo.result())
                except Exception as e:  # noqa: BLE001 - una pregunta rota no para el experimento
                    self._guardar({"id": q["id"], "categoria": q["categoria"], "esperado": q["esperado"],
                                   "error": f"{type(e).__name__}: {e}"})
            if cola:
                self.ultimo_error = (f"Parado antes de terminar: quedan {len(cola)} preguntas "
                                     "(tope de gasto alcanzado o error de presupuesto).")
        self._progreso(final=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Experimento: SARA frente a cada IA por separado")
    ap.add_argument("--por-categoria", type=int, default=10, help="preguntas por categoría (6 categorías)")
    ap.add_argument("--concurrencia", type=int, default=3)
    ap.add_argument("--tope-usd", type=float, default=1.5, help="gasto máximo del experimento")
    ap.add_argument("--semilla", type=int, default=20261209,
                    help="semilla del banco de preguntas (SARA 1.1.0 se midió con 20261208)")
    ap.add_argument("--demo", action="store_true", help="modelos simulados: comprueba el montaje sin coste")
    ap.add_argument("--continuar", help="carpeta de una ejecución anterior para completarla")
    ap.add_argument("--salida", default=str(RAIZ / "experimento" / "resultados"))
    args = ap.parse_args(argv)

    if args.continuar:
        carpeta = Path(args.continuar)
    else:
        nombre = datetime.now().strftime("%Y%m%d-%H%M") + ("-demo" if args.demo else "")
        carpeta = Path(args.salida) / nombre
    carpeta.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.WARNING, filename=str(carpeta / "registro.log"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    banco = P.banco(args.por_categoria, args.semilla)
    s = preparar_sara(carpeta, args.tope_usd, args.demo)
    if not args.demo and s.reg.modo_demo_activo():
        print("No hay modelos reales disponibles (¿falta la clave en .env?). Para probar el montaje usa --demo.")
        return 2
    ej = Ejecucion(s, carpeta, banco, args.tope_usd, args.demo)
    (carpeta / "preguntas.json").write_text(json.dumps(banco, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = {
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"), "version_sara": __version__,
        "demo": args.demo, "semilla": args.semilla, "por_categoria": args.por_categoria,
        "concurrencia": args.concurrencia, "tope_usd": args.tope_usd, "modelos": ej.modelos,
        "ajustes": {"pausa_por_errores_seguidos": "desactivada", "recuperacion_automatica": False,
                    "temperatura_trabajadoras": s.cfg["tareas"]["temperatura"],
                    "max_rondas_correccion": s.cfg["tareas"]["max_rondas_correccion"],
                    "jueza_tambien_trabaja": s.cfg["tareas"]["jueza_tambien_trabaja"]},
    }
    ruta_meta = carpeta / "meta.json"
    if not ruta_meta.exists():
        ruta_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Experimento en {carpeta} · modelos: {', '.join(ej.modelos.values())}", flush=True)
    ej.correr(args.concurrencia)
    resumen = analizar.analizar(carpeta)
    print(f"Informe: {carpeta / 'informe.md'}", flush=True)
    print(analizar.linea_resumen(resumen), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
