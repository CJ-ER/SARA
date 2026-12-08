"""Análisis del experimento: aciertos de SARA frente a cada IA por separado y a la votación.

Lee la carpeta de una ejecución (preguntas.json, meta.json, respuestas.jsonl y, si está, la
base de datos del experimento) y escribe:
- resumen.json  · todas las cifras
- informe.md    · el informe en español, con tablas
- grafico.svg / grafico-en.svg · aciertos con su intervalo de confianza del 95 %

Puede volver a ejecutarse cuando se quiera: python -m experimento.analizar <carpeta>
Solo biblioteca estándar.
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from experimento.preguntas import CATEGORIAS  # noqa: E402

VOTACION = "Votación de las trabajadoras"
SARA = "SARA (con jueza)"
ALGUNA = "Alguna trabajadora acertó"


# ----------------------------------------------------------------------------- estadística
def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Intervalo de confianza de Wilson (95 %) para una proporción k/n."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    centro = (p + z * z / (2 * n)) / (1 + z * z / n)
    margen = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centro - margen), min(1.0, centro + margen))


def mcnemar_exacto(b: int, c: int) -> float:
    """Valor p bilateral exacto de McNemar (binomial con p = 1/2 sobre los pares discordantes)."""
    n = b + c
    if n == 0:
        return 1.0
    cola = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * cola)


def acierta_votacion(r: dict) -> bool:
    """Gana la respuesta más repetida entre las trabajadoras; un empate cuenta como fallo."""
    valores = [m["valor"] for m in (r.get("modelos") or {}).values()
               if m.get("fuente") == "trabajadora" and m.get("valor") is not None]
    if not valores:
        return False
    cuenta = Counter(valores).most_common()
    if len(cuenta) > 1 and cuenta[0][1] == cuenta[1][1]:
        return False
    return cuenta[0][0] == r["esperado"]


# ----------------------------------------------------------------------------- carga
def cargar(carpeta: Path) -> tuple[list[dict], dict, list[dict]]:
    banco = json.loads((carpeta / "preguntas.json").read_text(encoding="utf-8"))
    meta = json.loads((carpeta / "meta.json").read_text(encoding="utf-8"))
    ultimos: dict[str, dict] = {}
    ruta = carpeta / "respuestas.jsonl"
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            if linea.strip():
                r = json.loads(linea)
                ultimos[r["id"]] = r          # si una pregunta se repitió, vale la última
    orden = {q["id"]: i for i, q in enumerate(banco)}
    registros = sorted(ultimos.values(), key=lambda r: orden.get(r["id"], 10 ** 6))
    return banco, meta, registros


def _gasto_total(carpeta: Path) -> dict | None:
    ruta = carpeta / "sara-experimento.db"
    if not ruta.exists():
        return None
    con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    try:
        fila = con.execute("SELECT COALESCE(SUM(coste_usd),0), COUNT(*), "
                           "COALESCE(SUM(CASE WHEN eleccion_id IS NOT NULL THEN coste_usd END),0), "
                           "COALESCE(SUM(tokens_entrada),0), COALESCE(SUM(tokens_salida),0) FROM llamadas").fetchone()
        jueza = con.execute("SELECT jueza_id FROM elecciones WHERE estado = 'completada' "
                            "ORDER BY creada_en DESC LIMIT 1").fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return {"coste_usd": round(fila[0], 6), "llamadas": fila[1], "coste_eleccion_usd": round(fila[2], 6),
            "tokens_entrada": fila[3], "tokens_salida": fila[4], "jueza_elegida": jueza[0] if jueza else None}


def _lecciones(carpeta: Path, tareas: set[str], nombres: dict[str, str]) -> dict | None:
    """Cuántas respuestas de trabajadora llevaban lecciones de SARA (errores confirmados antes).

    Sale del contexto que SARA guarda con cada respuesta (propuestas.contexto_aplicado), solo de
    las tareas de esta ejecución y solo de las respuestas originales (versión 1)."""
    ruta = carpeta / "sara-experimento.db"
    if not ruta.exists():
        return None
    con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    try:
        filas = con.execute("SELECT tarea_id, modelo_id, contexto_aplicado FROM propuestas WHERE version = 1").fetchall()
        creadas = con.execute("SELECT modelo_id, COUNT(*) FROM lecciones GROUP BY modelo_id").fetchall()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    por_modelo: dict[str, dict] = {}
    for tarea_id, mid, ctx in filas:
        if tarea_id not in tareas:
            continue
        try:
            aplicadas = len((json.loads(ctx) if ctx else {}).get("lecciones") or [])
        except (ValueError, TypeError, AttributeError):
            aplicadas = 0
        v = por_modelo.setdefault(nombres.get(mid, mid), {"respuestas": 0, "con_lecciones": 0})
        v["respuestas"] += 1
        v["con_lecciones"] += aplicadas > 0
    return {"por_modelo": por_modelo,
            "respuestas": sum(v["respuestas"] for v in por_modelo.values()),
            "con_lecciones": sum(v["con_lecciones"] for v in por_modelo.values()),
            "creadas": {nombres.get(m, m): k for m, k in creadas}}


# ----------------------------------------------------------------------------- análisis
def analizar(carpeta: Path | str) -> dict:
    carpeta = Path(carpeta)
    banco, meta, registros = cargar(carpeta)
    nombres = meta.get("modelos") or {}
    n = len(registros)
    aciertos: dict[str, list[bool]] = defaultdict(list)
    por_cat: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    formato: dict[str, list[bool]] = defaultdict(list)
    costes: dict[str, list[float]] = defaultdict(list)
    latencias: dict[str, list[float]] = defaultdict(list)
    confianza = {"acierto": [], "fallo": []}
    juezas = Counter()
    fallidas, sin_respuesta = 0, Counter()
    solas: set[str] = set()                 # modelos con alguna respuesta «sola» (fuera de SARA)
    fallos_sara: list[dict] = []
    preguntas = {q["id"]: q.get("pregunta", "") for q in banco}
    # Comprobaciones exactas (SARA 1.2 en adelante): en qué preguntas actuaron y qué pasó.
    con_campo = any("comprobacion" in r for r in registros)
    por_comprobacion: dict[str, dict[str, list[bool]]] = {"con": defaultdict(list), "sin": defaultdict(list)}
    comprobadas_cat: Counter = Counter()
    revisiones = {"preguntas": 0, "corregidas": 0, "persisten": 0}
    brier: dict[str, list[float]] = {"sara": [], "jueza": []}
    for r in registros:
        cat = r["categoria"]
        sistemas = {}
        for mid, nombre in nombres.items():
            m = (r.get("modelos") or {}).get(mid)
            sistemas[nombre] = bool(m and m.get("acierto"))
            if m:
                if m.get("fuente") == "sola":
                    solas.add(nombre)
                formato[nombre].append(bool(m.get("formato")))
                if m.get("coste_usd") is not None:
                    costes[nombre].append(float(m["coste_usd"]))
                if m.get("latencia_ms") is not None:
                    latencias[nombre].append(float(m["latencia_ms"]) / 1000)
                if not m.get("texto"):
                    sin_respuesta[nombre] += 1
            else:
                sin_respuesta[nombre] += 1
        sistemas[VOTACION] = acierta_votacion(r)
        sara = r.get("sara") or {}
        sistemas[SARA] = bool(sara.get("acierto"))
        sistemas[ALGUNA] = any(m.get("acierto") for m in (r.get("modelos") or {}).values()
                               if m.get("fuente") == "trabajadora")
        if sara:
            formato[SARA].append(bool(sara.get("formato")))
        if r.get("coste_sara_usd") is not None:
            costes[SARA].append(float(r["coste_sara_usd"]))
        if r.get("duracion_sara_s") is not None:
            latencias[SARA].append(float(r["duracion_sara_s"]))
        if r.get("confianza") is not None:
            confianza["acierto" if sistemas[SARA] else "fallo"].append(float(r["confianza"]))
            brier["sara"].append((float(r["confianza"]) - sistemas[SARA]) ** 2)
        if r.get("confianza_jueza") is not None:
            brier["jueza"].append((float(r["confianza_jueza"]) - sistemas[SARA]) ** 2)
        if con_campo:
            grupo = "con" if r.get("comprobacion") else "sin"
            comprobadas_cat[cat] += grupo == "con"
            for nombre, ok in sistemas.items():
                por_comprobacion[grupo][nombre].append(ok)
        rc = r.get("revision_conclusion")
        if rc:
            revisiones["preguntas"] += 1
            despues = (rc.get("despues") or {}).get("veredicto")
            revisiones["corregidas"] += despues == "correcta"
            revisiones["persisten"] += despues == "incorrecta"
        if r.get("jueza_id"):
            juezas[nombres.get(r["jueza_id"], r["jueza_id"])] += 1
        if r.get("estado") == "fallida" or not sara:
            fallidas += 1
        if not sistemas[SARA]:
            fallos_sara.append({"id": r["id"], "pregunta": preguntas.get(r["id"], ""), "esperado": r.get("esperado"),
                                "sara": sara.get("valor"), "confianza": r.get("confianza"),
                                "jueza": nombres.get(r.get("jueza_id"), r.get("jueza_id")),
                                "otros": {nombres.get(mid, mid): (m or {}).get("valor")
                                          for mid, m in (r.get("modelos") or {}).items()},
                                "fuentes": {nombres.get(mid, mid): (m or {}).get("fuente")
                                            for mid, m in (r.get("modelos") or {}).items()}})
        for nombre, ok in sistemas.items():
            aciertos[nombre].append(ok)
            por_cat[cat][nombre].append(ok)

    def fila(nombre: str) -> dict:
        lista = aciertos.get(nombre, [])
        k = sum(lista)
        bajo, alto = wilson(k, len(lista))
        return {"sistema": nombre, "aciertos": k, "n": len(lista), "tasa": k / len(lista) if lista else 0.0,
                "ic95": [bajo, alto],
                "coste_medio_usd": (sum(costes[nombre]) / len(costes[nombre])) if costes.get(nombre) else None,
                "tiempo_medio_s": (sum(latencias[nombre]) / len(latencias[nombre])) if latencias.get(nombre) else None,
                "con_formato": (sum(formato[nombre]) / len(formato[nombre])) if formato.get(nombre) else None}

    individuales = sorted((fila(nm) for nm in nombres.values()), key=lambda f: -f["tasa"])
    mejor = individuales[0]["sistema"] if individuales else None

    def emparejar(a: str, b: str) -> dict:
        solo_a = sum(1 for x, y in zip(aciertos[a], aciertos[b]) if x and not y)
        solo_b = sum(1 for x, y in zip(aciertos[a], aciertos[b]) if y and not x)
        return {"a": a, "b": b, "solo_a": solo_a, "solo_b": solo_b, "p_mcnemar": mcnemar_exacto(solo_a, solo_b)}

    resumen = {
        "carpeta": carpeta.name, "fecha": meta.get("fecha"), "demo": meta.get("demo"),
        "version_sara": meta.get("version_sara"), "n_preguntas": n, "n_banco": len(banco),
        "modelos": list(nombres.values()), "ajustes": meta.get("ajustes"),
        "sistemas": [fila(SARA), fila(VOTACION), *individuales, fila(ALGUNA)],
        "mejor_individual": mejor,
        "comparaciones": [emparejar(SARA, mejor)] + [emparejar(SARA, VOTACION)] if mejor else [],
        "por_categoria": {
            cat: {nombre: {"aciertos": sum(v), "n": len(v)} for nombre, v in sistemas.items()}
            for cat, sistemas in por_cat.items()},
        "confianza_media": {k: (sum(v) / len(v) if v else None) for k, v in confianza.items()},
        "juezas": dict(juezas), "tareas_sin_respuesta_de_sara": fallidas, "respuestas_vacias": dict(sin_respuesta),
        "gasto": _gasto_total(carpeta),
        "lecciones": _lecciones(carpeta, {r.get("tarea_id") for r in registros if r.get("tarea_id")}, nombres),
        "modelos_solos": sorted(solas),
        "fallos_sara": fallos_sara,
        "brier": {k: (sum(v) / len(v) if v else None) for k, v in brier.items()},
        "comprobaciones": None if not con_campo else {
            "preguntas": sum(comprobadas_cat.values()),
            "por_categoria": {cat: {"con": comprobadas_cat[cat], "n": len(next(iter(v.values()), []))}
                              for cat, v in por_cat.items()},
            **{grupo: {nombre: {"aciertos": sum(v), "n": len(v)} for nombre, v in sistemas.items()}
               for grupo, sistemas in por_comprobacion.items()},
            "revisiones_conclusion": revisiones,
        },
    }
    (carpeta / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1), encoding="utf-8")
    (carpeta / "informe.md").write_text(informe(resumen), encoding="utf-8")
    filas_grafico = [s for s in resumen["sistemas"] if s["sistema"] != ALGUNA]
    lec = resumen["lecciones"] or {}
    # Si las trabajadoras llevaban lecciones, las respuestas «solas» no salen del mismo protocolo: se marcan.
    marcados = set(solas) if lec.get("con_lecciones") else set()
    for idioma, nombre in (("es", "grafico.svg"), ("en", "grafico-en.svg")):
        (carpeta / nombre).write_text(grafico(filas_grafico, n, idioma, marcados=marcados, lecciones=lec,
                                              demo=bool(meta.get("demo")),
                                              exactas=(resumen["comprobaciones"] or {}).get("preguntas", 0)),
                                      encoding="utf-8")
    return resumen


# ----------------------------------------------------------------------------- textos
def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.1f} %".replace(".", ",")


def _usd(x: float | None, dec: int = 4) -> str:
    return "—" if x is None else f"{x:.{dec}f} USD".replace(".", ",")


def _seg(x: float | None) -> str:
    return "—" if x is None else f"{x:.1f} s".replace(".", ",")


def linea_resumen(res: dict) -> str:
    s = {f["sistema"]: f for f in res["sistemas"]}
    sara, voto = s.get(SARA), s.get(VOTACION)
    mejor = s.get(res.get("mejor_individual")) if res.get("mejor_individual") else None
    partes = [f"{res['n_preguntas']} preguntas"]
    if sara:
        partes.append(f"SARA {sara['aciertos']}/{sara['n']} ({_pct(sara['tasa'])})")
    if mejor:
        partes.append(f"mejor IA sola, {mejor['sistema']}: {mejor['aciertos']}/{mejor['n']} ({_pct(mejor['tasa'])})")
    if voto:
        partes.append(f"votación {voto['aciertos']}/{voto['n']} ({_pct(voto['tasa'])})")
    return " · ".join(partes)


def _linea_lecciones(res: dict) -> list[str]:
    lec = res.get("lecciones")
    if not lec or not lec.get("respuestas"):
        return []
    return [f"- Las trabajadoras responden con el contexto normal de SARA, que incluye las lecciones de sus errores "
            f"confirmados en preguntas anteriores de esta misma ejecución: {lec['con_lecciones']} de "
            f"{lec['respuestas']} respuestas de trabajadora llevaban al menos una. La respuesta sola del modelo "
            "que hace de jueza no lleva lecciones."]


def _num(x: float | None, dec: int = 3) -> str:
    return "—" if x is None else f"{x:.{dec}f}".replace(".", ",")


def _linea_brier(res: dict) -> list[str]:
    b = res.get("brier") or {}
    if b.get("sara") is None:
        return []
    linea = f"- Error de calibración de la confianza (puntuación de Brier; 0 es perfecto, más bajo es mejor): SARA {_num(b['sara'])}"
    if b.get("jueza") is not None and abs(b["jueza"] - b["sara"]) > 1e-9:
        linea += f"; con la confianza que dio la jueza, antes del ajuste de SARA: {_num(b['jueza'])}"
    return [linea + "."]


def _seccion_comprobaciones(res: dict) -> list[str]:
    c = res.get("comprobaciones")
    if not c:
        return []
    n = res["n_preguntas"]
    cats = ", ".join(f"{CATEGORIAS.get(cat, cat)} {v['con']}/{v['n']}" for cat, v in c["por_categoria"].items())
    lineas = ["", "## Comprobaciones exactas", "",
              f"SARA calculó la respuesta exacta en {c['preguntas']} de {n} preguntas ({cats}) y se la enseñó a la "
              "jueza como evidencia. Las respuestas «solas» de cada modelo no pasan por ellas.", ""]
    mejor = res.get("mejor_individual")
    nombres = [SARA, VOTACION] + ([mejor] if mejor else [])
    con, sin = c.get("con") or {}, c.get("sin") or {}
    def celda(grupo: dict, nombre: str) -> str:
        v = grupo.get(nombre) or {"aciertos": 0, "n": 0}
        return f"{v['aciertos']}/{v['n']}" if v["n"] else "—"
    lineas += ["| Sistema | Con comprobación exacta | Sin comprobación |", "|---|---|---|"]
    for nombre in nombres:
        lineas.append(f"| {nombre} | {celda(con, nombre)} | {celda(sin, nombre)} |")
    rv = c.get("revisiones_conclusion") or {}
    if rv.get("preguntas"):
        lineas += ["", f"La conclusión de la jueza contradijo la comprobación exacta en {rv['preguntas']} pregunta(s): "
                   f"al revisarla con la comprobación delante, la corrigió en {rv['corregidas']}"
                   + (f" y la mantuvo en {rv['persisten']} (SARA avisó y bajó la confianza)." if rv.get("persisten") else ".")]
    else:
        lineas += ["", "La conclusión de la jueza no contradijo ninguna comprobación exacta."]
    return lineas


def _linea_metodo_comprobaciones(res: dict) -> str:
    c = res.get("comprobaciones")
    if not c:
        return ("- El comprobador de cuentas de SARA no interviene (las preguntas llevan una instrucción de formato y "
                "no son «solo una cuenta»): todas las respuestas son de los modelos.")
    linea = (f"- Las comprobaciones exactas de SARA (cuentas, calendario, recuento de letras y comparación de números) "
             f"actuaron en {c['preguntas']} de {res['n_preguntas']} preguntas, igual que en uso normal: calculan el "
             "resultado y se lo enseñan a la jueza.")
    if c["preguntas"] >= res["n_preguntas"] / 2:
        linea += (" Cubren gran parte de este banco porque sus categorías son, a propósito, de respuesta calculable; "
                  "en preguntas de otro tipo actúan mucho menos.")
    sin = [CATEGORIAS.get(cat, cat) for cat, v in c["por_categoria"].items() if v["con"] == 0]
    if sin:
        linea += " En " + ", ".join(f"«{s}»" for s in sin) + " no actúan: ahí todo depende de los modelos y de la jueza."
    return linea


def informe(res: dict) -> str:
    s = {f["sistema"]: f for f in res["sistemas"]}
    lineas = [f"# Experimento: ¿acierta SARA más que cada IA por separado?", ""]
    if res.get("demo"):
        lineas += ["> **Ejecución de prueba con modelos simulados.** Las cifras no significan nada: solo "
                   "comprueban que el montaje funciona.", ""]
    lineas += [f"Ejecución `{res['carpeta']}` · {res.get('fecha') or ''} · SARA {res.get('version_sara') or ''}", "",
               "## Resultado", "", linea_resumen(res) + ".", "",
               "| Sistema | Aciertos | % | IC 95 % | Coste medio por pregunta | Tiempo medio | Con línea «RESPUESTA:» |",
               "|---|---|---|---|---|---|---|"]
    for f in res["sistemas"]:
        lineas.append(f"| {f['sistema']} | {f['aciertos']}/{f['n']} | {_pct(f['tasa'])} | "
                      f"{_pct(f['ic95'][0])} – {_pct(f['ic95'][1])} | {_usd(f['coste_medio_usd'])} | "
                      f"{_seg(f['tiempo_medio_s'])} | {_pct(f['con_formato'])} |")
    lineas += ["", "«Alguna trabajadora acertó» es una cota: el máximo que podría lograr quien eligiera siempre "
               "la respuesta buena entre las de las trabajadoras.", "", "## Comparaciones emparejadas", "",
               "Misma pregunta, dos sistemas: cuántas veces acierta solo uno de los dos (prueba exacta de McNemar).", "",
               "| Comparación | Solo acierta el primero | Solo acierta el segundo | p |", "|---|---|---|---|"]
    for c in res["comparaciones"]:
        lineas.append(f"| {c['a']} frente a {c['b']} | {c['solo_a']} | {c['solo_b']} | " + f"{c['p_mcnemar']:.3f}".replace(".", ",") + " |")
    lineas += ["", "Un p mayor que 0,05 indica que la diferencia puede deberse al azar con este número de preguntas.",
               "", "## Por categoría", ""]
    nombres_cols = [SARA, VOTACION] + [f["sistema"] for f in res["sistemas"]
                                       if f["sistema"] not in (SARA, VOTACION, ALGUNA)]
    lineas += ["| Categoría | " + " | ".join(nombres_cols) + " |", "|---" * (len(nombres_cols) + 1) + "|"]
    for cat, sistemas in res["por_categoria"].items():
        celdas = []
        for nombre in nombres_cols:
            v = sistemas.get(nombre) or {"aciertos": 0, "n": 0}
            celdas.append(f"{v['aciertos']}/{v['n']}")
        lineas.append(f"| {CATEGORIAS.get(cat, cat)} | " + " | ".join(celdas) + " |")
    if res.get("fallos_sara"):
        lineas += ["", "## Dónde falló SARA", "",
                   "Cada pregunta que SARA falló, con lo que respondió cada modelo por separado "
                   "(T: trabajadora, cuya respuesta vio la jueza; S: respuesta sola, fuera de SARA).", "",
                   "| Pregunta | Correcta | SARA (confianza) | Respuestas de los modelos |", "|---|---|---|---|"]
        for f in res["fallos_sara"]:
            otros = ", ".join(f"{k} ({'T' if f['fuentes'].get(k) == 'trabajadora' else 'S'}): {v if v is not None else '—'}"
                              for k, v in f["otros"].items())
            confianza = "—" if f.get("confianza") is None else _pct(f["confianza"])
            lineas.append(f"| {f['pregunta'].replace('|', '/')} | {f['esperado']} | {f['sara'] if f['sara'] is not None else '—'} "
                          f"({confianza}) | {otros} |")
    lineas += _seccion_comprobaciones(res)
    conf = res["confianza_media"]
    lineas += ["", "## Calibración y funcionamiento", "",
               f"- Confianza media que declara SARA cuando acierta: {_pct(conf.get('acierto'))}; cuando falla: "
               f"{_pct(conf.get('fallo'))}.",
               *_linea_brier(res),
               f"- Jueza en las preguntas: " + (", ".join(f"{k} ({v})" for k, v in res["juezas"].items()) or "—") + ".",
               f"- Preguntas en las que SARA no dio respuesta: {res['tareas_sin_respuesta_de_sara']}."]
    vacias = {k: v for k, v in (res.get("respuestas_vacias") or {}).items() if v}
    if vacias:
        lineas.append("- Respuestas vacías o fallidas por modelo: " + ", ".join(f"{k} ({v})" for k, v in vacias.items()) + ".")
    g = res.get("gasto")
    if g:
        lineas.append(f"- Gasto total del experimento: {_usd(g['coste_usd'])} en {g['llamadas']} llamadas "
                      f"(elección de la jueza: {_usd(g['coste_eleccion_usd'])}).")
    lineas += ["", "## Método", "",
               f"- {res['n_banco']} preguntas en 6 categorías, generadas por código con su respuesta calculada "
               "(experimento/preguntas.py, semilla fija). Ninguna respuesta se escribió a mano.",
               "- Cada pregunta pasa por SARA completo: respuestas independientes, evaluación cruzada anónima y jueza.",
               "- «IA sola» es la respuesta independiente de cada modelo: la de las trabajadoras sale del propio SARA "
               "y el modelo que hace de jueza responde una vez más por su cuenta con la misma instrucción.",
               *_linea_lecciones(res),
               "- La corrección es automática: se lee la línea «RESPUESTA:» de cada texto (o, si falta, el último "
               "valor) y se compara con la respuesta calculada. La misma regla vale para todos los sistemas.",
               "- Para comparar en igualdad se desactivó la pausa automática de un modelo tras errores seguidos; "
               "el resto de SARA funciona como en uso normal.",
               _linea_metodo_comprobaciones(res),
               "- Modelos: " + ", ".join(res["modelos"]) + "."]
    return "\n".join(lineas) + "\n"


# ----------------------------------------------------------------------------- gráfico
_TXT = {
    "es": {"n": "{n} preguntas con respuesta conocida, las mismas para cada sistema.",
           "clave": "Punto: % de aciertos · línea: intervalo de confianza del 95 % (Wilson)",
           "demo": "Modelos simulados: las cifras no significan nada. ",
           "nota": "† Respondió por su cuenta, sin lecciones; las trabajadoras llevaban lecciones de SARA "
                   "en {c} de {t} respuestas.",
           "exactas": "SARA, además, calcula con exactitud cuentas, fechas, letras y comparaciones: lo hizo en "
                      "{k} de {n} preguntas.",
           "inicio": "SARA acertó {ks} de {n}: ", "mejor": "la mejor IA sola", "voto": "la votación",
           "neutro": "Aciertos sobre {n} preguntas",
           SARA: "SARA (con jueza)", VOTACION: "Votación de las trabajadoras"},
    "en": {"n": "{n} questions with known answers, the same for every system.",
           "clave": "Dot: % correct · line: 95% confidence interval (Wilson)",
           "demo": "Simulated models: the numbers mean nothing. ",
           "nota": "† Answered on its own, without lessons; workers carried SARA's lessons "
                   "in {c} of {t} answers.",
           "exactas": "SARA also computes arithmetic, dates, letter counts and comparisons exactly: "
                      "it did so in {k} of {n} questions.",
           "inicio": "SARA got {ks} of {n} right: ", "mejor": "the best single model", "voto": "the majority vote",
           "neutro": "Accuracy on {n} questions",
           SARA: "SARA (with judge)", VOTACION: "Majority vote of workers"},
}


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _relacion(d: int, frente: str, idioma: str) -> str:
    """«una menos que X» / «3 más que X» / «las mismas que X», con d = aciertos de SARA − aciertos de X."""
    if idioma == "es":
        if d == 0:
            return f"las mismas que {frente}"
        return f"{'una' if abs(d) == 1 else abs(d)} {'más' if d > 0 else 'menos'} que {frente}"
    if d == 0:
        return f"as many as {frente}"
    return f"{'one' if abs(d) == 1 else abs(d)} {'more' if d > 0 else 'fewer'} than {frente}"


def titulo_grafico(filas: list[dict], n: int, idioma: str = "es") -> str:
    """El resultado en una frase, cierta para cada fila que nombra: SARA frente a la mejor IA sola y a la votación."""
    t = _TXT[idioma]
    s = {f["sistema"]: f for f in filas}
    solos = [f for f in filas if f["sistema"] not in (SARA, VOTACION, ALGUNA)]
    if SARA not in s or not solos:
        return t["neutro"].format(n=n)
    ks = s[SARA]["aciertos"]
    partes = [_relacion(ks - max(f["aciertos"] for f in solos), t["mejor"], idioma)]
    if VOTACION in s:
        partes.append(_relacion(ks - s[VOTACION]["aciertos"], t["voto"], idioma))
    return t["inicio"].format(ks=ks, n=n) + (" y " if idioma == "es" else " and ").join(partes)


def escala(filas: list[dict]) -> tuple[float, list[float]]:
    """Suelo del eje y marcas. Son puntos, no barras: el eje puede empezar donde empiezan los datos."""
    bajo = min(f["ic95"][0] for f in filas)
    piso = max(0.0, math.floor(round((bajo - 0.02) * 10, 6)) / 10)   # round: 0,62 − 0,02 no da 5,99…
    paso = 0.1 if 1 - piso <= 0.6 else 0.2
    if paso == 0.2:
        piso = math.floor(round(piso * 5, 6)) / 5
    marcas = [round(piso + i * paso, 2) for i in range(int(round((1 - piso) / paso)) + 1)]
    return piso, marcas


def grafico(filas: list[dict], n: int, idioma: str = "es", marcados: set[str] | frozenset = frozenset(),
            lecciones: dict | None = None, demo: bool = False, exactas: int = 0) -> str:
    """Puntos con su intervalo: SARA en azul (es el sujeto) y con su cifra; el resto en gris, se lee en el eje.

    Tres tamaños de letra: 15 (título y nombres), 13 (clave, cifra y nota), 12 (marcas del eje)."""
    t = _TXT[idioma]
    ancho, izq, der, arriba, alto_fila = 760, 250, 690, 96, 40
    piso, marcas = escala(filas)
    x = lambda v: izq + (der - izq) * (v - piso) / (1 - piso)  # noqa: E731
    base = arriba + alto_fila * len(filas)
    notas = []
    if marcados and lecciones and lecciones.get("con_lecciones"):
        notas.append(t["nota"].format(c=lecciones["con_lecciones"], t=lecciones["respuestas"]))
    if exactas:                   # SARA no responde solo con modelos: que el gráfico lo diga
        notas.append(t["exactas"].format(k=exactas, n=n))
    alto = base + (42 + 20 * len(notas) if notas else 38)
    titulo = titulo_grafico(filas, n, idioma)
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{ancho}" height="{alto}" viewBox="0 0 {ancho} {alto}" '
         f'font-family="system-ui, -apple-system, Segoe UI, sans-serif" role="img" aria-label="{_esc(titulo)}">',
         f'<rect width="{ancho}" height="{alto}" fill="#ffffff"/>',
         f'<text x="24" y="32" font-size="15" fill="#191919">{_esc(titulo)}</text>',
         f'<text x="24" y="54" font-size="13" fill="#666666">{_esc((t["demo"] if demo else "") + t["n"].format(n=n))}</text>',
         f'<text x="24" y="72" font-size="13" fill="#666666">{_esc(t["clave"])}</text>']
    for v in marcas:
        p.append(f'<line x1="{x(v):.1f}" y1="{arriba - 6}" x2="{x(v):.1f}" y2="{base}" stroke="#e7e7e7" stroke-width="1"/>')
        etiqueta = f"{v * 100:.0f} %" if idioma == "es" else f"{v * 100:.0f}%"
        p.append(f'<text x="{x(v):.1f}" y="{base + 20}" font-size="12" fill="#666666" text-anchor="middle">{etiqueta}</text>')
    p.append(f'<line x1="{izq}" y1="{base}" x2="{der}" y2="{base}" stroke="#c2c2c2" stroke-width="1"/>')
    for i, f in enumerate(filas):
        y = arriba + alto_fila * i + alto_fila / 2
        destacado = f["sistema"] == SARA
        color = "#257de0" if destacado else "#8a8a8a"
        nombre = t.get(f["sistema"], f["sistema"]) + (" †" if f["sistema"] in marcados else "")
        peso = ' font-weight="600"' if destacado else ""
        p.append(f'<text x="{izq - 14}" y="{y + 5:.1f}" font-size="15" fill="#191919" text-anchor="end"{peso}>{_esc(nombre)}</text>')
        bajo, alto_ic = f["ic95"]
        p.append(f'<line x1="{x(bajo):.1f}" y1="{y:.1f}" x2="{x(alto_ic):.1f}" y2="{y:.1f}" stroke="{color}" '
                 f'stroke-width="2" stroke-linecap="round"/>')
        p.append(f'<circle cx="{x(f["tasa"]):.1f}" cy="{y:.1f}" r="6" fill="{color}" stroke="#ffffff" stroke-width="2"/>')
        if destacado:             # solo la cifra que se cita; las demás se leen en el eje
            valor = f"{f['tasa'] * 100:.0f} %" if idioma == "es" else f"{f['tasa'] * 100:.0f}%"
            p.append(f'<text x="{min(x(alto_ic) + 12, ancho - 8):.1f}" y="{y + 4.5:.1f}" font-size="13" '
                     f'fill="#191919"{peso}>{valor}</text>')
    for i, nota in enumerate(notas):
        p.append(f'<text x="24" y="{base + 48 + 20 * i}" font-size="13" fill="#666666">{_esc(nota)}</text>')
    p.append("</svg>")
    return "\n".join(p) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Uso: python -m experimento.analizar <carpeta de resultados>")
        sys.exit(2)
    print(linea_resumen(analizar(sys.argv[1])))
