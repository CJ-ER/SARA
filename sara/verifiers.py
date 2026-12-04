"""Comprobaciones deterministas.

En matemáticas una comprobación automática vale más que una opinión: si la
petición es una operación aritmética, SARA calcula el resultado exacto y lo
compara con cada propuesta. El resultado se entrega a la jueza como evidencia
y puede confirmar un error por sí solo.
"""

from __future__ import annotations

import ast
import operator
import re
from fractions import Fraction

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_CARACTERES = re.compile(r"[0-9\s\.,\+\-\*/\(\)\^×x·÷%]+")


def _normalizar_expresion(expr: str) -> str:
    expr = expr.replace("×", "*").replace("·", "*").replace("÷", "/").replace("^", "**")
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


def extraer_expresion(peticion: str) -> str | None:
    """Devuelve la expresión aritmética si la petición es esencialmente una cuenta."""
    if not peticion or len(peticion) > 300:
        return None
    mejor = None
    for m in _CARACTERES.finditer(peticion):
        trozo = m.group(0).strip(" .,")
        if not re.search(r"\d", trozo):
            continue
        normal = _normalizar_expresion(trozo)
        if not re.search(r"\d\s*(\*\*|[\+\-\*/%])\s*[\d\(]", normal):
            continue
        if mejor is None or len(trozo) > len(mejor):
            mejor = trozo
    if mejor is None:
        return None
    resto = peticion.replace(mejor, " ")
    if len(re.sub(r"\s+", " ", resto).strip()) > 80:
        return None  # la cuenta es solo una parte de una petición más amplia
    try:
        calcular(mejor)
    except Exception:
        return None
    return mejor


def formatear(valor: Fraction) -> str:
    if valor.denominator == 1:
        return str(valor.numerator)
    decimal = float(valor)
    return f"{decimal:.10g} (= {valor.numerator}/{valor.denominator})"


def _valores_posibles(token: str) -> set[Fraction]:
    token = token.strip()
    negativo = token.startswith("-")
    t = token.lstrip("-")
    candidatos = set()
    variantes = {t}
    if "." in t and "," in t:
        if t.rfind(",") > t.rfind("."):
            variantes = {t.replace(".", "").replace(",", ".")}
        else:
            variantes = {t.replace(",", "")}
    elif "," in t:
        variantes = {t.replace(",", "."), t.replace(",", "")}
    elif t.count(".") > 1:
        variantes = {t.replace(".", "")}
    elif "." in t:
        variantes = {t, t.replace(".", "")}
    for v in variantes:
        try:
            f = Fraction(v)
            candidatos.add(-f if negativo else f)
        except (ValueError, ZeroDivisionError):
            pass
    return candidatos


_NUMERO = re.compile(r"-?\d+(?:[\.,]\d+)*")


def comprobar_propuesta(texto: str, expresion: str, correcto: Fraction) -> tuple[str, str]:
    """Devuelve (veredicto, detalle) con veredicto en correcta | incorrecta | indeterminada."""
    if not texto:
        return "indeterminada", "Sin texto"
    tokens = _NUMERO.findall(texto)
    tolerancia = abs(correcto) * Fraction(1, 10**6) if correcto.denominator != 1 else Fraction(0)
    for tok in tokens:
        for v in _valores_posibles(tok):
            if abs(v - correcto) <= tolerancia:
                return "correcta", f"La propuesta contiene el resultado correcto ({formatear(correcto)})."
    # Busca el número que la propuesta presenta como resultado.
    final = None
    for patron in (r"=\s*\**\s*(-?\d+(?:[\.,]\d+)*)", r"(?i)(?:resultado|respuesta|es)\s*:?\s*\**\s*(-?\d+(?:[\.,]\d+)*)"):
        encontrados = re.findall(patron, texto)
        if encontrados:
            final = encontrados[-1]
            break
    if final is None:
        operandos = set(_NUMERO.findall(expresion))
        resto = [t for t in tokens if t not in operandos]
        if resto:
            final = resto[-1]
    if final is None:
        return "indeterminada", "No se encuentra un resultado numérico en la propuesta."
    return (
        "incorrecta",
        f"Cálculo determinista: {expresion.strip()} = {formatear(correcto)}; la propuesta da {final}.",
    )


def comprobar(peticion: str, propuestas: list[dict]) -> list[dict]:
    """Comprueba todas las propuestas. Devuelve una lista de evidencias."""
    expr = extraer_expresion(peticion)
    if expr is None:
        return []
    try:
        correcto = calcular(expr)
    except Exception:
        return []
    evidencias = []
    for p in propuestas:
        veredicto, detalle = comprobar_propuesta(p.get("texto") or "", expr, correcto)
        evidencias.append({
            "tipo": "calculo_determinista",
            "propuesta": p["etiqueta"],
            "propuesta_id": p.get("id"),
            "veredicto": veredicto,
            "detalle": detalle,
            "resultado_correcto": formatear(correcto),
        })
    return evidencias
