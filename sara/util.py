"""Utilidades comunes: identificadores, fechas, hashes y extracción de JSON."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Any

TOMBSTONE = "[eliminado por política de retención]"


def nuevo_id(prefijo: str) -> str:
    """Identificador legible: prefijo + 12 caracteres aleatorios."""
    return f"{prefijo}_{uuid.uuid4().hex[:12]}"


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def ahora_iso() -> str:
    return ahora_utc().isoformat(timespec="milliseconds")


def sha256(texto: str) -> str:
    return hashlib.sha256((texto or "").encode("utf-8")).hexdigest()


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def loads(texto: str | None, defecto: Any = None) -> Any:
    if texto is None or texto == "":
        return defecto
    try:
        return json.loads(texto)
    except (TypeError, ValueError):
        return defecto


def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar palabras clave."""
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.lower()


def clamp(valor: float, minimo: float = 0.0, maximo: float = 1.0) -> float:
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return minimo
    if valor != valor:  # NaN
        return minimo
    return max(minimo, min(maximo, valor))


_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


# Secuencia tras una barra invertida: \\uXXXX, una palabra (\\frac, \\nPaso...) o un carácter.
_SECUENCIA = re.compile(r"\\(u[0-9a-fA-F]{4}|[A-Za-z]+|.)", re.S)
# Órdenes de LaTeX que empiezan por n, r o t (letras que también son escapes de JSON válidos).
_LATEX_NRT = re.compile(
    r"(?:times|theta|text\w*|tfrac|tau|tanh?|to|top|triangle\w*|tilde|nabla|neq?|nu|not(?:in)?|newline"
    r"|right\w*|rho|rangle|rceil|rfloor)$"
)


def _reparar_escapes(texto: str) -> str:
    """Duplica las barras de LaTeX que algunos modelos dejan sin escapar dentro del JSON.

    \\( o \\int no son escapes válidos y rompen el JSON; \\frac o \\times sí lo son
    (salto de página, tabulador) y lo estropearían en silencio. Se respetan \\n, \\t,
    \\", \\\\ y \\uXXXX cuando no forman parte de una orden de LaTeX conocida.
    """
    def cambio(m: re.Match) -> str:
        s = m.group(1)
        if s in ('"', "\\", "/") or (len(s) == 5 and s[0] == "u" and all(c in "0123456789abcdefABCDEF" for c in s[1:])):
            return m.group(0)
        if s[0] in "bfnrt" and s.isalpha():
            if len(s) == 1:
                return m.group(0)
            if s[0] in "bf" or _LATEX_NRT.match(s):
                return "\\\\" + s
            return m.group(0)  # \\nPaso: salto de línea seguido de texto
        return "\\\\" + s
    return _SECUENCIA.sub(cambio, texto)


def _cargar_objeto(texto: str) -> dict | None:
    intentos = [texto]
    if "\\" in texto:
        intentos.append(_reparar_escapes(texto))
    for intento in intentos:
        try:
            valor = json.loads(intento)
        except ValueError:
            continue
        if isinstance(valor, dict):
            return valor
    return None


def extraer_json(texto: str) -> Any:
    """Extrae el primer objeto JSON de la salida de un modelo.

    Los modelos a veces envuelven el JSON en bloques de código, añaden texto
    antes y después o escriben LaTeX sin escapar dentro de las cadenas. Siempre
    se intenta antes el objeto más externo que cualquiera de los de dentro.
    Devuelve None si no hay un objeto JSON válido.
    """
    if not texto:
        return None
    candidatos = [m.group(1) for m in _FENCE.finditer(texto)]
    candidatos.append(texto)
    for candidato in candidatos:
        candidato = candidato.strip()
        valor = _cargar_objeto(candidato)
        if valor is not None:
            return valor
        # Busca el primer '{' que abra un objeto equilibrado.
        inicio = candidato.find("{")
        while inicio != -1:
            fin = _cierre_equilibrado(candidato, inicio)
            if fin != -1:
                valor = _cargar_objeto(candidato[inicio : fin + 1])
                if valor is not None:
                    return valor
            inicio = candidato.find("{", inicio + 1)
    return None


def _cierre_equilibrado(texto: str, inicio: int) -> int:
    profundidad = 0
    en_cadena = False
    escape = False
    for i in range(inicio, len(texto)):
        c = texto[i]
        if en_cadena:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                en_cadena = False
            continue
        if c == '"':
            en_cadena = True
        elif c == "{":
            profundidad += 1
        elif c == "}":
            profundidad -= 1
            if profundidad == 0:
                return i
    return -1


def palabras(texto: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", normalizar(texto)))


def similitud_jaccard(a: str, b: str) -> float:
    pa, pb = palabras(a), palabras(b)
    if not pa or not pb:
        return 0.0
    return len(pa & pb) / len(pa | pb)


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / (sxx ** 0.5 * syy ** 0.5)


def recortar(texto: str, n: int) -> str:
    texto = texto or ""
    return texto if len(texto) <= n else texto[: n - 1] + "…"
