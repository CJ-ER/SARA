"""Seguridad mínima (apartado 6.1): autenticación por token y límite de uso."""

from __future__ import annotations

import hmac
import threading
import time
from collections import deque


class Seguridad:
    def __init__(self, cfg):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._ventanas: dict[str, deque] = {}

    @property
    def requiere_token(self) -> bool:
        return bool(self.cfg.token)

    @staticmethod
    def _token_de(cabeceras) -> str:
        auth = cabeceras.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return (cabeceras.get("X-SARA-Token") or "").strip()

    def autorizado(self, cabeceras, admin: bool = False) -> bool:
        esperado = self.cfg.token_admin if admin else self.cfg.token
        if not esperado:
            return True  # modo local sin token (solo escucha en 127.0.0.1)
        recibido = self._token_de(cabeceras)
        if admin and not recibido:
            return False
        return bool(recibido) and hmac.compare_digest(recibido.encode(), esperado.encode())

    def permitir(self, clave: str) -> bool:
        """Ventana deslizante de 60 s por cliente."""
        limite = int(self.cfg["limites"]["peticiones_por_minuto"])
        ahora = time.monotonic()
        with self._lock:
            v = self._ventanas.setdefault(clave, deque())
            while v and ahora - v[0] > 60:
                v.popleft()
            if len(v) >= limite:
                return False
            v.append(ahora)
            return True
