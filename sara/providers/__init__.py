"""PROVIDERS: adaptadores de cada API o runtime con una interfaz común."""

from .base import Adaptador, ErrorProveedor, ModeloInfo, ModelResponse, Proveedor
from .registry import Registro

__all__ = ["Adaptador", "ErrorProveedor", "ModeloInfo", "ModelResponse", "Proveedor", "Registro"]
