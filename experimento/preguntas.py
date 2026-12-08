"""Banco de preguntas del experimento y corrección automática de las respuestas.

Todas las respuestas correctas las calcula el propio código (no se escriben a mano), así
que el banco se puede regenerar y comprobar. Las preguntas son de tipos en los que los
modelos de lenguaje se equivocan con cierta frecuencia y cuya respuesta se puede verificar
sin ambigüedad: aritmética de varios pasos, contar letras, calendario, decimales y problemas
de razonamiento con trampa clásica.

Solo biblioteca estándar.
"""
from __future__ import annotations

import random
import re
import unicodedata
from datetime import date, timedelta
from fractions import Fraction

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
CATEGORIAS = {
    "aritmetica": "Aritmética de varios pasos",
    "letras": "Contar letras",
    "dia_semana": "Día de la semana de una fecha",
    "dias_entre": "Días entre dos fechas",
    "decimales": "Comparar y restar decimales",
    "razonamiento": "Problemas con trampa",
}
INSTRUCCION = ("\n\nRazona paso a paso de forma breve. Incluye una línea con este formato exacto: "
               "RESPUESTA: {que}. Escribe los números sin separador de miles y usa la coma para los decimales.")


# ----------------------------------------------------------------------------- formato
def fmt_num(x) -> str:
    """Número en formato español sin separador de miles: 1234,5 · 0,15 · 48."""
    f = Fraction(x)
    if f.denominator == 1:
        return str(f.numerator)
    texto = f"{float(f):.6f}".rstrip("0").rstrip(".")
    return texto.replace(".", ",")


def fmt_fecha(d: date) -> str:
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


# ----------------------------------------------------------------------------- generadores
def _aritmetica(rng: random.Random, n: int) -> list[dict]:
    salida = []
    for _ in range(n):
        a, b = rng.randint(123, 987), rng.randint(123, 987)
        c, d = rng.randint(1000, 9999), rng.randint(100, 999)
        salida.append({"enunciado": f"Calcula {a} × {b} − {c} + {d}.", "esperado": a * b - c + d,
                       "tipo": "numero", "que": "<solo el resultado>"})
    return salida


PALABRAS = [("ferrocarrilero", "r"), ("desoxirribonucleico", "i"), ("anticonstitucionalmente", "n"),
            ("electroencefalografista", "e"), ("esternocleidomastoideo", "o"), ("contrarrevolucionario", "r"),
            ("paralelepípedo", "e"), ("otorrinolaringólogo", "r"), ("hipopotomonstrosesquipedaliofobia", "o"),
            ("caleidoscopio", "o")]


def _letras(rng: random.Random, n: int) -> list[dict]:
    salida = []
    for palabra, letra in PALABRAS[:n]:
        # La letra contada no aparece con tilde en la palabra: no hay duda sobre qué cuenta.
        assert not any(_sin_tildes(c) == letra and c != letra for c in palabra), palabra
        salida.append({"enunciado": f"¿Cuántas veces aparece la letra «{letra}» en la palabra «{palabra}»?",
                       "esperado": palabra.count(letra), "tipo": "numero", "que": "<solo el número>"})
    return salida


def _fecha_aleatoria(rng: random.Random, desde: date, hasta: date) -> date:
    return desde + timedelta(days=rng.randint(0, (hasta - desde).days))


def _dia_semana(rng: random.Random, n: int) -> list[dict]:
    salida = []
    for _ in range(n):
        d = _fecha_aleatoria(rng, date(1800, 1, 1), date(2099, 12, 31))
        salida.append({"enunciado": f"¿Qué día de la semana fue (o será) el {fmt_fecha(d)}?",
                       "esperado": DIAS[d.weekday()], "tipo": "dia_semana", "que": "<solo el día de la semana>"})
    return salida


