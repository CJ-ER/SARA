"""Logs estructurados (JSON por línea) con ocultación de secretos."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import re
import sys
from pathlib import Path

_PATRONES_SECRETO = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9_\-\.]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
]


def _valores_secretos() -> list[str]:
    valores = []
    for clave, valor in os.environ.items():
        if valor and len(valor) >= 8 and any(t in clave.upper() for t in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            valores.append(valor)
    return valores


def ocultar_secretos(texto: str) -> str:
    if not texto:
        return texto
    for valor in _valores_secretos():
        texto = texto.replace(valor, "***")
    for patron in _PATRONES_SECRETO:
        texto = patron.sub(lambda m: (m.group(1) if m.groups() else "") + "***", texto)
    return texto


class FormatoJSON(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        datos = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "nivel": record.levelname,
            "modulo": record.name,
            "mensaje": record.getMessage(),
        }
        extra = getattr(record, "datos", None)
        if isinstance(extra, dict):
            datos.update(extra)
        if record.exc_info:
            datos["excepcion"] = self.formatException(record.exc_info)
        return ocultar_secretos(json.dumps(datos, ensure_ascii=False, default=str))


class FormatoConsola(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<7} {record.getMessage()}"
        extra = getattr(record, "datos", None)
        if isinstance(extra, dict) and extra:
            base += "  " + " ".join(f"{k}={v}" for k, v in extra.items())
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return ocultar_secretos(base)


_configurado = False


def configurar(ruta_logs: Path | None, nivel: str = "INFO", consola: bool = True) -> None:
    global _configurado
    raiz = logging.getLogger("sara")
    if _configurado:
        return
    raiz.setLevel(nivel)
    raiz.propagate = False
    if consola:
        try:  # consola de Windows con tildes
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(FormatoConsola())
        raiz.addHandler(h)
    if ruta_logs is not None:
        ruta_logs.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            ruta_logs / "sara.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(FormatoJSON())
        raiz.addHandler(fh)
    _configurado = True


def log(nombre: str) -> logging.Logger:
    return logging.getLogger(f"sara.{nombre}")


def evento(logger: logging.Logger, mensaje: str, nivel: int = logging.INFO, **datos) -> None:
    logger.log(nivel, mensaje, extra={"datos": datos})
