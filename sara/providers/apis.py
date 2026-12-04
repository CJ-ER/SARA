"""Adaptadores de APIs reales.

- OpenAI-compatible (/chat/completions): OpenAI, OpenRouter, Cortecs, Mistral,
  Groq, DeepSeek, Ollama, LM Studio...
- Anthropic (/messages).
- Google Gemini (:generateContent).
"""

from __future__ import annotations

import re

from .base import ErrorProveedor, ModeloInfo, Proveedor
from .http import peticion_json


def _parametros(modelo: ModeloInfo, options: dict) -> tuple[int, float, float]:
    max_tokens = int(options.get("max_tokens") or modelo.limites.get("max_tokens_salida") or 1500)
    limite = modelo.limites.get("max_tokens_salida")
    if limite:
        max_tokens = min(max_tokens, int(limite))
    temperatura = float(options.get("temperatura", 0.4))
    timeout = float(options.get("timeout_s", 120))
    return max_tokens, temperatura, timeout


_PENSAMIENTO = re.compile(r"<think>.*?</think>", re.S | re.I)


class ProveedorOpenAI(Proveedor):
    tipo = "openai"

    def llamar(self, modelo: ModeloInfo, prompt: str, context: dict, options: dict) -> dict:
        fusionar = bool(self.ajustes.get("sin_system"))
        try:
            return self._llamar(modelo, prompt, context, options, fusionar)
        except ErrorProveedor as e:
            # Algunos modelos (p. ej. ciertas versiones de Gemma) no admiten instrucción de sistema:
            # se reintenta una vez con la instrucción dentro del mensaje del usuario.
            texto = str(e).lower()
            if (not fusionar and e.estado_http == 400 and context.get("sistema")
                    and any(k in texto for k in ("system", "instruction", "developer"))):
                return self._llamar(modelo, prompt, context, options, True)
            raise

    def _llamar(self, modelo: ModeloInfo, prompt: str, context: dict, options: dict, fusionar: bool) -> dict:
        url_base = self.ajustes.get("url_base", "").rstrip("/")
        max_tokens, temperatura, timeout = _parametros(modelo, options)
        mensajes = []
        if context.get("sistema") and fusionar:
            mensajes.append({"role": "user", "content": f"{context['sistema']}\n\n---\n\n{prompt}"})
        else:
            if context.get("sistema"):
                mensajes.append({"role": "system", "content": context["sistema"]})
            mensajes.append({"role": "user", "content": prompt})
        cuerpo = {
            "model": modelo.modelo_api,
            "messages": mensajes,
            "max_tokens": max_tokens,
            "temperature": temperatura,
        }
        cuerpo.update(self.ajustes.get("cuerpo_extra") or {})  # p. ej. preferencias de enrutado del proveedor
        cuerpo.update(modelo.parametros_extra or {})
        cabeceras = dict(self.ajustes.get("cabeceras") or {})
        if self.clave:
            cabeceras["Authorization"] = f"Bearer {self.clave}"
        datos = peticion_json(f"{url_base}/chat/completions", cuerpo, cabeceras, timeout)
        if datos.get("error"):
            err = datos["error"]
            codigo = err.get("code") if isinstance(err, dict) else None
            mensaje = err.get("message") if isinstance(err, dict) else str(err)
            tipo = "cuota" if codigo in (402, 429) else "error"
            raise ErrorProveedor(tipo, f"{mensaje}")
        opciones = datos.get("choices") or []
        if not opciones:
            raise ErrorProveedor("invalida", "La respuesta no contiene 'choices'")
        mensaje = opciones[0].get("message") or {}
        contenido = mensaje.get("content")
        if isinstance(contenido, list):  # algunos proveedores devuelven partes
            contenido = "".join(p.get("text", "") for p in contenido if isinstance(p, dict))
        contenido = _PENSAMIENTO.sub("", contenido or "").strip()  # razonamiento interno visible
        motivo_vacia = None
        if not contenido.strip():
            fin = opciones[0].get("finish_reason")
            if mensaje.get("reasoning") or fin == "length":
                motivo_vacia = (
                    "El modelo gastó los tokens razonando y no llegó a responder "
                    "(sube max_tokens o desactiva el razonamiento en parametros_extra)"
                )
        uso = datos.get("usage") or {}
        coste = uso.get("cost")  # OpenRouter devuelve lo que cobra de verdad por la llamada
        return {
            "texto": contenido,
            "tokens_entrada": uso.get("prompt_tokens"),
            "tokens_salida": uso.get("completion_tokens"),
            "coste_real": float(coste) if isinstance(coste, (int, float)) and not isinstance(coste, bool) else None,
            "modelo_reportado": datos.get("model"),
            "motivo_vacia": motivo_vacia,
            "metadatos": {"finish_reason": opciones[0].get("finish_reason"), "id_proveedor": datos.get("id")},
        }

    def listar_modelos(self, timeout: float = 20) -> list[str]:
        url_base = self.ajustes.get("url_base", "").rstrip("/")
        cabeceras = dict(self.ajustes.get("cabeceras") or {})
        if self.clave:
            cabeceras["Authorization"] = f"Bearer {self.clave}"
        datos = peticion_json(f"{url_base}/models", None, cabeceras, timeout, metodo="GET")
        return sorted(str(m.get("id")) for m in datos.get("data", []) if isinstance(m, dict))


