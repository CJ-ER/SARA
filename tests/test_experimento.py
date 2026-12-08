"""Pruebas del experimento: banco verificable, corrección automática y estadística."""
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from experimento import analizar as A  # noqa: E402
from experimento import preguntas as P  # noqa: E402


def _fecha(texto: str) -> date:
    d, mes, a = re.search(r"(\d+) de (\w+) de (\d{4})", texto).groups()
    return date(int(a), P.MESES.index(mes) + 1, int(d))


def _zeller(d: date) -> str:
    """Día de la semana por la congruencia de Zeller: no usa datetime.weekday()."""
    q, m, a = d.day, d.month, d.year
    if m < 3:
        m, a = m + 12, a - 1
    h = (q + 13 * (m + 1) // 5 + a % 100 + (a % 100) // 4 + (a // 100) // 4 + 5 * (a // 100)) % 7
    return ["sábado", "domingo", "lunes", "martes", "miércoles", "jueves", "viernes"][h]


class TestBanco(unittest.TestCase):
    def setUp(self):
        self.banco = P.banco()

    def test_forma(self):
        self.assertEqual(len(self.banco), 60)
        self.assertEqual(len({q["id"] for q in self.banco}), 60)
        for cat in P.CATEGORIAS:
            self.assertEqual(sum(q["categoria"] == cat for q in self.banco), 10, cat)
        self.assertEqual(self.banco, P.banco())                       # misma semilla, mismo banco
        self.assertNotEqual(self.banco, P.banco(semilla=1))
        for q in self.banco:
            self.assertIn("RESPUESTA:", q["peticion"])

    def test_respuestas_comprobadas_por_otro_camino(self):
        for q in self.banco:
            texto, esp = q["pregunta"], q["esperado"]
            if q["categoria"] == "aritmetica":
                a, b, c, d = map(int, re.findall(r"\d+", texto))
                self.assertEqual(esp, str(a * b - c + d))
            elif q["categoria"] == "letras":
                letra, palabra = re.search(r"letra «(.)» en la palabra «(\w+)»", texto).groups()
                self.assertEqual(esp, str(sum(1 for c in palabra if c == letra)))
            elif q["categoria"] == "dia_semana":
                self.assertEqual(esp, _zeller(_fecha(texto)))
            elif q["categoria"] == "dias_entre":
                d1, d2 = [date(int(a), P.MESES.index(m) + 1, int(d))
                          for d, m, a in re.findall(r"(\d+) de (\w+) de (\d{4})", texto)]
                self.assertEqual(esp, str(d2.toordinal() - d1.toordinal()))
            elif q["categoria"] == "decimales":
                nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+,\d+", texto)]
                valor = max(nums) if "mayor" in texto else nums[0] - nums[1]
                self.assertAlmostEqual(float(esp.replace(",", ".")), valor, places=9)
        razonamiento = [q["esperado"] for q in self.banco if q["categoria"] == "razonamiento"]
        self.assertEqual(razonamiento, ["0,15", "0,2", "5", "7", "47", "29", "48", "20", "240", "80"])

    def test_el_banco_del_primer_experimento_no_cambia(self):
        guardado = Path(__file__).resolve().parent.parent / "experimento" / "resultados" / "20261208-0100" / "preguntas.json"
        if guardado.exists():
            self.assertEqual(P.banco(10, P.SEMILLA_CLASICA), json.loads(guardado.read_text(encoding="utf-8")))

    def test_banco_nuevo_sin_preguntas_repetidas(self):
        nuevo = P.banco(10, 20261209)
        clasicas = {q["pregunta"] for q in self.banco}
        self.assertFalse([q["pregunta"] for q in nuevo if q["pregunta"] in clasicas])
        self.assertEqual(len({q["pregunta"] for q in nuevo}), 60)
        for q in nuevo:
            texto, esp = q["pregunta"], P.a_fraccion(q["esperado"], Fraction(0))
            if q["categoria"] == "letras":
                letra, palabra = re.search(r"letra «(.)» en la palabra «(\w+)»", texto).groups()
                self.assertEqual(esp, sum(1 for c in palabra if c == letra))
            elif q["categoria"] == "razonamiento":
                nums = [Fraction(x.replace(",", ".")) for x in re.findall(r"\d+(?:,\d+)?", texto)]
                if "más que" in texto:                       # x + (x + d) = total, buscando x céntimo a céntimo
                    total, dif = nums
                    self.assertEqual([Fraction(c, 100) for c in range(0, 1000) if Fraction(c, 100) * 2 + dif == total], [esp])
                elif "tardan" in texto:                     # cada una hace una pieza en k minutos
                    k, _, _, m, _ = nums
                    self.assertEqual(esp, k * (m / m) * (m / m))
                elif "duplica" in texto:                    # hacia atrás: cada paso divide entre dos
                    total, superficie, pasos = nums[0], Fraction(1), 0
                    objetivo = Fraction(1, 4) if "cuarta" in texto else Fraction(1, 2)
                    while superficie > objetivo:
                        superficie, pasos = superficie / 2, pasos + 1
                    self.assertEqual(esp, total - pasos)
                elif "km/h" in texto:                       # tiempo total para una distancia cualquiera
                    v1, v2 = nums
                    d = v1 * v2
                    self.assertEqual(esp, 2 * d / (d / v1 + d / v2))
                else:                                       # dos pasos de porcentaje
                    precio, sube, baja = nums
                    self.assertEqual(esp, precio + precio * sube / 100 - (precio + precio * sube / 100) * baja / 100)

    def test_letras_sin_ambiguedad_de_tildes(self):
        for palabra, letra in P.PALABRAS + P.PALABRAS_NUEVAS:
            self.assertNotIn(letra.translate(str.maketrans("aeiou", "áéíóú")), palabra if letra in "aeiou" else "")


class TestCorreccion(unittest.TestCase):
    def num(self, texto, esperado):
        return P.puntuar(texto, {"tipo": "numero", "esperado": esperado})

    def test_formatos_de_numero(self):
        casos = [("Pasos...\nRESPUESTA: 48 km/h\nConfianza: alta", "48"), ("**RESPUESTA:** 0,15 €", "0,15"),
                 ("Respuesta final: 9.9", "9,9"), ("RESPUESTA: 270.123", "270123"), ("RESPUESTA: 270,123", "270123"),
                 ("RESPUESTA: 1 234", "1234"), ("RESPUESTA: 0,20 €", "0,2"), ("RESPUESTA: 1.234,5", "1234,5")]
        for texto, esperado in casos:
            r = self.num(texto, esperado)
            self.assertTrue(r["acierto"], texto)
            self.assertTrue(r["formato"], texto)

    def test_vale_la_ultima_respuesta_y_sin_formato_el_ultimo_numero(self):
        self.assertTrue(self.num("RESPUESTA: 40\nMe corrijo.\nRESPUESTA: 48", "48")["acierto"])
        r = self.num("La velocidad media es 48 km/h.", "48")
        self.assertTrue(r["acierto"])
        self.assertFalse(r["formato"])
        self.assertFalse(self.num("RESPUESTA: 50", "48")["acierto"])
        self.assertFalse(self.num("No lo sé.", "48")["acierto"])

    def test_decimal_no_se_confunde_con_miles(self):
        self.assertFalse(self.num("RESPUESTA: 9,11", "9,9")["acierto"])
        self.assertTrue(self.num("RESPUESTA: 1,234", "1,234")["acierto"])   # 1,234 es decimal si se espera decimal

    def test_dia_de_la_semana(self):
        dia = lambda t: P.puntuar(t, {"tipo": "dia_semana", "esperado": "miércoles"})  # noqa: E731
        self.assertTrue(dia("RESPUESTA: Miercoles")["acierto"])
        self.assertTrue(dia("Primero pensé en el martes. RESPUESTA: miércoles")["acierto"])
        self.assertFalse(dia("RESPUESTA: martes o miércoles")["acierto"])   # ambigua: no cuenta
        self.assertTrue(dia("Cae en miércoles.")["acierto"])


class TestEstadistica(unittest.TestCase):
    def test_wilson(self):
        bajo, alto = A.wilson(5, 10)
        self.assertAlmostEqual(bajo, 0.2366, places=3)
        self.assertAlmostEqual(alto, 0.7634, places=3)
        self.assertEqual(A.wilson(0, 0), (0.0, 0.0))
        self.assertAlmostEqual(A.wilson(0, 10)[1], 0.2775, places=3)

    def test_mcnemar(self):
        self.assertEqual(A.mcnemar_exacto(0, 0), 1.0)
        self.assertAlmostEqual(A.mcnemar_exacto(10, 0), 2 / 1024)
        self.assertAlmostEqual(A.mcnemar_exacto(3, 1), 0.625)

    def test_votacion(self):
        r = lambda *vals: {"esperado": "48", "modelos": {  # noqa: E731
            f"m{i}": {"fuente": "trabajadora", "valor": v} for i, v in enumerate(vals)}}
        self.assertTrue(A.acierta_votacion(r("48", "48", "40")))
        self.assertFalse(A.acierta_votacion(r("48", "40", "50")))      # empate a uno: fallo
        self.assertFalse(A.acierta_votacion(r("40", "40", "48")))
        self.assertTrue(A.acierta_votacion(r("48", None, "50", "48")))
        sola = {"esperado": "48", "modelos": {"j": {"fuente": "sola", "valor": "48"}}}
        self.assertFalse(A.acierta_votacion(sola))                     # la jueza no vota


class TestAnalisis(unittest.TestCase):
    def test_informe_completo(self):
        carpeta = Path(tempfile.mkdtemp(prefix="sara-exp-"))
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        banco = P.banco(por_categoria=2)
        (carpeta / "preguntas.json").write_text(json.dumps(banco), encoding="utf-8")
        (carpeta / "meta.json").write_text(json.dumps({"modelos": {"a": "Modelo A", "b": "Modelo B", "c": "Modelo C",
                                                                   "j": "Jueza J"}}), encoding="utf-8")
        with (carpeta / "respuestas.jsonl").open("w", encoding="utf-8") as f:
            for i, q in enumerate(banco):
                bien, mal = q["esperado"], "999999"
                modelos = {"a": {"fuente": "trabajadora", "valor": bien, "acierto": True, "formato": True, "texto": "x"},
                           "b": {"fuente": "trabajadora", "valor": bien if i % 2 else mal, "acierto": bool(i % 2),
                                 "formato": True, "texto": "x"},
                           "c": {"fuente": "trabajadora", "valor": mal, "acierto": False, "formato": False, "texto": "x"},
                           "j": {"fuente": "sola", "valor": bien, "acierto": True, "formato": True, "texto": "x"}}
                f.write(json.dumps({"id": q["id"], "categoria": q["categoria"], "esperado": q["esperado"],
                                    "estado": "completada", "jueza_id": "j", "confianza": 0.8, "coste_sara_usd": 0.004,
                                    "duracion_sara_s": 30.0, "sara": {"acierto": i != 0, "formato": True},
                                    "modelos": modelos}) + "\n")
        res = A.analizar(carpeta)
        s = {f["sistema"]: f for f in res["sistemas"]}
        self.assertEqual(res["n_preguntas"], 12)
        self.assertEqual(s[A.SARA]["aciertos"], 11)
        self.assertEqual(s["Modelo A"]["aciertos"], 12)
        self.assertEqual(s["Modelo B"]["aciertos"], 6)
        self.assertEqual(s[A.VOTACION]["aciertos"], 6)                 # con B fallando, 1-1-1 o 2-1
        self.assertEqual(s[A.ALGUNA]["aciertos"], 12)
        self.assertIn(res["mejor_individual"], ("Modelo A", "Jueza J"))
        for nombre in ("informe.md", "resumen.json", "grafico.svg", "grafico-en.svg"):
            self.assertTrue((carpeta / nombre).exists(), nombre)
        svg = (carpeta / "grafico.svg").read_text(encoding="utf-8")
        self.assertIn("<svg", svg)
        self.assertIn("SARA acertó 11 de 12: una menos que la mejor IA sola y 5 más que la votación", svg)
        self.assertEqual([f["id"] for f in res["fallos_sara"]], [banco[0]["id"]])
        self.assertIn("## Dónde falló SARA", (carpeta / "informe.md").read_text(encoding="utf-8"))
        self.assertEqual(svg.count(" %</text>"), len(A.escala(res["sistemas"])[1]) + 1)  # marcas + solo la cifra de SARA
        self.assertNotIn("†", svg)                    # sin base de datos no hay lecciones que declarar
        self.assertIn("SARA (con jueza)", (carpeta / "informe.md").read_text(encoding="utf-8"))
        self.assertEqual(res["modelos_solos"], ["Jueza J"])
        self.assertIsNone(res["comprobaciones"])          # ejecuciones anteriores a SARA 1.2: nota de siempre
        self.assertIn("no interviene", (carpeta / "informe.md").read_text(encoding="utf-8"))

    def test_comprobaciones_revision_y_calibracion(self):
        carpeta = Path(tempfile.mkdtemp(prefix="sara-exp-"))
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        banco = P.banco(por_categoria=2)
        (carpeta / "preguntas.json").write_text(json.dumps(banco), encoding="utf-8")
        (carpeta / "meta.json").write_text(json.dumps({"modelos": {"a": "Modelo A", "j": "Jueza J"}}), encoding="utf-8")
        with (carpeta / "respuestas.jsonl").open("w", encoding="utf-8") as f:
            for i, q in enumerate(banco):
                calculable = q["categoria"] != "razonamiento"
                ok = i != 11                                     # falla la última (razonamiento)
                f.write(json.dumps({
                    "id": q["id"], "categoria": q["categoria"], "esperado": q["esperado"], "estado": "completada",
                    "jueza_id": "j", "confianza": 0.95 if calculable else 0.6, "confianza_jueza": 0.9,
                    "comprobacion": ["calculo_determinista"] if calculable else [],
                    "revision_conclusion": ({"antes": {"veredicto": "incorrecta"}, "despues": {"veredicto": "correcta"}}
                                            if i == 0 else None),
                    "sara": {"acierto": ok, "formato": True},
                    "modelos": {"a": {"fuente": "trabajadora", "valor": "1", "acierto": i % 2 == 0, "formato": True, "texto": "x"},
                                "j": {"fuente": "sola", "valor": "1", "acierto": False, "formato": True, "texto": "x"}},
                }) + "\n")
        res = A.analizar(carpeta)
        c = res["comprobaciones"]
        self.assertEqual(c["preguntas"], 10)
        self.assertEqual(c["por_categoria"]["razonamiento"], {"con": 0, "n": 2})
        self.assertEqual(c["con"][A.SARA], {"aciertos": 10, "n": 10})
        self.assertEqual(c["sin"][A.SARA], {"aciertos": 1, "n": 2})
        self.assertEqual(c["revisiones_conclusion"], {"preguntas": 1, "corregidas": 1, "persisten": 0})
        self.assertAlmostEqual(res["brier"]["sara"], (10 * 0.05 ** 2 + 0.4 ** 2 + 0.6 ** 2) / 12)
        self.assertAlmostEqual(res["brier"]["jueza"], (11 * 0.1 ** 2 + 0.9 ** 2) / 12)
        texto = (carpeta / "informe.md").read_text(encoding="utf-8")
        self.assertIn("## Comprobaciones exactas", texto)
        self.assertIn("la corrigió en 1", texto)
        self.assertIn("actuaron en 10 de 12 preguntas", texto)
        self.assertIn("antes del ajuste de SARA", texto)
        self.assertIn("En «Problemas con trampa» no actúan", texto)
        self.assertNotIn("no interviene", texto)
        self.assertIn("lo hizo en 10 de 12 preguntas", (carpeta / "grafico.svg").read_text(encoding="utf-8"))
        self.assertIn("it did so in 10 of 12 questions", (carpeta / "grafico-en.svg").read_text(encoding="utf-8"))

    def test_lecciones_y_marca_en_el_grafico(self):
        carpeta = Path(tempfile.mkdtemp(prefix="sara-exp-"))
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        con = sqlite3.connect(carpeta / "sara-experimento.db")
        con.executescript("CREATE TABLE propuestas (tarea_id TEXT, modelo_id TEXT, version INTEGER, contexto_aplicado TEXT);"
                          "CREATE TABLE lecciones (modelo_id TEXT);")
        con.executemany("INSERT INTO propuestas VALUES (?, ?, ?, ?)", [
            ("t1", "a", 1, json.dumps({"lecciones": []})), ("t2", "a", 1, json.dumps({"lecciones": ["le1"]})),
            ("t2", "a", 2, json.dumps({"lecciones": ["le1"]})),          # corrección: no cuenta
            ("otra", "b", 1, json.dumps({"lecciones": ["le2"]})),       # tarea ajena a la ejecución
            ("t1", "b", 1, None)])
        con.execute("INSERT INTO lecciones VALUES ('a')")
        con.commit()
        con.close()
        lec = A._lecciones(carpeta, {"t1", "t2"}, {"a": "Modelo A", "b": "Modelo B"})
        self.assertEqual((lec["respuestas"], lec["con_lecciones"]), (3, 1))
        self.assertEqual(lec["por_modelo"]["Modelo A"], {"respuestas": 2, "con_lecciones": 1})
        self.assertEqual(lec["creadas"], {"Modelo A": 1})
        filas = [{"sistema": A.SARA, "aciertos": 9, "tasa": 0.9, "ic95": [0.6, 0.98]},
                 {"sistema": "Jueza J", "aciertos": 8, "tasa": 0.8, "ic95": [0.49, 0.94]}]
        svg = A.grafico(filas, 10, "es", marcados={"Jueza J"}, lecciones=lec)
        self.assertIn("Jueza J †", svg)
        self.assertIn("en 1 de 3 respuestas", svg)
        self.assertIn("SARA acertó 9 de 10: una más que la mejor IA sola", svg)
        self.assertIn("SARA got 8 of 10 right: as many as the best single model",
                      A.grafico([dict(filas[0], aciertos=8), filas[1]], 10, "en"))

    def test_escala_empieza_donde_los_datos(self):
        self.assertEqual(A.escala([{"ic95": [0.62, 0.9]}, {"ic95": [0.8, 1.0]}]),
                         (0.6, [0.6, 0.7, 0.8, 0.9, 1.0]))
        self.assertEqual(A.escala([{"ic95": [0.21, 0.5]}])[0], 0.0)    # datos repartidos: eje entero
        self.assertEqual(A.escala([{"ic95": [0.01, 0.3]}])[1], [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])


if __name__ == "__main__":
    unittest.main()
