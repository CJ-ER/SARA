"""Registro de auditoría encadenado.

Cada entrada guarda el hash de la anterior (como una cadena de bloques muy
simple). Si alguien modificara una entrada antigua directamente en el fichero
de la base de datos, la verificación detectaría la ruptura de la cadena.
Además, la tabla tiene triggers que impiden UPDATE y DELETE.

En la auditoría solo se guardan identificadores y metadatos, nunca el
contenido de las peticiones de los usuarios.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .db import BD
from .util import ahora_iso

GENESIS = "0" * 64


def _hash(prev: str, ts: str, actor: str, accion: str, objeto: str | None, detalle: str) -> str:
    bloque = json.dumps([prev, ts, actor, accion, objeto, detalle], ensure_ascii=False)
    return hashlib.sha256(bloque.encode("utf-8")).hexdigest()


class Auditoria:
    def __init__(self, bd: BD):
        self.bd = bd

    def registrar(self, actor: str, accion: str, objeto: str | None = None, **detalle: Any) -> str:
        detalle_txt = json.dumps(detalle, ensure_ascii=False, sort_keys=True, default=str)
        with self.bd.lock:
            prev = self.bd.escalar("SELECT hash FROM auditoria ORDER BY seq DESC LIMIT 1") or GENESIS
            ts = ahora_iso()
            h = _hash(prev, ts, actor, accion, objeto, detalle_txt)
            self.bd.ejecutar(
                "INSERT INTO auditoria(ts, actor, accion, objeto, detalle, hash_prev, hash) VALUES (?,?,?,?,?,?,?)",
                (ts, actor, accion, objeto, detalle_txt, prev, h),
            )
        return h

    def verificar(self) -> dict:
        with self.bd.lock:
            filas = self.bd.conn.execute(
                "SELECT seq, ts, actor, accion, objeto, detalle, hash_prev, hash FROM auditoria ORDER BY seq"
            ).fetchall()
        prev = GENESIS
        for f in filas:
            esperado = _hash(prev, f["ts"], f["actor"], f["accion"], f["objeto"], f["detalle"])
            if f["hash_prev"] != prev or f["hash"] != esperado:
                return {"ok": False, "entradas": len(filas), "primer_fallo": f["seq"]}
            prev = f["hash"]
        return {"ok": True, "entradas": len(filas), "ultimo_hash": prev}

    def listar(self, limite: int = 200, objeto: str | None = None) -> list[dict]:
        if objeto:
            return self.bd.todos(
                "SELECT * FROM auditoria WHERE objeto = ? ORDER BY seq DESC LIMIT ?", (objeto, limite)
            )
        return self.bd.todos("SELECT * FROM auditoria ORDER BY seq DESC LIMIT ?", (limite,))
