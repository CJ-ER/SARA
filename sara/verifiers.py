"""Comprobaciones deterministas.

Lo que se puede comprobar con exactitud no se deja a la opinión de ningún modelo: si la
petición pide una cuenta, el día de la semana de una fecha, los días entre dos fechas, cuántas
veces aparece una letra en una palabra o cuál de dos números es mayor, SARA calcula el resultado
exacto y lo compara con cada propuesta y con la conclusión de la jueza.

Una comprobación puede confirmar un error por sí sola y la jueza debe darle la razón, así que
cada una solo actúa cuando la petición es inequívoca, y solo da un veredicto cuando la respuesta
también lo es. Ante la duda no dice nada («indeterminada»): es preferible no comprobar a
comprobar mal.
"""

from __future__ import annotations

import ast
import math
import operator
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Callable

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

# «−» (U+2212) es el signo menos tipográfico: también es una resta.
_CARACTERES = re.compile(r"[0-9\s\.,\+\-−\*/\(\)\^×x·÷%]+")


def _normalizar_expresion(expr: str) -> str:
    expr = expr.replace("×", "*").replace("·", "*").replace("÷", "/").replace("^", "**").replace("−", "-")
    expr = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", expr)
    expr = re.sub(r"(?<=\d),(?=\d)", ".", expr)  # coma decimal
    return expr.strip()


def _valor(nodo: ast.AST) -> Fraction:
    if isinstance(nodo, ast.Expression):
        return _valor(nodo.body)
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, (int, float)) and not isinstance(nodo.value, bool):
        return Fraction(str(nodo.value))
    if isinstance(nodo, ast.UnaryOp) and isinstance(nodo.op, (ast.USub, ast.UAdd)):
        v = _valor(nodo.operand)
        return -v if isinstance(nodo.op, ast.USub) else v
    if isinstance(nodo, ast.BinOp):
        izq, der = _valor(nodo.left), _valor(nodo.right)
        if isinstance(nodo.op, ast.Pow):
            if der.denominator != 1 or abs(der) > 64 or abs(izq) > 10**12:
                raise ValueError("Potencia fuera de rango")
            return izq ** int(der)
        op = _OPS.get(type(nodo.op))
        if op is None:
            raise ValueError("Operación no permitida")
        if isinstance(nodo.op, (ast.Div, ast.FloorDiv, ast.Mod)) and der == 0:
            raise ZeroDivisionError("División por cero")
        resultado = op(izq, der)
        return Fraction(resultado)
    raise ValueError("Expresión no permitida")


def calcular(expr: str) -> Fraction:
    expr = _normalizar_expresion(expr)
    if len(expr) > 200:
        raise ValueError("Expresión demasiado larga")
    return _valor(ast.parse(expr, mode="eval"))


def _calculable(expr: str) -> bool:
    try:
        calcular(expr)
        return True
    except Exception:
        return False


