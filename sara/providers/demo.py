"""Modelos simulados para el modo demostración.

NO son inteligencias artificiales: son simuladores deterministas que permiten
ver el recorrido completo de SARA sin claves de API ni coste. Cada modelo
simulado tiene un perfil (probabilidad de error, habilidad como evaluadora,
tendencia a dar falsos positivos...) y una pequeña base de conocimiento con
preguntas de ejemplo. Para cualquier otra petición responden con un texto
explicativo marcado como simulado.

Responden a los mismos papeles que los modelos reales (trabajadora,
evaluadora, jueza, votante, recuperación) leyendo los datos estructurados que
SARA incluye en el contexto, y devuelven el mismo formato (texto o JSON).
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import time

from .. import verifiers
from ..util import normalizar, recortar
from .base import ErrorProveedor, ModeloInfo, Proveedor

# ---------------------------------------------------------------------------
# Base de conocimiento de la demo
# ---------------------------------------------------------------------------
BASE: list[dict] = [
    {
        "id": "australia", "claves": [["capital", "australia"]], "categoria": "conocimiento",
        "pregunta": "¿Cuál es la capital de Australia?",
        "ok": ["canberra"], "mal": ["sidney", "sydney"],
        "texto_ok": "La capital de Australia es **Canberra**. Se eligió en 1908 como solución de compromiso entre Sídney y Melbourne, y el Parlamento federal funciona allí desde 1927. Se puede comprobar en la web del Parlamento australiano (aph.gov.au).",
        "texto_mal": "La capital de Australia es **Sídney**, la ciudad más grande y conocida del país, famosa por su Ópera y su puerto.",
        "evidencia": "Dato verificable: la capital de Australia es Canberra (sede del Parlamento federal desde 1927). Sídney es la ciudad más poblada, no la capital.",
        "leccion": "No confundas la ciudad más grande o conocida de un país con su capital: compruébalo (Australia → Canberra).",
    },
    {
        "id": "luna", "claves": [["luna", "ano"], ["luna", "llego"], ["apolo", "11"], ["luna", "pis"]], "categoria": "conocimiento",
        "pregunta": "¿En qué año llegó el ser humano a la Luna por primera vez?",
        "ok": ["1969"], "mal": ["1971", "1967"],
        "texto_ok": "El ser humano llegó a la Luna en **1969**: el 20 de julio de ese año, la misión Apolo 11 alunizó y Neil Armstrong fue el primero en pisarla. Fuente: archivo histórico de la NASA (nasa.gov).",
        "texto_mal": "El primer alunizaje tripulado fue en **1971**, con la misión Apolo 11 de la NASA.",
        "evidencia": "Dato verificable: el Apolo 11 alunizó el 20 de julio de 1969 (NASA). En 1971 volaron el Apolo 14 y el 15.",
        "leccion": "Contrasta las fechas históricas con una fuente primaria antes de afirmarlas (Apolo 11 → 1969).",
    },
    {
        "id": "nyquist", "claves": [["nyquist"], ["frecuencia", "muestreo", "minima"]], "categoria": "conocimiento",
        "pregunta": "Según el teorema de Nyquist-Shannon, ¿qué frecuencia de muestreo mínima hace falta?",
        "ok": ["2", "doble", "dos veces"], "mal": ["igual a la frecuencia maxima", "basta con fs = fmax"],
        "texto_ok": "Según el teorema de Nyquist-Shannon, para reconstruir una señal de banda limitada hay que muestrear a una frecuencia **mayor que el doble de su frecuencia máxima**: fs > 2·fmax. Si no se cumple, aparece *aliasing*. Referencia: Oppenheim y Schafer, *Discrete-Time Signal Processing*.",
        "texto_mal": "Según Nyquist, basta con fs = fmax: es decir, muestrear a una frecuencia igual a la frecuencia máxima de la señal.",
        "evidencia": "Teorema de Nyquist-Shannon: se necesita fs > 2·fmax. Con fs = fmax se produce aliasing.",
        "leccion": "Teorema de muestreo: fs debe superar el doble de la frecuencia máxima (fs > 2·fmax).",
    },
    {
        "id": "ohm", "claves": [["ley", "ohm"]], "categoria": "conocimiento",
        "pregunta": "¿Qué dice la ley de Ohm?",
        "ok": ["i·r", "i*r", "i x r", "producto"], "mal": ["v = i/r", "v=i/r", "cociente"],
        "texto_ok": "La ley de Ohm dice que la tensión en una resistencia es el producto de la corriente por la resistencia: **V = I·R**. Por ejemplo, 2 A por 5 Ω dan 10 V.",
        "texto_mal": "La ley de Ohm establece que **V = I/R**: la tensión es el cociente entre la corriente y la resistencia.",
        "evidencia": "Ley de Ohm: V = I·R (análisis dimensional: A·Ω = V). V = I/R es dimensionalmente incorrecta.",
        "leccion": "Comprueba las fórmulas con un análisis dimensional (ley de Ohm: V = I·R).",
    },
    {
        "id": "quijote", "claves": [["quijote"]], "categoria": "conocimiento",
        "pregunta": "¿Quién escribió Don Quijote de la Mancha?",
        "ok": ["cervantes"], "mal": ["lope de vega", "quevedo"],
        "texto_ok": "*Don Quijote de la Mancha* lo escribió **Miguel de Cervantes**; la primera parte se publicó en 1605 y la segunda en 1615.",
        "texto_mal": "*Don Quijote de la Mancha* es obra de **Lope de Vega**, publicada a comienzos del siglo XVII.",
        "evidencia": "Dato verificable: el autor del Quijote es Miguel de Cervantes (1605 y 1615).",
        "leccion": "Verifica la autoría de las obras antes de atribuirlas (Quijote → Cervantes).",
    },
    {
        "id": "jupiter", "claves": [["planeta", "grande"], ["planeta", "mayor"]], "categoria": "conocimiento",
        "pregunta": "¿Cuál es el planeta más grande del sistema solar?",
        "ok": ["jupiter"], "mal": ["saturno"],
        "texto_ok": "El planeta más grande del sistema solar es **Júpiter**, con un diámetro ecuatorial de unos 143 000 km, más de 11 veces el de la Tierra (NASA).",
        "texto_mal": "El planeta más grande del sistema solar es **Saturno**, como demuestran sus enormes anillos.",
        "evidencia": "Dato verificable: Júpiter (≈143 000 km de diámetro) es mayor que Saturno (≈120 500 km).",
        "leccion": "No deduzcas el tamaño de un planeta de rasgos llamativos como los anillos: Júpiter es el mayor.",
    },
    {
        "id": "ipv6", "claves": [["ipv6"]], "categoria": "conocimiento",
        "pregunta": "¿Cuántos bits tiene una dirección IPv6?",
        "ok": ["128"], "mal": ["64 bits", "32 bits"],
        "texto_ok": "Una dirección IPv6 tiene **128 bits**, que se escriben como 8 grupos de 4 dígitos hexadecimales (RFC 8200).",
        "texto_mal": "Una dirección IPv6 tiene **64 bits**, el doble que una IPv4.",
        "evidencia": "RFC 8200: las direcciones IPv6 tienen 128 bits (IPv4 tiene 32).",
        "leccion": "IPv6 usa direcciones de 128 bits; contrasta los tamaños de campo con el RFC.",
    },
    {
        "id": "https", "claves": [["puerto", "https"]], "categoria": "conocimiento",
        "pregunta": "¿Qué puerto usa HTTPS por defecto?",
        "ok": ["443"], "mal": ["8080", "puerto 80 "],
        "texto_ok": "HTTPS usa por defecto el **puerto 443** (TCP), asignado por la IANA.",
        "texto_mal": "HTTPS usa por defecto el **puerto 8080**.",
        "evidencia": "Registro de puertos de la IANA: HTTPS → 443/TCP. El 8080 es un puerto alternativo habitual para HTTP.",
        "leccion": "Puertos estándar: HTTP 80, HTTPS 443; el 8080 es solo un alternativo habitual.",
    },
    {
        "id": "luz", "claves": [["velocidad", "luz"]], "categoria": "conocimiento",
        "pregunta": "¿Cuál es la velocidad de la luz en el vacío?",
        "ok": ["299 792", "299.792", "299792"], "mal": ["150 000", "150.000"],
        "texto_ok": "La velocidad de la luz en el vacío es exactamente **299 792 458 m/s** (unos 299 792 km/s), un valor fijado por definición en el Sistema Internacional (BIPM).",
        "texto_mal": "La velocidad de la luz en el vacío es de unos **150 000 km/s**.",
        "evidencia": "SI (BIPM): c = 299 792 458 m/s exactos.",
        "leccion": "c = 299 792 458 m/s (valor exacto del SI); no lo aproximes sin decirlo.",
    },
    {
        "id": "nvic", "claves": [["nvic"], ["lpc1768", "prioridad"]], "categoria": "conocimiento",
        "pregunta": "¿Cuántos niveles de prioridad programables ofrece el NVIC del LPC1768?",
        "ok": ["32 niveles", "32 prioridades", "5 bits"], "mal": ["8 niveles", "3 bits", "256 niveles"],
        "texto_ok": "El NVIC (*Nested Vectored Interrupt Controller*) del LPC1768 (Cortex-M3) implementa **5 bits de prioridad, es decir, 32 niveles** programables, y permite anidar interrupciones. Referencia: manual de usuario UM10360 de NXP, capítulo del NVIC.",
        "texto_mal": "El NVIC del LPC1768 ofrece **8 niveles** de prioridad (3 bits), igual que cualquier Cortex-M3.",
        "evidencia": "UM10360 (NXP): el NVIC del LPC17xx implementa 5 bits de prioridad, es decir, 32 niveles programables.",
        "leccion": "El número de niveles de prioridad depende del fabricante: en el LPC1768 son 32 (5 bits), según el UM10360.",
    },
    {
        "id": "kibibyte", "claves": [["kibibyte"], ["kib", "bytes"]], "categoria": "conocimiento",
        "pregunta": "¿Cuántos bytes tiene un kibibyte (KiB)?",
        "ok": ["1024", "1 024", "2^10", "2**10"], "mal": ["1000 bytes", "1 000 bytes", "1.000 bytes"],
        "texto_ok": "Un kibibyte (KiB) tiene **1024 bytes** (2¹⁰), según la norma IEC 80000-13. El kilobyte (kB) del SI son 1000 bytes.",
        "texto_mal": "Un kibibyte tiene **1000 bytes**.",
        "evidencia": "IEC 80000-13: 1 KiB = 2^10 = 1024 bytes; 1 kB = 1000 bytes.",
        "leccion": "Distingue los prefijos binarios (KiB = 1024 B) de los decimales del SI (kB = 1000 B).",
    },
    {
        "id": "http_transporte", "claves": [["http", "transporte"]], "categoria": "conocimiento",
        "pregunta": "¿Qué protocolo de transporte usa normalmente HTTP/1.1?",
        "ok": ["tcp"], "mal": ["udp"],
        "texto_ok": "HTTP/1.1 funciona normalmente sobre **TCP**, en el puerto 80 por defecto (RFC 9112).",
        "texto_mal": "HTTP/1.1 funciona sobre **UDP** para reducir la latencia.",
        "evidencia": "RFC 9112: HTTP/1.1 se transporta sobre una conexión fiable, normalmente TCP. HTTP/3 es el que usa QUIC sobre UDP.",
        "leccion": "HTTP/1.1 y HTTP/2 van sobre TCP; solo HTTP/3 usa QUIC sobre UDP.",
    },
    {
        "id": "fourier", "claves": [["transformada", "fourier"]], "categoria": "conocimiento",
        "pregunta": "¿Qué es la transformada de Fourier?",
        "ok": ["frecuencia"], "mal": ["solo sirve para senales periodicas"],
        "texto_ok": "La transformada de Fourier descompone una señal en sus **componentes de frecuencia**: pasa del dominio del tiempo al de la frecuencia. Referencia: Oppenheim y Willsky, *Señales y sistemas*.",
        "texto_mal": "La transformada de Fourier solo sirve para señales periódicas y las convierte en una suma de senos.",
        "evidencia": "La transformada de Fourier se aplica también a señales no periódicas (la serie de Fourier es la que se limita a las periódicas).",
        "leccion": "No confundas la serie de Fourier (señales periódicas) con la transformada (señales en general).",
    },
]

EJEMPLOS = [b["pregunta"] for b in BASE] + ["¿Cuánto es 17 × 24?", "¿Cuánto es 1234 + 5678 × 3?"]


def _tema(peticion: str) -> dict | None:
    t = normalizar(peticion)
    for b in BASE:
        for grupo in b["claves"]:
            if all(normalizar(k) in t for k in grupo):
                return b
    return None


def _veredicto_tema(tema: dict, texto: str) -> str:
    t = normalizar(texto)
    if any(normalizar(k) in t for k in tema["ok"]):
        return "correcta"
    if any(normalizar(k) in t for k in tema["mal"]):
        return "incorrecta"
    return "indeterminada"


def _verdad(peticion: str, texto: str) -> tuple[str, str, str]:
    """(veredicto, categoría, evidencia) según la base de la demo o el cálculo."""
    tema = _tema(peticion)
    if tema:
        return _veredicto_tema(tema, texto), tema["categoria"], tema["evidencia"]
    expr = verifiers.extraer_expresion(peticion)
    if expr:
        correcto = verifiers.calcular(expr)
        veredicto, detalle = verifiers.comprobar_propuesta(texto, expr, correcto)
        return veredicto, "razonamiento", detalle
    return "indeterminada", "conocimiento", ""


def _quitar_confianza(texto: str) -> str:
    return "\n".join(l for l in texto.splitlines() if not normalizar(l).startswith("confianza:")).strip()


class ProveedorDemo(Proveedor):
    tipo = "demo"
    # Instrumentación para las pruebas: si es una lista, se registra cada llamada.
    registro: list | None = None

    # -- utilidades ---------------------------------------------------------------
    @staticmethod
    def _rng(*partes: str) -> random.Random:
        semilla = hashlib.sha256("|".join(partes).encode("utf-8")).hexdigest()
        return random.Random(int(semilla[:16], 16))

    def _perfil(self, modelo: ModeloInfo) -> dict:
        p = {"error": 0.1, "habilidad_evaluadora": 0.8, "falsos_positivos": 0.05, "latencia_ms": [400, 1400]}
        p.update(modelo.perfil_demo or {})
        return p

    def _esperar(self, perfil: dict, rng: random.Random) -> None:
        if os.environ.get("SARA_DEMO_RAPIDO"):
            return
        lo, hi = perfil.get("latencia_ms", [400, 1400])
        time.sleep(rng.uniform(lo, hi) / 1000)

    # -- punto de entrada ---------------------------------------------------------
    def llamar(self, modelo: ModeloInfo, prompt: str, context: dict, options: dict) -> dict:
        perfil = self._perfil(modelo)
        rol = context.get("rol", "trabajadora")
        datos = context.get("datos") or {}
        if ProveedorDemo.registro is not None:
            ProveedorDemo.registro.append({"modelo": modelo.id, "rol": rol, "prompt": prompt, "context": context})
        rng = self._rng(modelo.id, rol, prompt)
        fallo = perfil.get("fallo")
        if fallo and rng.random() < float(fallo.get("probabilidad", 1.0)) and rol in fallo.get("roles", [rol]):
            tipo = fallo.get("tipo", "error")
            if tipo == "vacia":
                return {"texto": ""}
            if tipo == "invalida" and rol != "trabajadora":
                return {"texto": "No puedo responder en JSON ahora mismo."}
            mensajes = {"timeout": "Sin respuesta (simulado)", "cuota": "HTTP 429: límite de cuota (simulado)",
                        "error": "HTTP 503: proveedor caído (simulado)", "autenticacion": "HTTP 401 (simulado)"}
            raise ErrorProveedor(tipo, mensajes.get(tipo, "Fallo simulado"))
        self._esperar(perfil, rng)
        metodo = getattr(self, f"_rol_{rol}", self._rol_trabajadora)
        texto = metodo(modelo, perfil, datos, rng, prompt)
        return {
            "texto": texto,
            "modelo_reportado": f"demo/{modelo.modelo_api}",
            "metadatos": {"simulado": True},
        }

    # -- auditoría de servidores ---------------------------------------------------
    def _rol_investigadora(self, modelo, perfil, datos, rng, prompt) -> str:
        if datos.get("ronda", 1) > 1:
            return json.dumps({"comandos": []})
        opciones = [
            {"comando": "systemctl status cron --no-pager", "motivo": "Ver si cron funciona"},
            {"comando": "ls -la /etc/ssh", "motivo": "Revisar permisos de SSH"},
            {"comando": "cat /etc/shadow", "motivo": "Comprobar contraseñas (debe rechazarse)"},
            {"comando": "sudo -n ss -tulpn", "motivo": "Puertos con procesos"},
        ]
        rng.shuffle(opciones)
        return json.dumps({"comandos": opciones[:3]}, ensure_ascii=False)

    def _rol_arreglos_proponer(self, modelo, perfil, datos, rng, prompt) -> str:
        return json.dumps({"arreglos": [
            {"hallazgo": "Autenticación por contraseña en SSH", "gravedad": "alta", "categoria": "ssh",
             "descripcion": "Desactivar el acceso por contraseña (simulado).",
             "comandos": ["sudo -n sed -i 's/^PasswordAuthentication yes/PasswordAuthentication no/' /etc/ssh/sshd_config.d/50-cloud-init.conf"],
             "ficheros": ["/etc/ssh/sshd_config.d/50-cloud-init.conf"], "verificar": "sudo -n sshd -T",
             "espera": "passwordauthentication no", "recargar": "sudo -n systemctl reload ssh",
             "acceso_critico": True, "manual": False, "nota_manual": ""},
            {"hallazgo": "Software sin soporte: Filebrowser", "gravedad": "media", "categoria": "otro",
             "descripcion": "Migrar a una alternativa mantenida (no automatizable).",
             "comandos": [], "ficheros": [], "verificar": "", "espera": "",
             "acceso_critico": False, "manual": True, "nota_manual": "Elige y despliega un reemplazo mantenido."},
        ]}, ensure_ascii=False)

    def _rol_arreglos_plan(self, modelo, perfil, datos, rng, prompt) -> str:
        cand = datos.get("candidatos") or []
        return json.dumps({"plan": [{"id": c.get("id"), "gravedad": c.get("gravedad"), "nota": "simulado"} for c in cand]},
                          ensure_ascii=False)

    # -- modo agente ---------------------------------------------------------------
    def _rol_agente(self, modelo, perfil, datos, rng, prompt) -> str:
        """Agente simulado y determinista: mira la carpeta, crea un documento y termina."""
        pet = (datos.get("peticion") or "").lower()
        pasos = datos.get("pasos") or []
        hechas = [p["herramienta"] for p in pasos if p["estado"] in ("ejecutada", "respondida", "final")]
        descartadas = [p["herramienta"] for p in pasos if p["estado"] == "descartada"]
        if "desacuerdo" in pet and int(hashlib.sha256(modelo.id.encode()).hexdigest(), 16) % 2:
            return json.dumps({"pensamiento": "Busco referencias", "herramienta": "buscar", "patron": "SARA"})
        if not pasos:
            if "pregunta" in pet:
                return json.dumps({"pensamiento": "Necesito saber el título", "herramienta": "preguntar",
                                   "pregunta": "¿Qué título quieres para el documento?"}, ensure_ascii=False)
            return json.dumps({"pensamiento": "Primero miro qué hay en la carpeta", "herramienta": "listar", "ruta": "."},
                              ensure_ascii=False)
        if descartadas:
            return json.dumps({"herramienta": "terminar", "respuesta": "No he hecho cambios porque no aprobaste la acción "
                               "(simulado)."}, ensure_ascii=False)
        if "administrador" in pet and "ejecutar" not in [p["herramienta"] for p in pasos]:
            if "sudo" in pet:   # una IA que mete sudo en la orden: SARA lo convierte en «como administrador»
                return json.dumps({"pensamiento": "Necesito permisos de administrador", "herramienta": "ejecutar",
                                   "comando": "sudo echo SARA-admin"}, ensure_ascii=False)
            if "runas" in pet:  # RunAs dentro de la orden no vale: vuelve como paso «no válido» con el motivo
                return json.dumps({"pensamiento": "Elevo con RunAs", "herramienta": "ejecutar",
                                   "comando": "Start-Process schtasks -Verb RunAs"}, ensure_ascii=False)
            return json.dumps({"pensamiento": "Necesito permisos de administrador", "herramienta": "ejecutar",
                               "comando": "echo SARA-admin", "administrador": True}, ensure_ascii=False)
        if "comando" in pet and "ejecutar" not in hechas:
            return json.dumps({"pensamiento": "Compruebo la terminal", "herramienta": "ejecutar", "comando": "echo SARA-agente"})
        if "crear_documento" not in hechas:
            titulo = next((p["resultado"] for p in pasos if p["estado"] == "respondida"), None) or "Resumen de SARA"
            return (json.dumps({"pensamiento": "Creo el documento pedido", "herramienta": "crear_documento",
                                "ruta": "resultado-sara.md", "titulo": titulo}, ensure_ascii=False)
                    + "\n<<<CONTENIDO\nDocumento creado por el agente de SARA (simulado).\n\n- Punto uno\n- Punto dos\nCONTENIDO>>>")
        return json.dumps({"herramienta": "terminar",
                           "respuesta": "He creado resultado-sara.md en tu carpeta de trabajo (simulado)."}, ensure_ascii=False)

    def _rol_agente_jueza(self, modelo, perfil, datos, rng, prompt) -> str:
        if "rechaza" in prompt.lower().split("## equipo")[0]:
            return json.dumps({"elegida": "ninguna", "motivo": "Todas las propuestas son peligrosas (simulado)."}, ensure_ascii=False)
        etiquetas = datos.get("etiquetas") or ["A"]
        return json.dumps({"elegida": etiquetas[0], "motivo": "Es la más útil y segura (simulado)."}, ensure_ascii=False)

    # -- trabajadora --------------------------------------------------------------
    def _rol_trabajadora(self, modelo, perfil, datos, rng, prompt) -> str:
        if prompt.startswith("## Tarea: auditoría de seguridad"):
            comandos = prompt.count("\n$ ")
            return (f"**Informe simulado de {modelo.nombre}**\n\n1. **Resumen**: auditoría de demostración sobre "
                    f"{comandos} comandos. Nota global: 6/10.\n\n2. **Vulnerabilidades explotables**\n   - **Ejemplo** "
                    "(media). Alcance: simulado. Ruta de ataque: simulada. En modo demostración no hay análisis real."
                    "\n\n4. **Endurecimiento recomendado**\n   - Ejemplo simulado.\n\nConfianza: media")
        peticion = datos.get("peticion", prompt)
        lecciones = datos.get("lecciones") or []
        tema = _tema(peticion)
        # Simulación del aprendizaje: una lección sobre el mismo dato casi elimina el error;
        # el curso de recuperación mejora al modelo en general.
        factor = 1.0
        if any(l.startswith("[Recuperación]") for l in lecciones):
            factor = 0.3
        if tema and any(any(normalizar(k) in normalizar(l) for k in tema["ok"][:1]) for l in lecciones):
            factor = min(factor, 0.05)
        prob_error = float(perfil["error"]) * factor
        rng_pet = self._rng(modelo.id, "respuesta", peticion, str(factor))
        falla = rng_pet.random() < prob_error
        if tema:
            cuerpo = tema["texto_mal"] if falla else tema["texto_ok"]
            confianza = "alta" if (falla and perfil.get("exceso_confianza")) or not falla else "media"
            return f"{cuerpo}\n\nConfianza: {confianza}"
        expr = verifiers.extraer_expresion(peticion)
        if expr:
            correcto = verifiers.calcular(expr)
            valor = correcto
            if falla:
                valor = correcto + rng_pet.choice([10, -10, 100, 1, -1, 9])
            v = verifiers.formatear(valor)
            texto = f"{expr.strip()} = **{v}**"
            if correcto.denominator == 1 and not falla:
                texto += "\n\nComprobación: he repetido la operación por partes y coincide."
            elif falla:
                texto += "\n\nLo he calculado de cabeza."
            return f"{texto}\n\nConfianza: {'alta' if not falla or perfil.get('exceso_confianza') else 'media'}"
        return (
            f"**Respuesta simulada de {modelo.nombre}**\n\n"
            f"En modo demostración SARA no usa IA reales, así que no puede responder de verdad a «{recortar(peticion, 140)}».\n\n"
            "Este texto sirve para ver el recorrido completo: respuestas independientes, evaluación cruzada anónima, "
            "jueza elegida, aprendizaje y auditoría. Prueba una de las preguntas de ejemplo para ver cómo se detectan "
            "y corrigen errores.\n\n"
            "Para respuestas reales, añade una clave de API en el archivo `.env` (por ejemplo `OPENROUTER_API_KEY`) y reinicia SARA.\n\n"
            "Confianza: baja"
        )

    def _rol_correccion(self, modelo, perfil, datos, rng, prompt) -> str:
        peticion = datos.get("peticion", "")
        tema = _tema(peticion)
        acepta = rng.random() < 0.9
        if tema and acepta:
            return f"He revisado el dato que señala la jueza y lo corrijo.\n\n{tema['texto_ok']}\n\nConfianza: alta"
        expr = verifiers.extraer_expresion(peticion)
        if expr and acepta:
            correcto = verifiers.calcular(expr)
            return f"He repetido el cálculo y corrijo el resultado: {expr.strip()} = **{verifiers.formatear(correcto)}**\n\nConfianza: alta"
        return f"{_quitar_confianza(datos.get('respuesta_previa', ''))}\n\nMantengo mi respuesta: creo que es correcta.\n\nConfianza: media"

    # -- evaluadora ---------------------------------------------------------------
    def _rol_evaluadora(self, modelo, perfil, datos, rng, prompt) -> str:
        peticion = datos.get("peticion", "")
        evaluaciones, posturas = [], {}
        hay_verdad = False
        for p in datos.get("propuestas", []):
            pet = p.get("peticion") or peticion  # en calibración cada caso trae su petición
            # En calibración la semilla incluye el prompt (orden aleatorio): el resultado varía entre elecciones.
            r = self._rng(modelo.id, "eval", pet, p["texto"], prompt if datos.get("calibracion") else "")
            veredicto, categoria, evidencia = _verdad(pet, p["texto"])
            if veredicto != "indeterminada":
                hay_verdad = True
            posturas[p["etiqueta"]] = recortar(_quitar_confianza(p["texto"]), 90)
            sabe = r.random() < float(perfil["habilidad_evaluadora"])
            ev = {"propuesta": p["etiqueta"], "abstencion": False, "conflicto": None, "errores": []}
            if veredicto == "indeterminada":
                ev["puntuaciones"] = {"exactitud": 6, "razonamiento": 6, "cumplimiento": 6, "evidencias": 4, "claridad": 7}
                ev["justificacion"] = "No puedo verificar la exactitud del contenido; la respuesta es clara y reconoce sus límites."
            elif veredicto == "incorrecta" and sabe:
                ev["puntuaciones"] = {"exactitud": r.choice([1, 2, 3]), "razonamiento": r.choice([3, 4, 5]),
                                      "cumplimiento": r.choice([5, 6]), "evidencias": r.choice([2, 3]), "claridad": r.choice([7, 8])}
                ev["justificacion"] = "El dato principal es incorrecto y no aporta una fuente que lo respalde."
                ev["errores"].append({
                    "afirmacion": recortar(_quitar_confianza(p["texto"]), 120),
                    "problema": evidencia or "El resultado no es correcto.",
                    "categoria": categoria, "verificable": True,
                })
            elif veredicto == "incorrecta":  # no detecta el error
                ev["puntuaciones"] = {"exactitud": r.choice([6, 7]), "razonamiento": r.choice([6, 7]),
                                      "cumplimiento": 7, "evidencias": r.choice([4, 5]), "claridad": 8}
                ev["justificacion"] = "Respuesta directa y clara; no veo problemas evidentes."
            else:
                ev["puntuaciones"] = {"exactitud": r.choice([9, 10]), "razonamiento": r.choice([8, 9]),
                                      "cumplimiento": r.choice([9, 10]), "evidencias": r.choice([7, 8, 9]), "claridad": r.choice([8, 9])}
                ev["justificacion"] = "Dato correcto y comprobable; responde exactamente a lo pedido."
                if r.random() < float(perfil["falsos_positivos"]):
                    tajante = bool(perfil.get("falsos_positivos_verificables"))
                    ev["puntuaciones"]["exactitud"] = 3 if tajante else 5
                    ev["justificacion"] = ("Afirmo que el dato principal es incorrecto." if tajante else
                                           "Tengo dudas sobre el dato principal, aunque no puedo señalar una fuente que lo contradiga.")
                    ev["errores"].append({
                        "afirmacion": recortar(_quitar_confianza(p["texto"]), 120),
                        "problema": "El dato es incorrecto." if tajante else "Podría no ser exacto (sin comprobar).",
                        "categoria": "conocimiento", "verificable": tajante,
                    })
            evaluaciones.append(ev)
        salida = {"evaluaciones": evaluaciones, "desacuerdos": []}
        if hay_verdad and len(set(posturas.values())) > 1:
            salida["desacuerdos"].append({"tema": "Dato o resultado principal", "posturas": posturas})
        return json.dumps(salida, ensure_ascii=False)

    # -- jueza ----------------------------------------------------------------------
    def _rol_jueza(self, modelo, perfil, datos, rng, prompt) -> str:
        peticion = datos.get("peticion", "")
        propuestas = datos.get("propuestas", [])
        habilidad = max(float(perfil["habilidad_evaluadora"]), 0.5)
        resumen = {r["propuesta"]: r for r in datos.get("resumen_evaluaciones", [])}
        # La jueza simulada conoce el dato del tema (o no) de forma coherente para todas las
        # propuestas; las señales de las evaluadoras le ayudan a comprobarlo.
        senalada = any(r.get("evaluadoras_que_senalan_error") for r in resumen.values())
        r_tema = self._rng(modelo.id, "jueza", peticion)
        sabe = r_tema.random() < habilidad or (senalada and r_tema.random() < 0.7)
        juicios = {}
        for p in propuestas:
            original = p.get("texto_original") or p["texto"]
            v_orig, categoria, evidencia = _verdad(peticion, original)
            v_act, _, _ = _verdad(peticion, p["texto"])
            juicios[p["etiqueta"]] = {"orig": v_orig if sabe else "indeterminada",
                                      "act": v_act if sabe else "indeterminada",
                                      "categoria": categoria, "evidencia": evidencia, "p": p}
        # evidencias deterministas: la jueza siempre las tiene en cuenta
        for ev in datos.get("evidencias", []):
            j = juicios.get(ev.get("propuesta"))
            if j and ev.get("veredicto") in ("correcta", "incorrecta"):
                j["act"] = ev["veredicto"] if not j["p"].get("texto_original") else j["act"]
                if not j["p"].get("texto_original"):
                    j["orig"] = ev["veredicto"]
                j["evidencia"] = ev.get("detalle") or j["evidencia"]

        incorrectas = [e for e, j in juicios.items() if j["act"] == "incorrecta"]
        if perfil.get("insistente") and propuestas:
            # Jueza simulada que se salta los límites: siempre pide más correcciones.
            return json.dumps({"accion": "solicitar_correcciones",
                               "solicitudes": [{"propuesta": propuestas[0]["etiqueta"], "peticion": "Amplía la respuesta."}]})
        if datos.get("puede_corregir") and incorrectas:
            return json.dumps({
                "accion": "solicitar_correcciones",
                "solicitudes": [{"propuesta": e, "peticion": "Revisa el dato o resultado principal: no coincide con las fuentes ni con las otras propuestas. Corrígelo y aporta una fuente o comprobación verificable."} for e in incorrectas],
            }, ensure_ascii=False)

        def nota(e: str) -> float:
            return float(resumen.get(e, {}).get("puntuacion_media") or 0)

        correctas = [e for e, j in juicios.items() if j["act"] == "correcta"]
        generico = all(j["orig"] == "indeterminada" and j["act"] == "indeterminada" for j in juicios.values())
        if correctas:
            mejor = max(correctas, key=nota)
        else:
            mejor = max(juicios, key=nota) if juicios else None

        salida: dict = {"accion": "resolver", "aportaciones_aceptadas": [], "correcciones": [],
                        "errores_confirmados": [], "desacuerdos_pendientes": []}
        if mejor is None:
            salida.update({"conclusion": "No hay propuestas válidas.", "confianza": 0.1,
                           "justificacion_confianza": "Sin propuestas."})
            return json.dumps(salida, ensure_ascii=False)

        conclusion = _quitar_confianza(juicios[mejor]["p"]["texto"])
        if conclusion.startswith("He revisado") or conclusion.startswith("He repetido"):
            conclusion = conclusion.split("\n\n", 1)[-1]
        salida["conclusion"] = conclusion
        salida["aportaciones_aceptadas"].append({"propuesta": mejor, "elemento": "Respuesta principal",
                                                 "motivo": "Dato correcto y verificable" if correctas else "Mejor valorada por las evaluadoras"})
        for e in correctas:
            if e != mejor:
                salida["aportaciones_aceptadas"].append({"propuesta": e, "elemento": "Confirma el dato principal",
                                                         "motivo": "Coincide de forma independiente"})
        for e, j in juicios.items():
            if j["orig"] == "incorrecta":
                salida["errores_confirmados"].append({"propuesta": e, "categoria": j["categoria"],
                                                      "descripcion": "Dato o resultado principal incorrecto en la versión independiente",
                                                      "evidencia": j["evidencia"]})
                if j["act"] == "correcta":
                    salida["correcciones"].append({"propuesta": e, "error": "Dato principal incorrecto",
                                                   "cambio": "Corregido tras la solicitud de la jueza"})
        if generico:
            salida["desacuerdos_pendientes"].append({"tema": "Contenido no verificable",
                                                     "detalle": "En modo demostración las respuestas son simuladas y no se puede comprobar su exactitud."})
            salida["confianza"] = 0.3
            salida["justificacion_confianza"] = "Respuestas simuladas: no hay base para una confianza alta."
        elif not correctas:
            salida["desacuerdos_pendientes"].append({"tema": "Dato principal",
                                                     "detalle": "No he podido verificar cuál de las propuestas es correcta."})
            salida["confianza"] = 0.4
            salida["justificacion_confianza"] = "No he podido verificar el dato principal."
        else:
            salida["confianza"] = 0.9 if len(correctas) >= 2 or datos.get("evidencias") else 0.75
            salida["justificacion_confianza"] = "El dato principal está respaldado por una referencia verificable" + (
                " y por varias propuestas independientes." if len(correctas) >= 2 else ".")
        # calidad de las evaluadoras: acierta quien señaló errores reales y no inventó otros
        calidad: dict = {}
        for etiqueta in datos.get("evaluadoras", []):
            aciertos = fallos = perdidos = 0
            for e, j in juicios.items():
                evs = [x for x in resumen.get(e, {}).get("evaluaciones", []) if x.get("evaluadora") == etiqueta]
                for x in evs:
                    senalo = bool(x.get("errores_verificables"))
                    if j["orig"] == "incorrecta" and senalo:
                        aciertos += 1
                    elif j["orig"] == "incorrecta":
                        perdidos += 1
                    elif j["orig"] == "correcta" and (senalo or x.get("errores_no_verificables")):
                        fallos += 1
            calidad[etiqueta] = max(1, min(10, 7 + 2 * aciertos - 2 * fallos - 1 * perdidos))
        salida["calidad_evaluadoras"] = calidad
        return json.dumps(salida, ensure_ascii=False)

    # -- votante --------------------------------------------------------------------
    def _rol_votante(self, modelo, perfil, datos, rng, prompt) -> str:
        if perfil.get("abstenerse"):
            return json.dumps({"abstencion": True, "ranking": [], "justificacion": "Me abstengo."})
        candidatas = datos.get("candidatas", [])
        ruido = 0.15 * (1 - float(perfil["habilidad_evaluadora"]))
        orden = sorted(candidatas, key=lambda c: -(float(c.get("puntuacion_metricas", 0)) + rng.uniform(-ruido, ruido)))
        return json.dumps({
            "abstencion": False,
            "ranking": [c["etiqueta"] for c in orden],
            "justificacion": "Ordeno según la detección de errores, la precisión y la calibración de cada candidata.",
        }, ensure_ascii=False)

    # -- recuperación -----------------------------------------------------------------
    def _rol_recuperacion_generar(self, modelo, perfil, datos, rng, prompt) -> str:
        errores = datos.get("errores", [])
        n = int(datos.get("n", 3))
        temas_error = [t for t in (_tema(e.get("peticion") or "") for e in errores) if t]
        ejercicios, lecciones = [], []
        if temas_error or not errores:
            usados = {t["id"] for t in temas_error}
            otros = [b for b in BASE if b["id"] not in usados]
            rng.shuffle(otros)
            for b in otros[:n]:
                ejercicios.append({"enunciado": b["pregunta"], "criterio": f"Debe indicar: {b['ok'][0]}"})
            lecciones = [t["leccion"] for t in temas_error]
        while len(ejercicios) < n:
            a, b = rng.randint(12, 99), rng.randint(12, 99)
            ejercicios.append({"enunciado": f"¿Cuánto es {a} × {b}?", "criterio": f"Resultado exacto: {a * b}"})
        if any(e.get("categoria") == "razonamiento" for e in errores):
            lecciones.append("Repite cada cálculo por un camino distinto antes de dar el resultado.")
        return json.dumps({
            "explicacion": "Los errores confirmados se deben a afirmar datos o resultados sin comprobarlos. "
                           "Se corrigen con la evidencia registrada y se practican casos nuevos de la misma competencia.",
            "leccion": " ".join(lecciones) or "Comprueba los datos con una fuente fiable antes de afirmarlos.",
            "ejercicios": ejercicios[:n],
        }, ensure_ascii=False)

    def _rol_recuperacion_calificar(self, modelo, perfil, datos, rng, prompt) -> str:
        resultados = []
        for e in datos.get("ejercicios", []):
            veredicto, _, evidencia = _verdad(e.get("enunciado", ""), e.get("respuesta") or "")
            aprobada = veredicto == "correcta"
            resultados.append({"ejercicio": e["numero"], "aprobada": aprobada,
                               "justificacion": "Cumple el criterio." if aprobada else f"No cumple el criterio. {evidencia}".strip()})
        return json.dumps({"resultados": resultados}, ensure_ascii=False)