class ProveedorAnthropic(Proveedor):
    tipo = "anthropic"

    def llamar(self, modelo: ModeloInfo, prompt: str, context: dict, options: dict) -> dict:
        url_base = self.ajustes.get("url_base", "https://api.anthropic.com/v1").rstrip("/")
        max_tokens, temperatura, timeout = _parametros(modelo, options)
        cuerpo = {
            "model": modelo.modelo_api,
            "max_tokens": max_tokens,
            "temperature": temperatura,
            "messages": [{"role": "user", "content": prompt}],
        }
        if context.get("sistema"):
            cuerpo["system"] = context["sistema"]
        cuerpo.update(modelo.parametros_extra or {})
        cabeceras = {"x-api-key": self.clave or "", "anthropic-version": "2023-06-01"}
        datos = peticion_json(f"{url_base}/messages", cuerpo, cabeceras, timeout)
        if datos.get("type") == "error":
            raise ErrorProveedor("error", str(datos.get("error")))
        texto = "".join(b.get("text", "") for b in datos.get("content", []) if b.get("type") == "text")
        uso = datos.get("usage") or {}
        return {
            "texto": texto,
            "tokens_entrada": uso.get("input_tokens"),
            "tokens_salida": uso.get("output_tokens"),
            "modelo_reportado": datos.get("model"),
            "metadatos": {"stop_reason": datos.get("stop_reason"), "id_proveedor": datos.get("id")},
        }


class ProveedorGemini(Proveedor):
    tipo = "gemini"

    def llamar(self, modelo: ModeloInfo, prompt: str, context: dict, options: dict) -> dict:
        url_base = self.ajustes.get("url_base", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        max_tokens, temperatura, timeout = _parametros(modelo, options)
        cuerpo: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperatura},
        }
        if context.get("sistema"):
            cuerpo["systemInstruction"] = {"parts": [{"text": context["sistema"]}]}
        cuerpo.update(modelo.parametros_extra or {})
        # La clave va en una cabecera, nunca en la URL (así no acaba en ningún log).
        cabeceras = {"x-goog-api-key": self.clave or ""}
        datos = peticion_json(f"{url_base}/models/{modelo.modelo_api}:generateContent", cuerpo, cabeceras, timeout)
        candidatos = datos.get("candidates") or []
        if not candidatos:
            bloqueo = (datos.get("promptFeedback") or {}).get("blockReason")
            if bloqueo:
                raise ErrorProveedor("error", f"Petición bloqueada por el proveedor: {bloqueo}")
            raise ErrorProveedor("invalida", "La respuesta no contiene candidatos")
        partes = (candidatos[0].get("content") or {}).get("parts") or []
        texto = "".join(p.get("text", "") for p in partes if not p.get("thought"))
        uso = datos.get("usageMetadata") or {}
        return {
            "texto": texto,
            "tokens_entrada": uso.get("promptTokenCount"),
            "tokens_salida": uso.get("candidatesTokenCount"),
            "modelo_reportado": datos.get("modelVersion"),
            "metadatos": {"finish_reason": candidatos[0].get("finishReason")},
        }