def _plano(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar palabras."""
    return "".join(c for c in unicodedata.normalize("NFD", (texto or "").lower()) if unicodedata.category(c) != "Mn")


def _palabras(texto: str) -> list[str]:
    return re.findall(r"[a-z]+", _plano(texto))


# ------------------------------------------------------------------------------ cuentas
# Palabras que solo enmarcan la pregunta: «¿Cuánto es …?», «Calcula el resultado de …», «What is …?».
_ENMARCADO = frozenset("""
cuanto cuantos es son da dan vale valen sale salen calcula calcular calcule calculad calculame calculas
resuelve resolver evalua evaluar opera dime me puedes podrias el la lo los las de del resultado que cual
valor operacion expresion siguiente esta este cuenta haz hazme exacto exacta exactamente por favor
what s is compute calculate evaluate solve work out please how much the result of value this following
expression can you could tell exactly equals
""".split())

# Una orden explícita justo antes de la cuenta: «Calcula 646 × 294 − 1515 + 648. Responde…».
_PISTA_CUENTA = re.compile(
    r"(?i)(?:\bcalcul(?:a|ar|e|ad|as)\b|\bcu[aá]nto\s+(?:es|son|da|dan|vale|valen|sale)\b|\bresultado\s+de\b"
    r"|\beval[uú]a\b|\bresuelve\b|\bcompute\b|\bcalculate\b|\bwhat\s+is\b|\bhow\s+much\s+is\b|\bwork\s+out\b)")

# Palabras que cambian lo que se pide (redondear, elevar, seguir operando…) o que traen otros números.
_MODIFICA = re.compile(
    r"\b(?:despues|luego|entonces|continuacion|then|afterwards|"
    r"multiplic\w*|divid\w*|sum\w*|anad\w*|add\w*|plus|minus|times|rest[aeo]\w*|subtract\w*|"
    r"eleva\w*|cuadrad\w*|cubo|cubic\w*|raiz|square\w*|cube\w*|root\w*|potencia|power|"
    r"redonde\w*|round\w*|aproxim\w*|approx\w*|trunca\w*|porcentaje|percent\w*|ciento|"
    r"modulo|remainder|cociente|quotient|factorial|logaritm\w*|log|seno|coseno|tangente|sine|cosine|tangent|"
    r"convert\w*|conviert\w*|binari\w*|binary|hexadecimal|octal|base|"
    r"doble|triple|mitad|half|double|twice|docena|dozen|"
    r"dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|veinte|treinta|cien|mil|millon\w*|"
    r"two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million\w*)\b")

# Justo después de la cuenta, estas palabras dicen que la operación sigue: «3 + 4 por el número de…».
_SIGUE = frozenset("por entre x mas menos times plus minus over divided multiplied elevado al a con with en in "
                   "sobre dividido multiplicado de of veces partido mod modulo".split())

# Número agrupado por miles o con tres decimales: «1.234» o «3,141» no se sabe qué es.
_AMBIGUO = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:[.,]\d{3})+(?![\d.,])")


def _parece_fecha(trozo: str) -> bool:
    for m in re.finditer(r"\b(\d{1,4})([/.\-])(\d{1,2})\2(\d{1,4})\b", trozo):
        a, b, c = int(m.group(1)), int(m.group(3)), int(m.group(4))
        if len(m.group(1)) == 4 and 1 <= b <= 12 and 1 <= c <= 31:
            return True                                  # AAAA-MM-DD
        if len(m.group(4)) in (2, 4) and 1 <= min(a, b) <= 12 and max(a, b) <= 31:
            return True                                  # DD/MM/AAAA o MM/DD/AAAA
    return False


def _candidatas(peticion: str) -> list[tuple[int, str]]:
    salida = []
    for m in _CARACTERES.finditer(peticion):
        crudo = m.group(0)
        trozo = crudo.strip(" .,\n\t")
        if not re.search(r"\d", trozo):
            continue
        normal = _normalizar_expresion(trozo)
        if not re.search(r"\d\s*(\*\*|[\+\-\*/%])\s*[\d\(]", normal):
            continue
        salida.append((m.start() + crudo.index(trozo), trozo))
    return salida


def _cuenta_valida(trozo: str) -> bool:
    return ("%" not in trozo and not _parece_fecha(trozo) and not _AMBIGUO.search(trozo)
            and _calculable(trozo))


def extraer_expresion(peticion: str) -> str | None:
    """Devuelve la cuenta que pide la petición, si la pide de forma inequívoca.

    Vale si la petición es solo la cuenta y palabras que la enmarcan («¿Cuánto es 17 × 24?»), o si
    la cuenta va justo detrás de una orden explícita («Calcula …») y nada más en la petición la
    modifica: ni otros números ni palabras como «redondea», «al cuadrado» o «después»."""
    if not peticion or len(peticion) > 4000:
        return None
    candidatas = [c for c in _candidatas(peticion) if _cuenta_valida(c[1])]
    if not candidatas:
        return None
    # 1. La petición es la cuenta.
    if len(peticion) <= 300:
        inicio, mejor = max(candidatas, key=lambda c: len(c[1]))
        resto = peticion[:inicio] + " " + peticion[inicio + len(mejor):]
        if not re.search(r"\d", resto) and all(p in _ENMARCADO for p in _palabras(resto)):
            return mejor
    # 2. Una orden explícita y la cuenta, sin nada que la modifique.
    for inicio, trozo in sorted(candidatas, key=lambda c: -len(c[1])):
        fin = inicio + len(trozo)
        previo = peticion[max(0, inicio - 40):inicio]
        pistas = list(_PISTA_CUENTA.finditer(previo))
        if not pistas:
            continue
        entre = previo[pistas[-1].end():]
        if re.search(r"\d", entre) or not all(p in _ENMARCADO for p in _palabras(entre)):
            continue
        fuera = peticion[:inicio] + " " + peticion[fin:]
        if re.search(r"\d", fuera) or _MODIFICA.search(_plano(fuera)):
            continue
        siguiente = _palabras(peticion[fin:fin + 30])
        if siguiente and siguiente[0] in _SIGUE:
            continue
        return trozo
    return None


def formatear(valor: Fraction) -> str:
    if valor.denominator == 1:
        return str(valor.numerator)
    decimal = float(valor)
    return f"{decimal:.10g} (= {valor.numerator}/{valor.denominator})"


_MILES = re.compile(r"^[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*$")


def _valores_posibles(token: str) -> set[Fraction]:
    """Los valores que puede significar un número escrito: «616.271» puede ser 616271 o 616,271."""
    token = token.strip()
    negativo = token.startswith("-")
    t = token.lstrip("-")
    variantes = set()
    if "." in t and "," in t:
        if t.rfind(",") > t.rfind("."):      # 1.234,5
            variantes.add(t.replace(".", "").replace(",", "."))
        else:                                # 1,234.5
            variantes.add(t.replace(",", ""))
    else:
        sep = "," if "," in t else "." if "." in t else ""
        if not sep:
            variantes.add(t)
        else:
            if t.count(sep) == 1:
                variantes.add(t.replace(sep, "."))   # decimal
            if _MILES.match(t):
                variantes.add(t.replace(sep, ""))    # separador de miles
    salida = set()
    for v in variantes:
        try:
            f = Fraction(v)
        except (ValueError, ZeroDivisionError):
            continue
        salida.add(-f if negativo else f)
    return salida


_NUMERO = re.compile(r"-?\d+(?:[\.,]\d+)*")


def _normalizar_texto(texto: str) -> str:
    """Escrituras de números que se leerían mal: «−22», «menos 22», «616 271», «616{,}271»."""
    t = (texto or "").replace("{,}", ",").replace("\\,", "").replace("\\!", "")
    t = re.sub(r"−\s?(?=\d)", "-", t)
    t = re.sub(r"[–—](?=\d)", "-", t)
    t = re.sub(r"(?i)\b(?:menos|minus|negativo|negative)\s+(?=\d)", "-", t)
    t = re.sub(r"(?<=\d)[    ](?=\d{3}\b)", "", t)
    return t


# «RESPUESTA: …», «**Respuesta final:** …», «Answer: …»
_LINEA_RESPUESTA = re.compile(
    r"(?im)^[\s>*_#\-]*(?:respuesta(?:\s+final)?|final\s+answer|answer)\s*[*_]*\s*[:：]\s*[*_]*\s*(.+?)\s*$")


def respuesta_declarada(texto: str) -> str | None:
    """La última línea «RESPUESTA: …» del texto, si la tiene."""
    lineas = _LINEA_RESPUESTA.findall(texto or "")
    if not lineas:
        return None
    valor = lineas[-1].strip(" *_`")
    return valor or None


def _decimales(v: Fraction) -> int | None:
    for d in range(0, 13):
        if (v * 10**d).denominator == 1:
            return d
    return None


def _terminante(v: Fraction) -> bool:
    d = v.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    return d == 1


def _redondeos(x: Fraction, d: int) -> set[Fraction]:
    signo = -1 if x < 0 else 1
    escala = abs(x) * 10**d
    return {Fraction(signo * math.floor(escala + Fraction(1, 2)), 10**d), Fraction(signo * math.floor(escala), 10**d)}


def _comparar(token: str, correcto: Fraction) -> str:
    """exacto | redondeo (válido) | aproximado (dudoso) | distinto."""
    valores = _valores_posibles(token)
    if correcto in valores:
        return "exacto"
    if correcto.denominator == 1:
        return "distinto"
    for v in valores:
        d = _decimales(v)
        if d is None or v not in _redondeos(correcto, d):
            continue
        if _terminante(correcto) and _decimales(correcto) <= 6:
            return "distinto"        # tiene un resultado exacto corto: redondearlo es equivocarse
        return "redondeo" if d >= 2 else "aproximado"
    return "distinto"


_CIENTIFICA = re.compile(r"(-?\d+(?:[.,]\d+)?)\s*(?:×|x|\*|·)\s*10\s*\^?\s*\{?\s*(-?\d+)|(-?\d+(?:[.,]\d+)?)[eE]([+-]?\d+)")


def _aproxima(trozo: str, correcto: Fraction) -> bool:
    """«1,8447 × 10^19» o «1.84e19»: una aproximación en notación científica que se acerca al resultado."""
    if correcto == 0:
        return False
    for m in _CIENTIFICA.finditer(trozo):
        mantisa, exponente = (m.group(1), m.group(2)) if m.group(1) is not None else (m.group(3), m.group(4))
        try:
            valor, potencia = Fraction(mantisa.replace(",", ".")), Fraction(10) ** int(exponente)
        except (ValueError, ZeroDivisionError, OverflowError):
            continue
        # La mantisa debe ser el resultado redondeado (o truncado) a las cifras que muestra.
        d = _decimales(valor)
        if d is not None and valor in _redondeos(correcto / potencia, d):
            return True
    return False


def comprobar_propuesta(texto: str, expresion: str, correcto: Fraction) -> tuple[str, str]:
    """Devuelve (veredicto, detalle) con veredicto en correcta | incorrecta | indeterminada."""
    if not texto:
        return "indeterminada", "Sin texto"
    texto = _normalizar_texto(texto)
    operandos = {v for tok in _NUMERO.findall(_normalizar_texto(expresion)) for v in _valores_posibles(tok)}

    def propio(tokens: list[str]) -> str | None:
        return next((tok for tok in tokens if not (_valores_posibles(tok) & operandos)), None)

    def mal(dado: str) -> tuple[str, str]:
        return "incorrecta", f"Cálculo determinista: {expresion.strip()} = {formatear(correcto)}; la propuesta da {dado}."

    declarada = respuesta_declarada(texto)
    if declarada is not None and _NUMERO.search(declarada):
        clases = [_comparar(tok, correcto) for tok in _NUMERO.findall(declarada)]
        if "exacto" in clases or "redondeo" in clases:
            return "correcta", f"La respuesta declarada coincide con el resultado exacto ({formatear(correcto)})."
        if "aproximado" in clases or _aproxima(declarada, correcto):
            return "indeterminada", "La respuesta declarada es un redondeo del resultado exacto."
        dado = propio(_NUMERO.findall(declarada.split("=")[-1])) or propio(_NUMERO.findall(declarada))
        if dado is None:
            return "indeterminada", "La respuesta declarada no da un resultado."
        return mal(dado)
    tokens = _NUMERO.findall(texto)
    clases = [_comparar(tok, correcto) for tok in tokens]
    if "exacto" in clases or "redondeo" in clases:
        return "correcta", f"La propuesta contiene el resultado correcto ({formatear(correcto)})."
    # Busca el número que la propuesta presenta como resultado.
    final = None
    for patron in (r"=\s*\**\s*(-?\d+(?:[\.,]\d+)*)", r"(?i)(?:resultado|respuesta|es)\s*:?\s*\**\s*(-?\d+(?:[\.,]\d+)*)"):
        encontrados = re.findall(patron, texto)
        if encontrados:
            final = encontrados[-1]
            break
    if final is None:
        resto = [tok for tok in tokens if not (_valores_posibles(tok) & operandos)]
        if resto:
            final = resto[-1]
    if final is None:
        return "indeterminada", "No se encuentra un resultado numérico en la propuesta."
    if _comparar(final, correcto) == "aproximado" or _aproxima(texto, correcto):
        return "indeterminada", "La propuesta da un redondeo del resultado exacto."
    return mal(final)


# ---------------------------------------------------------------------------- calendario
_MESES = {m: i + 1 for i, m in enumerate(
    ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
     "noviembre", "diciembre"])}
_MESES["setiembre"] = 9
_MESES.update({m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"])})
_NOMBRES_MES = "|".join(sorted(_MESES, key=len, reverse=True))
_FECHAS = (
    (re.compile(rf"(?i)\b(\d{{1,2}})\s+de\s+({_NOMBRES_MES})\s+(?:de|del)\s+(\d{{4}})\b"), (1, 2, 3)),
    (re.compile(rf"(?i)\b({_NOMBRES_MES})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b"), (2, 1, 3)),
    (re.compile(rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_NOMBRES_MES}),?\s+(\d{{4}})\b"), (1, 2, 3)),
)
_PIDE_DIA_SEMANA = re.compile(r"(?i)qu[eé]\s+d[ií]a\s+de\s+la\s+semana|(?:what|which)\s+day\s+of\s+the\s+week|what\s+weekday")
# Lo que convierte la pregunta en otra: «100 días después del…», «el martes siguiente», calendario juliano.
_RELATIVO = re.compile(r"\b(?:despues|antes|dentro|tras|siguiente|anterior|proxim\w*|ultim\w*|"
                       r"later|after|before|ago|next|previous|following|last|since|juliano|julian\w*|old\s+style)\b")
# «¿Cuántos días faltan…?»: la diferencia entre fechas, sin ambigüedad.
_PIDE_DIFERENCIA = re.compile(
    r"(?i)cu[aá]ntos\s+d[ií]as\s+(?:faltan|quedan|han\s+pasado|pasaron|han\s+transcurrido|transcurrieron)\b"
    r"|how\s+many\s+days\s+(?:are\s+)?(?:left|remain(?:ing)?|until|till|have\s+passed|have\s+elapsed|since)\b")
# «¿Cuántos días hay entre…?»: hay quien cuenta solo los de en medio, así que ±1 no se da por error.
_PIDE_ENTRE = re.compile(r"(?i)cu[aá]ntos\s+d[ií]as\s+(?:hay|pasan|transcurren)\s+(?:entre|desde)"
                         r"|how\s+many\s+days\s+(?:are\s+there\s+)?(?:between|from)\b")
_DIAS_DUDOSOS = re.compile(r"(?i)\bincluid[oa]s?\b|\bincluyendo\b|\bambos\b|\binclusive\b|laborabl|h[aá]bil|festiv"
                           r"|business\s+days|working\s+days|weekdays|\bnaturales\b|\bhoras\b|\bhours\b")
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_DIAS_BUSCAR = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6,
                "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}


def _fechas(texto: str) -> list[tuple[date, tuple[int, int]]]:
    """Fechas completas escritas con el mes en letra, en orden de aparición, con su posición."""
    halladas: list[tuple[date, tuple[int, int]]] = []
    for patron, (i_dia, i_mes, i_anio) in _FECHAS:
        for m in patron.finditer(texto or ""):
            try:
                f = date(int(m.group(i_anio)), _MESES[m.group(i_mes).lower()], int(m.group(i_dia)))
            except (ValueError, KeyError):
                continue
            if all(not (m.start() < fin and ini < m.end()) for _, (ini, fin) in halladas):
                halladas.append((f, m.span()))
    return sorted(halladas, key=lambda x: x[1][0])


def _sin(texto: str, tramos: list[tuple[int, int]]) -> str:
    salida, pos = [], 0
    for ini, fin in sorted(tramos):
        salida.append(texto[pos:ini])
        pos = fin
    salida.append(texto[pos:])
    return " ".join(salida)


def _fecha_es(f: date) -> str:
    return f"{f.day} de {list(_MESES)[f.month - 1]} de {f.year}"


def _dias_mencionados(texto: str) -> set[int]:
    t = _plano(texto)
    return {_DIAS_BUSCAR[m.group(1)] for m in re.finditer(r"\b(" + "|".join(_DIAS_BUSCAR) + r")\b", t)}


def _enteros(trozo: str) -> list[int]:
    salida = []
    for tok in _NUMERO.findall(_normalizar_texto(trozo)):
        enteros = [int(v) for v in _valores_posibles(tok) if v.denominator == 1]
        if enteros:
            salida.append(enteros[0])
    return salida


def _juzgar_entero(texto: str, correcto: int, ajenos: set[int], que: str, resultado: str,
                   holgura: int = 0) -> tuple[str, str]:
    """Veredicto para respuestas que son un número entero (días, recuentos)."""
    frase = resultado[0].upper() + resultado[1:]
    declarada = respuesta_declarada(texto)
    if declarada is not None and _NUMERO.search(declarada):
        vals = _enteros(declarada)
        if correcto in vals:
            return "correcta", f"La respuesta declarada coincide con el {que} exacto ({resultado})."
        dado = next((v for v in vals if v not in ajenos), vals[0] if vals else None)
        if dado is None:
            return "indeterminada", "La respuesta declarada no da un número entero."
        if abs(dado - correcto) <= holgura:
            return "indeterminada", f"{frase}; la propuesta da {dado}, que puede ser otra forma de contar."
        return "incorrecta", f"{frase}; la propuesta da {dado}."
    vals = _enteros(texto or "")
    if correcto in vals:
        return "correcta", f"La propuesta contiene el {que} exacto ({resultado})."
    propios = {v for v in vals if v not in ajenos}
    if len(propios) == 1:
        dado = propios.pop()
        if abs(dado - correcto) <= holgura:
            return "indeterminada", f"{frase}; la propuesta da {dado}, que puede ser otra forma de contar."
        return "incorrecta", f"{frase}; la propuesta da {dado}."
    return "indeterminada", "No se puede saber qué número da la propuesta como respuesta."


@dataclass
class Comprobacion:
    """Algo que la petición pide y que se puede calcular con exactitud."""
    tipo: str                # calculo_determinista | calendario_determinista | recuento_determinista | comparacion_determinista
    resultado: str           # resultado exacto, en palabras
    error: str               # cómo se llama el error si una respuesta no coincide
    juzgar: Callable[[str], tuple[str, str]]


def _comprobacion_cuenta(peticion: str) -> Comprobacion | None:
    expr = extraer_expresion(peticion)
    if expr is None:
        return None
    try:
        correcto = calcular(expr)
    except Exception:
        return None
    return Comprobacion("calculo_determinista", formatear(correcto), "Resultado numérico incorrecto",
                        lambda texto: comprobar_propuesta(texto, expr, correcto))


def _comprobacion_dia_semana(peticion: str) -> Comprobacion | None:
    if not _PIDE_DIA_SEMANA.search(peticion or ""):
        return None
    fechas = _fechas(peticion)
    # Antes de 1583 no hay calendario gregoriano y la pregunta es ambigua.
    if len(fechas) != 1 or fechas[0][0].year < 1583:
        return None
    fuera = _sin(peticion, [fechas[0][1]])
    if re.search(r"\d", fuera) or _RELATIVO.search(_plano(fuera)):
        return None
    f = fechas[0][0]
    correcto = f.weekday()
    resultado = f"el {_fecha_es(f)} es {_DIAS[correcto]}"

    def juzgar(texto: str) -> tuple[str, str]:
        declarada = respuesta_declarada(texto)
        dias = _dias_mencionados(declarada if declarada is not None else texto)
        if not dias:
            return "indeterminada", "La propuesta no dice ningún día de la semana."
        if dias == {correcto}:
            return "correcta", f"Calendario exacto: {resultado}, como dice la propuesta."
        if len(dias) == 1:
            return "incorrecta", f"Calendario exacto: {resultado}; la propuesta dice {_DIAS[dias.pop()]}."
        return "indeterminada", "La propuesta menciona varios días de la semana."

    return Comprobacion("calendario_determinista", resultado, "Día de la semana incorrecto", juzgar)


def _comprobacion_dias_entre(peticion: str) -> Comprobacion | None:
    estricta = bool(_PIDE_DIFERENCIA.search(peticion or ""))
    if not estricta and not _PIDE_ENTRE.search(peticion or ""):
        return None
    if _DIAS_DUDOSOS.search(peticion):
        return None
    fechas = _fechas(peticion)
    if len(fechas) != 2 or min(f.year for f, _ in fechas) < 1583:
        return None
    if re.search(r"\d", _sin(peticion, [tramo for _, tramo in fechas])):
        return None
    (a, _), (b, _) = fechas
    correcto = abs((b - a).days)
    resultado = f"entre el {_fecha_es(a)} y el {_fecha_es(b)} hay {correcto} días"
    ajenos = {a.day, a.year, b.day, b.year}
    holgura = 0 if estricta else 1
    return Comprobacion("calendario_determinista", resultado, "Número de días incorrecto",
                        lambda texto: _juzgar_entero(texto, correcto, ajenos, "número de días", resultado, holgura))


_COMILLAS_A, _COMILLAS_C = "[«\"'“‘]", "[»\"'”’]"
_LETRA = (
    re.compile(rf"(?i)cu[aá]ntas\b.{{0,40}}?\bletra\s*{_COMILLAS_A}\s*(\w)\s*{_COMILLAS_C}.{{0,40}}?\b(?:en|de)\s+"
               rf"(?:la\s+palabra\s+)?{_COMILLAS_A}\s*(\w+)\s*{_COMILLAS_C}"),
    re.compile(rf"(?i)how\s+many\s+times\s+does\s+the\s+letter\s+{_COMILLAS_A}?\s*(\w)\s*{_COMILLAS_C}?\s+appear\s+in\s+"
               rf"(?:the\s+word\s+)?{_COMILLAS_A}\s*(\w+)\s*{_COMILLAS_C}"),
)


def _comprobacion_letras(peticion: str) -> Comprobacion | None:
    for patron in _LETRA:
        m = patron.search(peticion or "")
        if not m:
            continue
        letra, palabra = m.group(1).lower(), m.group(2).lower()
        if not letra.isalpha() or not palabra.isalpha():
            return None
        # «á» frente a «a», «ñ» frente a «n»: si la palabra tiene otra variante de la letra, es ambiguo.
        if any(c != letra and _plano(c) == _plano(letra) for c in palabra):
            return None
        correcto = palabra.count(letra)
        resultado = f"la letra «{letra}» aparece {correcto} {'vez' if correcto == 1 else 'veces'} en «{palabra}»"
        return Comprobacion("recuento_determinista", resultado, "Recuento de letras incorrecto",
                            lambda texto: _juzgar_entero(texto, correcto, set(), "recuento", resultado))
    return None


_NUM_SIMPLE = r"(-?\d+(?:[.,]\d+)?)"
_COMPARA = (
    re.compile(r"(?i)(?:qu[eé]|cu[aá]l)\s+(?:n[uú]mero\s+)?es\s+(mayor|menor|m[aá]s\s+grande|m[aá]s\s+peque[nñ]o)"
               rf"\s*[:,]?\s*(?:el\s+)?{_NUM_SIMPLE}\s+o\s+(?:el\s+)?{_NUM_SIMPLE}\s*\?"),
    re.compile(r"(?i)which\s+(?:number\s+)?is\s+(larger|bigger|greater|smaller|lower)\s*[:,]?\s*"
               r"(-?\d+(?:\.\d+)?)\s+or\s+(-?\d+(?:\.\d+)?)\s*\?"),
)


def _comprobacion_comparacion(peticion: str) -> Comprobacion | None:
    for patron in _COMPARA:
        m = patron.search(peticion or "")
        if not m:
            continue
        sentido, a_txt, b_txt = m.group(1), m.group(2), m.group(3)
        if _AMBIGUO.search(a_txt) or _AMBIGUO.search(b_txt):
            return None
        va, vb = _valores_posibles(a_txt), _valores_posibles(b_txt)
        if len(va) != 1 or len(vb) != 1:
            return None
        a, b = va.pop(), vb.pop()
        if a == b:
            return None
        mayor = _plano(sentido) in ("mayor", "mas grande", "larger", "bigger", "greater")
        if (a > b) == mayor:
            bueno, malo, v_bueno, v_malo = a_txt, b_txt, a, b
        else:
            bueno, malo, v_bueno, v_malo = b_txt, a_txt, b, a
        resultado = f"el {'mayor' if mayor else 'menor'} es {bueno}"

        def juzgar(texto: str) -> tuple[str, str]:
            declarada = respuesta_declarada(texto)
            trozo = declarada if declarada is not None else texto
            vals = {v for tok in _NUMERO.findall(_normalizar_texto(trozo)) for v in _valores_posibles(tok)}
            if v_bueno in vals and v_malo not in vals:
                return "correcta", f"Comparación exacta: {resultado}, como dice la propuesta."
            if v_malo in vals and v_bueno not in vals:
                return "incorrecta", f"Comparación exacta: {resultado}; la propuesta da {malo}."
            return "indeterminada", "No se puede saber cuál de los dos números elige la propuesta."

        return Comprobacion("comparacion_determinista", resultado, "Comparación de números incorrecta", juzgar)
    return None


def comprobaciones(peticion: str) -> list[Comprobacion]:
    """Todo lo que la petición pide y se puede calcular con exactitud (normalmente nada o una cosa)."""
    salida = []
    for fabrica in (_comprobacion_cuenta, _comprobacion_dia_semana, _comprobacion_dias_entre,
                    _comprobacion_letras, _comprobacion_comparacion):
        try:
            c = fabrica(peticion)
        except Exception:
            c = None
        if c is not None:
            salida.append(c)
    return salida


def comprobar(peticion: str, propuestas: list[dict]) -> list[dict]:
    """Comprueba todas las propuestas. Devuelve una lista de evidencias."""
    evidencias = []
    for c in comprobaciones(peticion):
        for p in propuestas:
            veredicto, detalle = c.juzgar(p.get("texto") or "")
            evidencias.append({
                "tipo": c.tipo,
                "propuesta": p["etiqueta"],
                "propuesta_id": p.get("id"),
                "veredicto": veredicto,
                "detalle": detalle,
                "resultado_correcto": c.resultado,
                "error": c.error,
            })
    return evidencias


def verificar_conclusion(peticion: str, conclusion: str) -> dict | None:
    """Compara la conclusión de la jueza con las comprobaciones exactas.

    Devuelve None si no hay nada que comprobar o si no se puede saber qué dice la conclusión."""
    for c in comprobaciones(peticion):
        veredicto, detalle = c.juzgar(conclusion or "")
        if veredicto != "indeterminada":
            return {"tipo": c.tipo, "veredicto": veredicto, "detalle": detalle, "resultado_correcto": c.resultado}
    return None


def _clave_respuesta(texto: str) -> tuple[str, object]:
    dias = _dias_mencionados(texto)
    if len(dias) == 1:
        return "dia", dias.pop()
    parte = _normalizar_texto(texto).split("=")[-1]
    numeros = _NUMERO.findall(parte)
    if numeros:
        return "numero", frozenset(_valores_posibles(numeros[0]))
    return "texto", " ".join(_palabras(texto))


def misma_respuesta(a: str, b: str) -> bool:
    """Dos respuestas breves dicen lo mismo: el mismo día, el mismo número o las mismas palabras."""
    (tipo_a, va), (tipo_b, vb) = _clave_respuesta(a), _clave_respuesta(b)
    if tipo_a != tipo_b:
        return False
    if tipo_a == "numero":
        return bool(va & vb)
    return bool(va) and va == vb


def acuerdo(textos: list[str]) -> tuple[int, int] | None:
    """(tamaño del grupo mayor, total) si todas las respuestas declaran una línea «RESPUESTA:»."""
    declaradas = [respuesta_declarada(t) for t in textos]
    if len(declaradas) < 2 or any(d is None for d in declaradas):
        return None
    grupos: list[list[str]] = []
    for d in declaradas:
        for g in grupos:
            if misma_respuesta(g[0], d):
                g.append(d)
                break
        else:
            grupos.append([d])
    return max(len(g) for g in grupos), len(declaradas)