def _dias_entre(rng: random.Random, n: int) -> list[dict]:
    salida = []
    for _ in range(n):
        d1 = _fecha_aleatoria(rng, date(2023, 1, 1), date(2027, 12, 31))
        d2 = d1 + timedelta(days=rng.randint(40, 500))
        salida.append({"enunciado": f"Si hoy es {fmt_fecha(d1)}, ¿cuántos días faltan para el {fmt_fecha(d2)}?",
                       "esperado": (d2 - d1).days, "tipo": "numero", "que": "<solo el número de días>"})
    return salida


def _par_decimales(rng: random.Random) -> tuple[Fraction, Fraction]:
    """x con dos decimales e y con uno, con y > x aunque «parezca» menor (9,11 frente a 9,9)."""
    entero = rng.randint(1, 20)
    k = rng.choice([v for v in range(11, 90) if v % 10])
    x = entero + Fraction(k, 100)
    y = entero + Fraction(rng.randint(k // 10 + 1, 9), 10)
    return x, y


def _decimales(rng: random.Random, n: int) -> list[dict]:
    salida = []
    for i in range(n):
        x, y = _par_decimales(rng)
        if i % 2 == 0:
            a, b = (x, y) if rng.random() < 0.5 else (y, x)
            salida.append({"enunciado": f"¿Qué número es mayor: {fmt_num(a)} o {fmt_num(b)}?",
                           "esperado": y, "tipo": "numero", "que": "<solo el número mayor>"})
        else:
            salida.append({"enunciado": f"Calcula {fmt_num(y)} − {fmt_num(x)}.",
                           "esperado": y - x, "tipo": "numero", "que": "<solo el resultado>"})
    return salida


def _razonamiento(rng: random.Random, n: int) -> list[dict]:
    items = [
        ("Un cuaderno y un lápiz cuestan 1,30 € en total. El cuaderno cuesta 1,00 € más que el lápiz. "
         "¿Cuánto cuesta el lápiz, en euros?", (Fraction(130, 100) - 1) / 2),
        ("Una taza y un plato cuestan 2,40 € en total. La taza cuesta 2,00 € más que el plato. "
         "¿Cuánto cuesta el plato, en euros?", (Fraction(240, 100) - 2) / 2),
        ("Si 5 máquinas tardan 5 minutos en fabricar 5 piezas, ¿cuántos minutos tardarán 100 máquinas en fabricar "
         "100 piezas?", 5),
        ("Si 7 impresoras tardan 7 minutos en imprimir 7 carteles, ¿cuántos minutos tardarán 70 impresoras en "
         "imprimir 70 carteles?", 7),
        ("Una mancha de algas duplica su superficie cada día. Si tarda 48 días en cubrir todo el estanque, "
         "¿cuántos días tarda en cubrir la mitad del estanque?", 47),
        ("Un cultivo de bacterias duplica su tamaño cada hora y llena un frasco en 30 horas. ¿Cuántas horas "
         "tarda en llenar la mitad del frasco?", 29),
        ("Un coche va de A a B a 60 km/h y vuelve de B a A por el mismo camino a 40 km/h. ¿Cuál es su velocidad "
         "media en el viaje completo, en km/h?", 48),
        ("Una ciclista sube un puerto a 15 km/h y lo baja por la misma carretera a 30 km/h. ¿Cuál es su velocidad "
         "media en el recorrido completo, en km/h?", 20),
        ("Un artículo cuesta 250 €. Su precio sube un 20 % y después baja un 20 %. ¿Cuánto cuesta al final, "
         "en euros?", 240),
        ("Un artículo cuesta 80 €. Su precio sube un 25 % y después baja un 20 %. ¿Cuánto cuesta al final, "
         "en euros?", 80),
    ]
    assert Fraction(2 * 60 * 40, 100) == 48 and Fraction(2 * 15 * 30, 45) == 20  # media armónica
    assert Fraction(250) * Fraction(6, 5) * Fraction(4, 5) == 240 and Fraction(80) * Fraction(5, 4) * Fraction(4, 5) == 80
    return [{"enunciado": e, "esperado": Fraction(v), "tipo": "numero", "que": "<solo el número>"} for e, v in items[:n]]


GENERADORES = {"aritmetica": _aritmetica, "letras": _letras, "dia_semana": _dia_semana,
               "dias_entre": _dias_entre, "decimales": _decimales, "razonamiento": _razonamiento}


def banco(por_categoria: int = 10, semilla: int = 20261208) -> list[dict]:
    """Banco determinista: con la misma semilla salen siempre las mismas preguntas."""
    rng = random.Random(semilla)
    preguntas = []
    for cat, gen in GENERADORES.items():
        for i, q in enumerate(gen(rng, por_categoria), 1):
            esperado = q["esperado"]
            preguntas.append({
                "id": f"{cat}-{i:02d}", "categoria": cat, "tipo": q["tipo"],
                "pregunta": q["enunciado"],
                "peticion": q["enunciado"] + INSTRUCCION.format(que=q["que"]),
                "esperado": esperado if isinstance(esperado, str) else fmt_num(esperado),
            })
    return preguntas


# ----------------------------------------------------------------------------- corrección
_RE_RESPUESTA = re.compile(r"respuesta(?:\s+final)?\s*\**\s*[:：]\s*\**\s*([^\n]+)", re.I)
_RE_NUMERO = re.compile(r"-?\d+(?:[.,   ]\d+)*")


def linea_respuesta(texto: str | None) -> str | None:
    """Lo que hay tras la ÚLTIMA «RESPUESTA:» del texto (admite **negritas** de Markdown)."""
    coincidencias = list(_RE_RESPUESTA.finditer(texto or ""))
    return coincidencias[-1].group(1).strip(" *_`") if coincidencias else None


def a_fraccion(token: str, esperado: Fraction) -> Fraction | None:
    t = token.replace("−", "-").replace(" ", "").replace(" ", "").replace(" ", "")
    entero_grande = esperado.denominator == 1 and abs(esperado) >= 1000
    if "," in t and "." in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        t = t.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in t:
        if t.count(",") > 1 or (entero_grande and re.fullmatch(r"-?\d{1,3}(,\d{3})+", t)):
            t = t.replace(",", "")
        else:
            t = t.replace(",", ".")
    elif "." in t:
        if t.count(".") > 1 or (entero_grande and re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t)):
            t = t.replace(".", "")
    try:
        return Fraction(t)
    except (ValueError, ZeroDivisionError):
        return None


def _dia(texto: str) -> str | None:
    norm = _sin_tildes(texto.lower())
    vistos = {d for d in DIAS if re.search(rf"\b{_sin_tildes(d)}\b", norm)}
    return vistos.pop() if len(vistos) == 1 else None


def puntuar(texto: str | None, pregunta: dict) -> dict:
    """Extrae la respuesta de un texto y dice si es correcta.

    Busca la línea «RESPUESTA:». Si no está, usa el último valor del final del texto y lo marca
    como «sin formato» (el informe cuenta cuántas veces pasa). La misma regla vale para todos.
    """
    linea = linea_respuesta(texto)
    formato = linea is not None
    zona = linea if formato else (texto or "")[-300:]
    if pregunta["tipo"] == "dia_semana":
        valor = _dia(zona) if formato else _dia_ultimo(zona)
        return {"valor": valor, "formato": formato, "acierto": valor == pregunta["esperado"]}
    esperado = Fraction(pregunta["esperado"].replace(",", "."))
    tokens = _RE_NUMERO.findall(zona)
    token = (tokens[0] if formato else tokens[-1]) if tokens else None
    valor = a_fraccion(token, esperado) if token else None
    acierto = valor is not None and abs(valor - esperado) <= max(Fraction(1, 10**9), abs(esperado) / 10**6)
    return {"valor": fmt_num(valor) if valor is not None else None, "formato": formato, "acierto": acierto}


def _dia_ultimo(texto: str) -> str | None:
    norm = _sin_tildes(texto.lower())
    ultimo, pos = None, -1
    for d in DIAS:
        for m in re.finditer(rf"\b{_sin_tildes(d)}\b", norm):
            if m.start() > pos:
                ultimo, pos = d, m.start()
    return ultimo
