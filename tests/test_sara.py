"""Pruebas de SARA. Cubren las «pruebas imprescindibles» del apartado 7.2 del documento.

Ejecuta:  python -m sara pruebas    (o: python -m unittest -v)
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import time
import unittest
from pathlib import Path
import urllib.error
import urllib.request

from tests.apoyo import ApiFalsa, modelo, sistema  # noqa: F401  (apoyo prepara el entorno)

from sara import verifiers
from sara.api import Aplicacion, crear_manejador
from sara.core import ErrorValidacion
from sara.providers.base import Adaptador, ModeloInfo
from sara.providers.apis import ProveedorAnthropic, ProveedorGemini, ProveedorOpenAI
from sara.providers.demo import ProveedorDemo
from sara.util import TOMBSTONE, ahora_iso, extraer_json, nuevo_id, sha256

PREGUNTA = "¿Cuál es la capital de Australia?"


def propuestas_v1(exp):
    return [p for p in exp["propuestas"] if p["version"] == 1]


class TestIndependencia(unittest.TestCase):
    """7.2 · Todas las trabajadoras reciben la misma petición y no ven respuestas ajenas antes de tiempo."""

    def setUp(self):
        ProveedorDemo.registro = []

    def tearDown(self):
        ProveedorDemo.registro = None

    def test_misma_peticion_y_aislamiento(self):
        s = sistema()
        exp = s.preguntar(PREGUNTA)
        v1 = propuestas_v1(exp)
        self.assertGreaterEqual(len(v1), 2)
        self.assertEqual({p["hash_peticion"] for p in v1}, {sha256(PREGUNTA)})
        llamadas = [c for c in ProveedorDemo.registro if c["rol"] == "trabajadora"]
        self.assertEqual(len(llamadas), len(v1))
        for c in llamadas:
            self.assertEqual(c["prompt"], PREGUNTA)  # contenido de usuario idéntico
            self.assertEqual(set(c["context"]["datos"]), {"peticion", "lecciones"})  # nada de otras respuestas
        # Congeladas antes de que empiece la evaluación cruzada
        ultima = max(p["congelada_en"] for p in v1)
        self.assertTrue(all(e["creada_en"] >= ultima for e in exp["evaluaciones"]))

    def test_respuestas_congeladas_no_se_pueden_cambiar(self):
        s = sistema()
        exp = s.preguntar(PREGUNTA)
        pid = propuestas_v1(exp)[0]["id"]
        with self.assertRaises(sqlite3.DatabaseError):
            s.bd.ejecutar("UPDATE propuestas SET texto = 'manipulado' WHERE id = ?", (pid,))

    def test_evaluadoras_no_ven_autor_ni_su_propia_propuesta(self):
        s = sistema()
        exp = s.preguntar("Hola, ¿qué tal?")  # respuestas simuladas que nombran a su modelo
        evaluaciones = [c for c in ProveedorDemo.registro
                        if c["rol"] == "evaluadora" and not c["context"]["datos"].get("calibracion")]
        self.assertTrue(evaluaciones)
        nombres = {m.nombre for m in s.reg.modelos.values()}
        for c in evaluaciones:
            for n in nombres:
                self.assertNotIn(n, c["prompt"])
            self.assertIn("[autor oculto]", c["prompt"])
        for e in exp["evaluaciones"]:
            autor = next(p for p in exp["propuestas"] if p["id"] == e["propuesta_id"])
            self.assertNotEqual(autor["modelo_id"], e["evaluadora_id"])


class TestFallosDeProveedor(unittest.TestCase):
    """7.2 · Proveedor caído, tiempo de espera, respuesta inválida y límite de cuota."""

    def test_fallos_simulados_y_regla_de_integridad(self):
        def falla(tipo):  # malas evaluadoras: no pueden salir elegidas jueza en esta prueba
            return {"error": 0, "habilidad_evaluadora": 0, "falsos_positivos": 0, "fallo": {"tipo": tipo, "roles": ["trabajadora"]}}
        modelos = [modelo("atenea"), modelo("minerva"), modelo("hermes"), modelo("caido", falla("error")),
                   modelo("lento", falla("timeout")), modelo("sincuota", falla("cuota")), modelo("mudo", falla("vacia"))]
        s = sistema(modelos, tareas={"max_trabajadoras": 7}, eleccion={"calibracion_minima": 0.9})
        exp = s.preguntar(PREGUNTA)
        t = exp["tarea"]
        estados = {p["modelo_id"]: p["estado"] for p in propuestas_v1(exp)}
        self.assertEqual(estados.get("caido"), "error")
        self.assertEqual(estados.get("lento"), "timeout")
        self.assertEqual(estados.get("sincuota"), "cuota")
        self.assertEqual(estados.get("mudo"), "vacia")
        # Regla de integridad: no se presenta como evaluación multiagente completa
        self.assertEqual(t["integridad"], "parcial")
        self.assertEqual(t["estado"], "completada_parcial")
        self.assertEqual(len(t["motivos_integridad"]), 4)
        self.assertTrue(t["respuesta_final"])  # aun así hay respuesta con las demás

    def test_evaluadora_con_json_invalido(self):
        modelos = [modelo("atenea"), modelo("minerva"), modelo("hermes"),
                   modelo("torpe", {"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0,
                                    "fallo": {"tipo": "invalida", "roles": ["evaluadora"]}})]
        s = sistema(modelos)
        exp = s.preguntar(PREGUNTA)
        self.assertTrue(any("JSON" in a for a in exp["tarea"]["avisos"]))

    def test_todas_fallan(self):
        caida = {"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0, "fallo": {"tipo": "error", "roles": ["trabajadora"]}}
        s = sistema([modelo("a", caida), modelo("b", caida), modelo("c")], tareas={"jueza_tambien_trabaja": False})
        exp = s.preguntar(PREGUNTA)
        # c es la única que no falla: o es la jueza o es la única trabajadora válida
        self.assertIn(exp["tarea"]["estado"], ("fallida", "completada_parcial"))
        self.assertNotEqual(exp["tarea"]["integridad"], "completa")

    def test_minimo_de_trabajadoras(self):
        s = sistema([modelo("solo")])
        exp = s.preguntar(PREGUNTA)
        self.assertEqual(exp["tarea"]["estado"], "fallida")
        self.assertIn("al menos 2", exp["tarea"]["error"])


class TestAdaptadoresHTTP(unittest.TestCase):
    """Adaptadores reales contra un servidor local que imita las APIs."""

    @classmethod
    def setUpClass(cls):
        cls.api = ApiFalsa()

    @classmethod
    def tearDownClass(cls):
        cls.api.cerrar()

    def generar(self, clase, modo="ok", timeout=5, **extra):
        self.api.modo = modo
        prov = clase("falso", {"url_base": self.api.url}, "clave-de-prueba-123456")
        info = ModeloInfo(id="m", nombre="M", proveedor="falso", modelo_api="modelo-x",
                          precio_entrada_1m=1.0, precio_salida_1m=2.0, **extra)
        return asyncio.run(Adaptador(prov, info).generate("Hola", {"sistema": "Eres útil", "rol": "trabajadora"},
                                                          {"timeout_s": timeout, "max_tokens": 50}))

    def test_openai_compatible(self):
        r = self.generar(ProveedorOpenAI)
        self.assertEqual(r.estado, "ok")
        self.assertEqual(r.texto, "Respuesta falsa compatible con OpenAI")
        self.assertEqual((r.tokens_entrada, r.tokens_salida), (12, 6))
        self.assertAlmostEqual(r.coste_usd, (12 * 1.0 + 6 * 2.0) / 1e6)
        ultima = self.api.peticiones[-1]
        self.assertEqual(ultima["ruta"], "/chat/completions")
        self.assertEqual(ultima["cuerpo"]["messages"][0], {"role": "system", "content": "Eres útil"})
        self.assertEqual(ultima["cabeceras"].get("Authorization"), "Bearer clave-de-prueba-123456")

    def test_anthropic_y_gemini(self):
        r = self.generar(ProveedorAnthropic)
        self.assertEqual((r.estado, r.texto), ("ok", "Respuesta de Anthropic falsa"))
        self.assertEqual(self.api.peticiones[-1]["cuerpo"]["system"], "Eres útil")
        r = self.generar(ProveedorGemini)
        self.assertEqual((r.estado, r.texto), ("ok", "Respuesta de Gemini falsa"))
        ultima = self.api.peticiones[-1]
        self.assertNotIn("key=", ultima["ruta"])  # la clave nunca va en la URL
        cabeceras = {k.lower(): v for k, v in ultima["cabeceras"].items()}
        self.assertEqual(cabeceras.get("x-goog-api-key"), "clave-de-prueba-123456")

    def test_errores_clasificados(self):
        self.assertEqual(self.generar(ProveedorOpenAI, "cuota").estado, "cuota")
        self.assertEqual(self.generar(ProveedorOpenAI, "caido").estado, "error")
        self.assertEqual(self.generar(ProveedorOpenAI, "clave").estado, "autenticacion")
        self.assertEqual(self.generar(ProveedorOpenAI, "basura").estado, "invalida")
        r = self.generar(ProveedorOpenAI, "vacia")
        self.assertEqual(r.estado, "vacia")
        self.assertIn("razonando", r.error)
        r = self.generar(ProveedorOpenAI, "lento", timeout=1)
        self.assertEqual(r.estado, "timeout")

    def test_modelo_sin_instruccion_de_sistema_y_pensamiento(self):
        r = self.generar(ProveedorOpenAI, "sin_system")
        self.assertEqual(r.estado, "ok")
        ultima = self.api.peticiones[-1]["cuerpo"]["messages"]
        self.assertEqual([m["role"] for m in ultima], ["user"])
        self.assertTrue(ultima[0]["content"].startswith("Eres útil"))
        r = self.generar(ProveedorOpenAI, "pensamiento")
        self.assertEqual(r.texto, "Respuesta limpia")

    def test_coste_real_y_preferencias_de_enrutado(self):
        self.api.modo = "coste"
        prov = ProveedorOpenAI("openrouter", {"url_base": self.api.url, "cuerpo_extra": {"provider": {"sort": "throughput"}}}, "k")
        info = ModeloInfo(id="m", nombre="M", proveedor="openrouter", modelo_api="x", precio_entrada_1m=100.0,
                          precio_salida_1m=100.0, parametros_extra={"reasoning": {"enabled": False}})
        r = asyncio.run(Adaptador(prov, info).generate("Hola", {}, {"timeout_s": 5}))
        self.assertEqual(r.coste_usd, 0.00042)  # el coste informado manda sobre el precio del catálogo
        cuerpo = self.api.peticiones[-1]["cuerpo"]
        self.assertEqual(cuerpo["provider"], {"sort": "throughput"})
        self.assertEqual(cuerpo["reasoning"], {"enabled": False})

    def test_proveedor_inalcanzable(self):
        prov = ProveedorOpenAI("x", {"url_base": "http://127.0.0.1:9"}, None)
        info = ModeloInfo(id="m", nombre="M", proveedor="x", modelo_api="y")
        r = asyncio.run(Adaptador(prov, info).generate("Hola", {}, {"timeout_s": 3}))
        self.assertEqual(r.estado, "no_disponible")

    def test_modelos_reales_en_el_ciclo(self):
        """Ciclo completo con tres modelos 'reales' (API falsa) + jueza: primer hito técnico."""
        modelos = [modelo(f"real{i}", proveedor="falsa", modelo_api=f"modelo-{i}") for i in range(3)]
        modelos += [modelo("demo-jueza")]
        s = sistema(modelos, proveedores={"falsa": {"tipo": "openai", "url_base": self.api.url, "variable_clave": None}},
                    modo_demo="nunca")
        self.api.modo = "ok"
        disponibles = {m.id for m in s.reg.disponibles()}
        self.assertEqual(disponibles, {"real0", "real1", "real2"})
        tarea = s.crear_tarea("Pregunta de prueba")
        s.ejecutar(tarea["id"])
        exp = s.expediente(tarea["id"])
        v1 = propuestas_v1(exp)
        # La API falsa no sabe evaluar en JSON: nadie supera la calibración, no hay jueza
        # y las tres responden. SARA lo dice en vez de presentarlo como evaluación completa.
        self.assertEqual(len(v1), 3)
        self.assertEqual({p["modelo_id"] for p in v1}, {"real0", "real1", "real2"})
        for p in v1:
            self.assertEqual(p["estado"], "ok")
            self.assertTrue(p["latencia_ms"] is not None and p["coste_usd"] > 0)
            self.assertEqual(p["hash_peticion"], sha256("Pregunta de prueba"))
        self.assertEqual(exp["tarea"]["integridad"], "parcial")
        self.assertTrue(any("jueza" in m for m in exp["tarea"]["motivos_integridad"]))


class TestCicloConModelosDeTexto(unittest.TestCase):
    """Ciclo completo con cuatro modelos que solo ven texto (API compatible con OpenAI)."""

    def test_ciclo_completo_por_texto(self):
        api = ApiFalsa()
        api.modo = "llm"
        try:
            modelos = [modelo(f"llm{i}", proveedor="falsa", modelo_api=f"modelo-{i}", privado=False) for i in range(4)]
            s = sistema(modelos, proveedores={"falsa": {"tipo": "openai", "url_base": api.url, "variable_clave": None}},
                        modo_demo="nunca")
            exp = s.preguntar("Explica la ley de Ohm")
            t = exp["tarea"]
            self.assertEqual(t["estado"], "completada", t["motivos_integridad"])
            self.assertEqual(t["integridad"], "completa")
            self.assertEqual(t["respuesta_final"], "Conclusión consolidada por la jueza.")
            self.assertEqual(len(propuestas_v1(exp)), 3)  # tres trabajadoras + la jueza
            self.assertEqual(len([e for e in exp["evaluaciones"] if not e["abstencion"]]), 6)
            self.assertTrue(all(e["calidad_jueza"] == 8 for e in exp["evaluaciones"]))
            eleccion = s.elecciones.vigente()
            self.assertEqual(eleccion["participacion"], 1.0)
            self.assertNotIn(eleccion["jueza_id"], t["trabajadoras"])
        finally:
            api.cerrar()


class TestEvaluacionYCalibracion(unittest.TestCase):
    """7.2 · Casos con respuesta conocida y medición de falsos positivos."""

    def test_calibracion_distingue_buenas_y_malas_evaluadoras(self):
        modelos = [
            modelo("buena", {"error": 0, "habilidad_evaluadora": 1.0, "falsos_positivos": 0.0}),
            modelo("ciega", {"error": 0, "habilidad_evaluadora": 0.0, "falsos_positivos": 0.0}),
            modelo("alarmista", {"error": 0, "habilidad_evaluadora": 1.0, "falsos_positivos": 1.0,
                                 "falsos_positivos_verificables": True}),
        ]
        s = sistema(modelos)
        e = asyncio.run(s.elecciones.celebrar("ordinaria", "prueba"))
        m = e["metricas"]
        self.assertEqual(m["buena"]["calibracion"], 1.0)
        self.assertEqual(m["ciega"]["calibracion"], 0.5)  # acierta los correctos, no detecta errores
        self.assertEqual(m["alarmista"]["calibracion"], 0.5)  # detecta errores pero rechaza los válidos
        resultados = [d["resultado"] for d in m["alarmista"]["calibracion_detalle"]]
        self.assertIn("falso positivo", resultados)
        self.assertEqual(e["jueza_id"], "buena")

    def test_falsos_positivos_en_el_historial(self):
        modelos = [modelo("a"), modelo("b"),
                   modelo("alarmista", {"error": 0, "habilidad_evaluadora": 1.0, "falsos_positivos": 1.0,
                                        "falsos_positivos_verificables": True})]
        s = sistema(modelos, eleccion={"calibracion_minima": 0.0})
        s.preguntar(PREGUNTA)
        metricas = s.memoria.metricas_evaluadora("alarmista")
        self.assertGreaterEqual(metricas["falsos_positivos"], 1)
        self.assertEqual(metricas["precision"], 0.0)


class TestElecciones(unittest.TestCase):
    """7.2 · Elecciones con empate, abstenciones, candidata no disponible y participante nuevo."""

    def test_empate_se_resuelve_con_la_regla_publicada(self):
        s = sistema([modelo("x"), modelo("y")])
        e = asyncio.run(s.elecciones.celebrar("ordinaria"))
        por = e["puntuaciones"]["por_modelo"]
        self.assertEqual(por["x"]["final"], por["y"]["final"])
        self.assertIn("orden fijo por hash", e["desempate"])
        esperado = min(["x", "y"], key=lambda m: sha256(e["periodo"] + m))
        self.assertEqual(e["jueza_id"], esperado)
        self.assertEqual(e["margen"], 0)

    def test_abstencion_y_conflictos(self):
        modelos = [modelo("a"), modelo("b"),
                   modelo("neutral", {"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0, "abstenerse": True})]
        s = sistema(modelos)
        e = asyncio.run(s.elecciones.celebrar())
        self.assertEqual(e["abstenciones"], ["neutral"])
        self.assertEqual(len(e["conflictos"]), 3)  # nadie se vota a sí mismo
        votos = s.bd.todos("SELECT * FROM votos WHERE eleccion_id = ?", (e["id"],))
        self.assertEqual(len(votos), 3)
        with self.assertRaises(sqlite3.DatabaseError):
            s.bd.ejecutar("UPDATE votos SET ranking = '[]' WHERE eleccion_id = ?", (e["id"],))

    def test_candidata_no_disponible_y_suplente(self):
        modelos = [modelo("a"), modelo("b"), modelo("c"), modelo("d")]
        s = sistema(modelos)
        s.fijar_estado_modelo("d", "deshabilitado")
        e = asyncio.run(s.elecciones.asegurar())
        self.assertNotIn("d", e["candidatas"])
        # La jueza se cae durante la tarea: actúa la suplente
        jueza = e["jueza_id"]
        s.reg.modelos[jueza].perfil_demo["fallo"] = {"tipo": "error", "roles": ["jueza"]}
        exp = s.preguntar(PREGUNTA)
        revisiones = exp["revisiones"]
        self.assertEqual(revisiones[0]["jueza_id"], jueza)
        self.assertEqual(revisiones[0]["valida"], 0)
        self.assertEqual(revisiones[-1]["jueza_id"], e["suplente_id"])
        self.assertEqual(exp["tarea"]["integridad"], "completa")
        self.assertTrue(any("no dio una decisión válida" in a for a in exp["tarea"]["avisos"]))

    def test_participante_nuevo_y_mandatos_consecutivos(self):
        s = sistema([modelo("veterana"), modelo("otra")])
        periodo = s.elecciones.periodo_actual()
        # Tres mandatos seguidos de 'veterana' en los periodos anteriores
        from datetime import date, timedelta
        hoy = date.fromisoformat(periodo)
        for i in range(1, 4):
            s.bd.insertar("elecciones", {
                "id": nuevo_id("el"), "periodo": (hoy - timedelta(days=i)).isoformat(), "tipo": "ordinaria",
                "creada_en": ahora_iso(), "version_reglas": "reglas-v1", "reglas": {}, "estado": "completada",
                "jueza_id": "veterana", "suplente_id": "otra"})
        # Llega un modelo nuevo
        s.reg.modelos["novata"] = ModeloInfo(id="novata", nombre="Novata", proveedor="demo", modelo_api="novata",
                                             privado=True, perfil_demo={"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0})
        e = asyncio.run(s.elecciones.celebrar("ordinaria"))
        self.assertFalse(e["elegibilidad"]["veterana"]["elegible"])
        self.assertIn("mandatos consecutivos", e["elegibilidad"]["veterana"]["motivos"][0])
        self.assertTrue(e["elegibilidad"]["novata"]["nueva"])
        self.assertTrue(e["elegibilidad"]["novata"]["elegible"])
        self.assertNotEqual(e["jueza_id"], "veterana")

    def test_jueza_retirada_del_catalogo_provoca_eleccion_extraordinaria(self):
        """Se cambia el catálogo (p. ej. de modelos gratuitos a de pago) con la jueza ya elegida."""
        s = sistema([modelo("a"), modelo("b"), modelo("c")])
        e = asyncio.run(s.elecciones.asegurar())
        for nuevo in ("d", "e", "f"):
            s.reg.modelos[nuevo] = ModeloInfo(id=nuevo, nombre=nuevo.upper(), proveedor="demo", modelo_api=nuevo, privado=True,
                                              perfil_demo={"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0})
        for viejo in e["puntuaciones"]["orden"]:
            s.fijar_estado_modelo(viejo, "deshabilitado")
        exp = s.preguntar(PREGUNTA)
        nueva = s.elecciones.vigente()
        self.assertEqual(nueva["tipo"], "extraordinaria")
        self.assertIn(nueva["jueza_id"], ("d", "e", "f"))
        self.assertEqual(exp["tarea"]["jueza_id"], nueva["jueza_id"])
        self.assertEqual(exp["tarea"]["integridad"], "completa")

    def test_reeleccion_no_se_repite_si_otra_tarea_ya_eligio(self):
        s = sistema([modelo("a"), modelo("b"), modelo("c")])
        e = asyncio.run(s.elecciones.asegurar())
        r = asyncio.run(s.elecciones.reelegir_si_hace_falta(lambda x: True, "prueba"))
        self.assertEqual(r["id"], e["id"])
        self.assertEqual(s.bd.escalar("SELECT COUNT(*) FROM elecciones"), 1)
        r = asyncio.run(s.elecciones.reelegir_si_hace_falta(lambda x: False, "prueba"))
        self.assertNotEqual(r["id"], e["id"])
        self.assertEqual(s.bd.escalar("SELECT COUNT(*) FROM elecciones"), 2)

    def test_sin_candidatas(self):
        s = sistema([modelo("a"), modelo("b")])
        s.fijar_estado_modelo("a", "deshabilitado")
        s.fijar_estado_modelo("b", "deshabilitado")
        e = asyncio.run(s.elecciones.celebrar())
        self.assertEqual(e["estado"], "sin_candidatas")
        self.assertIsNone(e["jueza_id"])

    def test_eleccion_fallida_explica_la_causa_y_no_gasta_cuota(self):
        cuota = {"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0, "fallo": {"tipo": "cuota"}}
        s = sistema([modelo("a", cuota), modelo("b", cuota), modelo("c", cuota)])
        e = asyncio.run(s.elecciones.asegurar())
        self.assertIsNone(e["jueza_id"])
        fallida = s.elecciones.ultima_fallida()
        self.assertEqual(fallida["estado"], "sin_candidatas")
        self.assertIn("429", fallida["elegibilidad"]["a"]["motivos"][0])
        llamadas = s.bd.escalar("SELECT COUNT(*) FROM llamadas")
        # Ni el mantenimiento ni una nueva petición repiten la elección enseguida
        s.mantenimiento()
        asyncio.run(s.elecciones.asegurar())
        self.assertEqual(s.bd.escalar("SELECT COUNT(*) FROM llamadas"), llamadas)
        self.assertEqual(s.bd.escalar("SELECT COUNT(*) FROM elecciones"), 1)


class TestLimitesDeLaJueza(unittest.TestCase):
    """7.2 · La jueza no puede modificar registros históricos ni saltarse los límites."""

    def test_registros_historicos_inmutables(self):
        s = sistema()
        exp = s.preguntar(PREGUNTA)
        tid = exp["tarea"]["id"]
        t, o = _tarea_con_propuesta(s, "icaro")
        s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], None, "atenea")
        intentos = [
            ("UPDATE evaluaciones SET puntuacion_total = 10 WHERE tarea_id = ?", (tid,)),
            ("UPDATE evaluaciones SET justificacion = 'otra' WHERE tarea_id = ?", (tid,)),
            ("DELETE FROM evaluaciones WHERE tarea_id = ?", (tid,)),
            ("UPDATE revisiones_jueza SET accion = 'resolver', contenido = '{}' WHERE tarea_id = ?", (tid,)),
            ("DELETE FROM revisiones_jueza WHERE tarea_id = ?", (tid,)),
            ("UPDATE elecciones SET jueza_id = 'otra'", ()),
            ("DELETE FROM elecciones", ()),
            ("UPDATE auditoria SET actor = 'yo'", ()),
            ("DELETE FROM auditoria", ()),
            ("UPDATE llamadas SET coste_usd = 0 WHERE tarea_id = ?", (tid,)),
            ("DELETE FROM casos_error", ()),
        ]
        for sql, params in intentos:
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.DatabaseError):
                    s.bd.ejecutar(sql, params)
        self.assertTrue(s.aud.verificar()["ok"])

    def test_auditoria_detecta_manipulacion(self):
        s = sistema()
        s.preguntar(PREGUNTA)
        self.assertTrue(s.aud.verificar()["ok"])
        s.bd.ejecutar("DROP TRIGGER auditoria_no_update")  # alguien con acceso directo al fichero
        s.bd.ejecutar("UPDATE auditoria SET actor = 'intruso' WHERE seq = 2")
        r = s.aud.verificar()
        self.assertFalse(r["ok"])
        self.assertEqual(r["primer_fallo"], 2)

    def test_rondas_de_correccion_limitadas(self):
        insistente = {"error": 0, "habilidad_evaluadora": 1, "falsos_positivos": 0, "insistente": True}
        malas = {"error": 0, "habilidad_evaluadora": 0.0, "falsos_positivos": 0}
        s = sistema([modelo("j1", insistente), modelo("j2", insistente), modelo("t1", malas), modelo("t2", malas)],
                    tareas={"max_rondas_correccion": 2, "max_trabajadoras": 2}, eleccion={"calibracion_minima": 0.9})
        exp = s.preguntar(PREGUNTA)
        versiones = max(p["version"] for p in exp["propuestas"])
        self.assertLessEqual(versiones, 3)  # original + 2 rondas como máximo
        acciones = [r["accion"] for r in exp["revisiones"]]
        self.assertLessEqual(acciones.count("solicitar_correcciones"), 2)
        self.assertIn("fallo", acciones)  # la petición fuera de límites se rechaza
        self.assertIn(exp["tarea"]["estado"], ("completada", "completada_parcial"))
        self.assertTrue(exp["tarea"]["respuesta_final"])


def _tarea_con_propuesta(s, modelo_id, etiqueta="P1", sensibilidad="normal", peticion=None):
    peticion = peticion or f"{PREGUNTA} ({nuevo_id('q')})"  # por defecto, cada tarea es una pregunta distinta
    tid = nuevo_id("t")
    s.bd.insertar("tareas", {"id": tid, "creada_en": ahora_iso(), "peticion": peticion, "hash_peticion": sha256(peticion),
                             "estado": "en_curso", "sensibilidad": sensibilidad, "retencion_dias": 30})
    pid = nuevo_id("pr")
    s.bd.insertar("propuestas", {"id": pid, "tarea_id": tid, "modelo_id": modelo_id, "etiqueta": etiqueta, "version": 1,
                                 "hash_peticion": sha256(peticion), "texto": "Sídney", "hash_respuesta": sha256("Sídney"),
                                 "estado": "ok", "creada_en": ahora_iso(), "congelada_en": ahora_iso()})
    return {"id": tid, "sensibilidad": sensibilidad}, {etiqueta: {"id": pid, "modelo_id": modelo_id, "etiqueta": etiqueta}}


def _fila_eval(prop, evaluadora="E1", senala=True):
    return {"propuesta_id": prop["id"], "senala_error": int(senala), "etiqueta_evaluadora": evaluadora,
            "errores_senalados": [{"verificable": True, "categoria": "conocimiento", "problema": "Dato falso"}]}


class TestErrores(unittest.TestCase):
    """7.2 · Un error no confirmado no activa una sanción. Regla de dos errores consecutivos."""

    def decision(self, evidencia):
        return {"errores_confirmados": [{"propuesta": "P1", "categoria": "conocimiento",
                                         "descripcion": "Capital incorrecta", "evidencia": evidencia}]}

    def test_confirmacion_requiere_evidencia_y_corroboracion(self):
        s = sistema()
        # a) sin evidencia → sospecha
        t, o = _tarea_con_propuesta(s, "icaro")
        c = s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision(""), "atenea")
        self.assertEqual([x["estado"] for x in c], ["sospechoso"])
        # b) con evidencia pero sin corroboración → sospecha
        t, o = _tarea_con_propuesta(s, "icaro")
        c = s.aprendizaje.registrar_errores(t, o, [], [], self.decision("Canberra es la capital"), "atenea")
        self.assertEqual([x["estado"] for x in c], ["sospechoso"])
        # c) evidencia + una evaluadora independiente → confirmado
        t, o = _tarea_con_propuesta(s, "icaro")
        c = s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision("Canberra es la capital"), "atenea")
        self.assertEqual([x["estado"] for x in c], ["confirmado"])
        # d) si la jueza es la autora, una sola señal no basta
        t, o = _tarea_con_propuesta(s, "atenea")
        c = s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision("Canberra"), "atenea")
        self.assertEqual([x["estado"] for x in c], ["sospechoso"])
        # e) la comprobación determinista confirma por sí sola
        t, o = _tarea_con_propuesta(s, "icaro")
        evid = [{"propuesta": "P1", "veredicto": "incorrecta", "detalle": "17*24 = 408", "version": 1}]
        c = s.aprendizaje.registrar_errores(t, o, [], evid, None, "atenea")
        self.assertEqual([(x["estado"], x["origen"]) for x in c], [("confirmado", "verificador")])

    def test_error_no_confirmado_no_sanciona(self):
        s = sistema()
        for _ in range(3):
            t, o = _tarea_con_propuesta(s, "icaro")
            s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision(""), "atenea")
            s.bd.actualizar("tareas", t["id"], {"estado": "completada"})
            self.assertIsNone(s.aprendizaje.comprobar_consecutivos("icaro"))
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "activo")

    def test_dos_errores_seguidos_llevan_a_recuperacion(self):
        s = sistema()
        for i in range(2):
            t, o = _tarea_con_propuesta(s, "icaro")
            s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision("Canberra"), "atenea")
            s.bd.actualizar("tareas", t["id"], {"estado": "completada"})
            rec = s.aprendizaje.comprobar_consecutivos("icaro")
            if i == 0:
                self.assertIsNone(rec)
        self.assertIsNotNone(rec)
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "en_recuperacion")
        # Mientras está en recuperación no trabaja con normalidad
        exp = s.preguntar(PREGUNTA)
        self.assertNotIn("icaro", exp["tarea"]["trabajadoras"])
        self.assertTrue(any("recuperación" in a for a in exp["tarea"]["avisos"]))

    def test_la_misma_pregunta_repetida_cuenta_una_vez(self):
        s = sistema(aprendizaje={"recuperacion_automatica": False})
        for _ in range(3):
            t, o = _tarea_con_propuesta(s, "icaro", peticion="Misma pregunta")
            s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision("Canberra"), "atenea")
            s.bd.actualizar("tareas", t["id"], {"estado": "completada"})
            self.assertIsNone(s.aprendizaje.comprobar_consecutivos("icaro"))
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "activo")

    def test_ciclo_completo_de_recuperacion(self):
        torpe = {"error": 1.0, "habilidad_evaluadora": 0.0, "falsos_positivos": 0}  # nunca saldrá jueza
        modelos = [modelo("atenea"), modelo("minerva"), modelo("hermes"), modelo("torpe", torpe)]
        s = sistema(modelos, eleccion={"calibracion_minima": 0.9})
        s.preguntar("¿Cuál es la capital de Australia?")
        s.preguntar("¿Quién escribió Don Quijote de la Mancha?")
        recs = s.bd.todos("SELECT * FROM recuperaciones WHERE modelo_id = 'torpe' ORDER BY creada_en")
        self.assertTrue(recs, "dos errores confirmados seguidos deben abrir una recuperación")
        primera = recs[0]
        self.assertIn(primera["estado"], ("superada", "no_superada"))
        pruebas = s.bd.todos("SELECT * FROM pruebas_recuperacion WHERE recuperacion_id = ?", (primera["id"],))
        self.assertEqual(len(pruebas), 3)
        self.assertTrue(primera["explicacion"] and primera["leccion"])
        estado = s.memoria.estado_modelo("torpe")
        if primera["estado"] == "superada":
            self.assertEqual(estado["estado"], "activo")
            self.assertIsNotNone(estado["reincorporado_en"])
        else:
            self.assertEqual(estado["estado"], "en_recuperacion")
            self.assertTrue(any(r["estado"] == "no_superada_reintentable" for r in recs))
        lecciones = s.memoria.lecciones_activas("torpe")
        self.assertTrue(any(l["texto"].startswith("[Recuperación]") for l in lecciones))

    def test_recuperacion_interrumpida_vuelve_a_la_cola(self):
        from sara.core import Sara
        s = sistema(aprendizaje={"recuperacion_automatica": False})
        s.bd.insertar("recuperaciones", {"id": "rc_x", "modelo_id": "icaro", "estado": "en_curso", "intento": 1,
                                         "creada_en": ahora_iso()})
        s2 = Sara(s.cfg, bd=s.bd, registro=s.reg)  # «reinicio» con la misma base de datos
        self.assertEqual(s2.bd.uno("SELECT estado FROM recuperaciones WHERE id = 'rc_x'")["estado"], "pendiente")
        self.assertEqual([r["id"] for r in s2.aprendizaje.pendientes()], ["rc_x"])

    def test_reactivar_a_mano_anula_la_recuperacion(self):
        s = sistema(aprendizaje={"recuperacion_automatica": False})
        for _ in range(2):
            t, o = _tarea_con_propuesta(s, "icaro")
            s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision("Canberra"), "atenea")
            s.bd.actualizar("tareas", t["id"], {"estado": "completada"})
            s.aprendizaje.comprobar_consecutivos("icaro")
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "en_recuperacion")
        s.fijar_estado_modelo("icaro", "activo", actor="humano")
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "activo")
        self.assertEqual(s.aprendizaje.pendientes(), [])
        self.assertEqual(s.bd.uno("SELECT estado FROM recuperaciones")["estado"], "anulada")

    def test_revision_humana_descarta_error_y_anula_recuperacion(self):
        s = sistema(aprendizaje={"recuperacion_automatica": False})
        casos = []
        for _ in range(2):
            t, o = _tarea_con_propuesta(s, "icaro")
            casos += s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [], self.decision("Canberra"), "atenea")
            s.bd.actualizar("tareas", t["id"], {"estado": "completada"})
            s.aprendizaje.comprobar_consecutivos("icaro")
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "en_recuperacion")
        s.aprendizaje.descartar_humano(casos[-1]["id"], "La respuesta era válida", "humano")
        self.assertEqual(s.memoria.estado_modelo("icaro")["estado"], "activo")


class TestConversaciones(unittest.TestCase):
    """Una pregunta de seguimiento lleva los intercambios previos a todos los modelos por igual."""

    def setUp(self):
        ProveedorDemo.registro = []

    def tearDown(self):
        ProveedorDemo.registro = None

    def test_seguimiento_lleva_el_mismo_contexto_a_todos(self):
        s = sistema()
        t1 = s.preguntar(PREGUNTA)["tarea"]
        self.assertEqual(t1["conversacion_id"], t1["id"])
        self.assertIsNone(t1["contexto"])
        ProveedorDemo.registro = []
        t2 = s.preguntar("¿Y desde cuándo?", conversacion=t1["id"])["tarea"]
        self.assertEqual(t2["conversacion_id"], t1["id"])
        self.assertEqual(t2["contexto"]["tareas"], [t1["id"]])
        trabajadoras = [c for c in ProveedorDemo.registro if c["rol"] == "trabajadora"]
        self.assertGreaterEqual(len(trabajadoras), 2)
        self.assertEqual(len({c["prompt"] for c in trabajadoras}), 1, "todas deben recibir exactamente lo mismo")
        prompt = trabajadoras[0]["prompt"]
        self.assertIn(PREGUNTA, prompt)
        self.assertIn(t1["respuesta_final"][:40], prompt)
        self.assertIn("no la des por verificada", prompt)
        self.assertTrue(prompt.endswith("¿Y desde cuándo?"))
        for rol in ("evaluadora", "jueza"):
            llamadas = [c for c in ProveedorDemo.registro
                        if c["rol"] == rol and not (c["context"].get("datos") or {}).get("calibracion")]
            self.assertTrue(llamadas, rol)
            self.assertTrue(all(PREGUNTA in c["prompt"] for c in llamadas), rol)
        # Seguir desde cualquier mensaje mantiene la misma conversación y el orden de los intercambios.
        t3 = s.crear_tarea("¿Algo más?", conversacion=t2["id"])
        self.assertEqual(t3["conversacion_id"], t1["id"])
        _, info = s.entrada_modelos(s.tarea(t3["id"]))
        self.assertEqual(info["tareas"], [t1["id"], t2["id"]])
        self.assertEqual({f["conversacion_id"] for f in s.listar_tareas()}, {t1["id"]})

    def test_las_comprobaciones_automaticas_solo_miran_la_pregunta_actual(self):
        s = sistema()
        t1 = s.preguntar("¿Cuánto es 48271 × 3659?")["tarea"]
        exp = s.preguntar("Explícame el método que has usado", conversacion=t1["id"])
        traza = (exp["tarea"]["resolucion"] or {}).get("trazabilidad") or {}
        self.assertEqual(traza.get("comprobaciones_deterministas") or [], [])

    def test_una_conversacion_sensible_sigue_siendolo(self):
        s = sistema()
        t1 = s.crear_tarea("Mis datos médicos son estos", sensibilidad="sensible")
        t2 = s.crear_tarea("¿Y ahora qué hago?", conversacion=t1["id"])
        self.assertEqual(t2["sensibilidad"], "sensible")

    def test_conversacion_inexistente(self):
        s = sistema()
        with self.assertRaises(ErrorValidacion):
            s.crear_tarea("Hola", conversacion="t_noexiste")

    def test_misma_pregunta_en_conversaciones_distintas_no_es_duplicada(self):
        s = sistema()
        a = s.crear_tarea("Primera A")
        b = s.crear_tarea("Primera B")
        x = s.crear_tarea("¿Por qué?", conversacion=a["id"])
        y = s.crear_tarea("¿Por qué?", conversacion=b["id"])
        self.assertFalse(y.get("duplicada"))
        self.assertNotEqual(x["id"], y["id"])

    def test_base_de_datos_anterior_se_migra(self):
        import re
        import tempfile
        from sara import db as modulo_bd
        antigua = re.search(r"CREATE TABLE IF NOT EXISTS tareas \((.*?)\n\);", modulo_bd.ESQUEMA, re.S).group(0)
        antigua = antigua.replace(",\n    conversacion_id TEXT,\n    contexto TEXT,\n    tipo TEXT,\n    objetivo TEXT", "")
        self.assertNotIn("conversacion_id", antigua)
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "vieja.db")
            con = sqlite3.connect(ruta)
            con.executescript(antigua)
            con.execute("INSERT INTO tareas(id, creada_en, peticion, hash_peticion, estado, retencion_dias) "
                        "VALUES ('t_antigua', '2026-12-01T10:00:00.000+00:00', 'Hola', 'x', 'completada', 30)")
            con.commit()
            con.close()
            bd = modulo_bd.BD(ruta)
            columnas = {f[1] for f in bd.conn.execute("PRAGMA table_info(tareas)")}
            self.assertTrue({"conversacion_id", "contexto", "tipo", "objetivo"} <= columnas)
            self.assertEqual(bd.uno("SELECT peticion FROM tareas WHERE id = 't_antigua'")["peticion"], "Hola")
            bd.conn.close()


class TestAuditoriaServidor(unittest.TestCase):
    """Modo de auditoría: SARA recoge datos por SSH (aquí, del propio equipo) y las IA auditan."""

    def setUp(self):
        import tempfile
        from sara.servidores import Servidores
        self.dir = tempfile.TemporaryDirectory()
        self.s = sistema()
        self.s.servidores = Servidores(Path(self.dir.name) / "servidores.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_validacion_de_comandos(self):
        from sara.servidores import validar_comando
        for bueno in ("ss -tulpn", "sudo -n sshd -T", "journalctl -u ssh --since '-1 day' | grep Failed | tail -20",
                      "docker inspect vaultwarden", "apt-get -s upgrade", "grep -i password /etc/ssh/sshd_config"):
            self.assertTrue(validar_comando(bueno)[0], bueno)
        for malo in ("rm -rf /", "ls; rm x", "cat /etc/shadow", "cat /opt/vw/.env", "systemctl restart ssh",
                     "docker exec vw sh", "find / -exec rm {} +", "echo x > /tmp/x", "cat $(ls)", "iptables -F",
                     "apt-get install nmap", "sudo ss -tulpn", "awk '{print}' /etc/passwd", "cat /root/.ssh/id_ed25519"):
            self.assertFalse(validar_comando(malo)[0], malo)

    def test_comprobacion_activa_solo_contra_el_propio_servidor(self):
        from sara.servidores import validar_comando
        # Comprobación empírica permitida: siempre contra la propia máquina y sin enviar ataques.
        for bueno in ("curl -sI http://127.0.0.1:8080", "curl -s https://localhost/api/version",
                      "nc -w3 127.0.0.1 80", "openssl s_client -connect 127.0.0.1:443",
                      "sudo -n nc -w3 127.0.0.1 8200 | head -5"):
            self.assertTrue(validar_comando(bueno)[0], bueno)
        # Atacar, sondear otras máquinas o cambiar estado: rechazado.
        for malo in ("curl http://10.0.0.5/", "curl -s http://example.com", "nc -w3 10.0.0.5 22",
                     "curl -X POST --data user=admin http://127.0.0.1/login", "curl -O http://127.0.0.1/x.sh",
                     "nc -e /bin/sh 127.0.0.1 4444", "curl -L http://127.0.0.1/", "nc -lvp 4444"):
            self.assertFalse(validar_comando(malo)[0], malo)

    def test_redaccion_de_secretos(self):
        from sara.servidores import redactar
        texto = redactar("ADMIN_TOKEN=abc123456\n  - SMTP_PASSWORD=x9\npassword: hunter2\nPasswordAuthentication no\n"
                         "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----")
        for secreto in ("abc123456", "x9", "hunter2", "AAAA"):
            self.assertNotIn(secreto, texto)
        self.assertIn("PasswordAuthentication no", texto)

    def test_servidor_exige_autorizacion(self):
        with self.assertRaises(ValueError):
            self.s.servidores.guardar({"nombre": "x", "host": "10.0.0.1"})
        with self.assertRaises(ValueError):
            self.s.servidores.guardar({"nombre": "x", "host": "10.0.0.1; rm", "autorizado": True})

    def test_auditoria_completa_del_propio_equipo(self):
        srv = self.s.servidores.guardar({"nombre": "Este equipo", "host": "local", "autorizado": True})
        ProveedorDemo.registro = []
        try:
            t = self.s.crear_auditoria(srv["id"])
            exp = self.s.ejecutar(t["id"])
        finally:
            registro, ProveedorDemo.registro = ProveedorDemo.registro, None
        self.assertEqual(exp["tarea"]["tipo"], "auditoria")
        self.assertTrue(exp["tarea"]["respuesta_final"])
        ev = self.s.evidencias(t["id"])
        catalogo = [e for e in ev if e["ronda"] == 0]
        self.assertGreater(len(catalogo), 30)
        self.assertTrue(any(e["estado"] == "ejecutado" and "PRETTY_NAME" in (e["salida"] or "") for e in catalogo))
        investigacion = [e for e in ev if e["ronda"] == 1]
        self.assertTrue(any(e["estado"] == "rechazado" and e["comando"] == "cat /etc/shadow" for e in investigacion))
        self.assertTrue(any(e["estado"] == "ejecutado" for e in investigacion))
        # Todas las trabajadoras reciben exactamente los mismos datos y sin saber qué IA pidió cada comando.
        prompts_trab = {c["prompt"] for c in registro if c["rol"] == "trabajadora"}
        self.assertEqual(len(prompts_trab), 1)
        datos = prompts_trab.pop()
        self.assertTrue(datos.startswith("## Tarea: auditoría de seguridad"))
        self.assertIn("cat /etc/shadow", datos)  # aparece como rechazado, sin su salida
        for e in investigacion:
            self.assertNotIn(e["pedido_por"], datos)
        # La jueza recibe los datos y las reglas para unir (no recortar) los hallazgos.
        prompts_jueza = [c["prompt"] for c in registro if c["rol"] == "jueza"]
        self.assertTrue(prompts_jueza and all("Cómo unir los informes" in x and "PRETTY_NAME" in x for x in prompts_jueza))
        self.assertIn("Plan de acción", datos)
        # Seguimiento: la pregunta siguiente lleva el informe como contexto.
        t2 = self.s.crear_tarea("¿Cómo arreglo el primer punto?", conversacion=t["id"])
        texto, _ = self.s.entrada_modelos(self.s.tarea(t2["id"]))
        self.assertIn(exp["tarea"]["respuesta_final"][:60], texto)

    def test_fallo_de_conexion(self):
        srv = self.s.servidores.guardar({"nombre": "Inexistente", "host": "servidor-que-no-existe.invalid",
                                         "usuario": "sara", "autorizado": True})
        exp = self.s.ejecutar(self.s.crear_auditoria(srv["id"])["id"])
        self.assertEqual(exp["tarea"]["estado"], "fallida")

    def test_plan_de_arreglos(self):
        srv = self.s.servidores.guardar({"nombre": "Este equipo", "host": "local", "autorizado": True})
        ProveedorDemo.registro = []
        try:
            t = self.s.crear_auditoria(srv["id"])
            self.s.ejecutar(t["id"])
            arreglos = self.s.planificar_arreglos(t["id"])
        finally:
            ProveedorDemo.registro = None
        # El arreglo de SSH es aplicable; el de Filebrowser queda como manual.
        ssh = next((a for a in arreglos if "SSH" in a["hallazgo"]), None)
        self.assertIsNotNone(ssh)
        self.assertFalse(ssh["manual"])
        self.assertEqual(ssh["estado"], "propuesto")
        self.assertTrue(ssh["acceso_critico"])
        self.assertTrue(any(a["manual"] and a["estado"] == "manual" for a in arreglos))

    def test_aplicar_arreglo_con_copia_y_verificacion(self):
        import tempfile, os
        srv = self.s.servidores.guardar({"nombre": "Este equipo", "host": "local", "autorizado": True})
        t = self.s.crear_auditoria(srv["id"])  # tarea de tipo auditoría (no hace falta ejecutarla)
        fd, ruta = tempfile.mkstemp(prefix="sara_fix_", suffix=".conf")
        os.write(fd, b"PasswordAuthentication yes\n"); os.close(fd)
        try:
            self.s.bd.insertar("arreglos", {
                "id": "arr_ok", "tarea_id": t["id"], "orden": 0, "hallazgo": "Prueba", "gravedad": "alta",
                "categoria": "ssh", "descripcion": "", "comandos": [f"sed -i 's/yes/no/' {ruta}"], "ficheros": [ruta],
                "verificar": f"grep PasswordAuthentication {ruta}", "espera": "PasswordAuthentication no", "recargar": "",
                "acceso_critico": False, "manual": False, "nota_manual": "", "estado": "propuesto", "ts": "2026-01-01T00:00:00Z"})
            self.s.aplicar_arreglos(t["id"], ["arr_ok"])
            a = self.s.bd.uno("SELECT * FROM arreglos WHERE id = 'arr_ok'")
            self.assertEqual(a["estado"], "aplicado")
            self.assertIn("PasswordAuthentication no", open(ruta).read())
            copia = next(iter(a["respaldo"].values()))
            self.assertIn("PasswordAuthentication yes", open(copia).read())  # la copia guarda el original
            os.remove(copia)
        finally:
            os.remove(ruta)

    def test_arreglo_que_falla_se_revierte(self):
        import tempfile, os
        srv = self.s.servidores.guardar({"nombre": "Este equipo", "host": "local", "autorizado": True})
        t = self.s.crear_auditoria(srv["id"])
        fd, ruta = tempfile.mkstemp(prefix="sara_fix_", suffix=".conf")
        os.write(fd, b"original\n"); os.close(fd)
        try:
            self.s.bd.insertar("arreglos", {
                "id": "arr_mal", "tarea_id": t["id"], "orden": 0, "hallazgo": "Prueba", "gravedad": "alta",
                "categoria": "otro", "descripcion": "", "comandos": [f"sed -i 's/original/cambiado/' {ruta}"], "ficheros": [ruta],
                "verificar": f"grep imposible {ruta}", "espera": "esto no aparecerá nunca", "recargar": "",
                "acceso_critico": False, "manual": False, "nota_manual": "", "estado": "propuesto", "ts": "2026-01-01T00:00:00Z"})
            self.s.aplicar_arreglos(t["id"], ["arr_mal"])
            a = self.s.bd.uno("SELECT * FROM arreglos WHERE id = 'arr_mal'")
            self.assertEqual(a["estado"], "fallido")
            self.assertEqual(open(ruta).read(), "original\n")  # se revirtió al original
            for copia in (a["respaldo"] or {}).values():
                if os.path.exists(copia):
                    os.remove(copia)
        finally:
            os.remove(ruta)

    def test_un_comando_peligroso_no_se_aplica(self):
        srv = self.s.servidores.guardar({"nombre": "Este equipo", "host": "local", "autorizado": True})
        t = self.s.crear_auditoria(srv["id"])
        self.s.bd.insertar("arreglos", {
            "id": "arr_peligro", "tarea_id": t["id"], "orden": 0, "hallazgo": "x", "gravedad": "alta", "categoria": "otro",
            "descripcion": "", "comandos": ["rm -rf /"], "ficheros": [], "verificar": "", "espera": "", "recargar": "",
            "acceso_critico": False, "manual": False, "nota_manual": "", "estado": "propuesto", "ts": "2026-01-01T00:00:00Z"})
        self.s.aplicar_arreglos(t["id"], ["arr_peligro"])
        a = self.s.bd.uno("SELECT * FROM arreglos WHERE id = 'arr_peligro'")
        self.assertEqual(a["estado"], "fallido")
        self.assertIn("No se aplica", a["salida_despues"])


class TestPrivacidadCostesRetencion(unittest.TestCase):
    def test_peticion_sensible_solo_modelos_privados(self):
        api = ApiFalsa()
        api.modo = "llm"
        try:
            locales = [modelo(f"local{i}", proveedor="local", modelo_api=f"local-{i}", privado=True) for i in range(3)]
            externo = modelo("externo", proveedor="nube", modelo_api="modelo-externo", privado=False)
            s = sistema(locales + [externo], modo_demo="auto",
                        proveedores={"local": {"tipo": "openai", "url_base": api.url, "variable_clave": None},
                                     "nube": {"tipo": "openai", "url_base": api.url, "variable_clave": None}})
            self.assertFalse(s.reg.modo_demo_activo())
            exp = s.preguntar("Mis datos médicos: ¿qué hago?", sensibilidad="sensible")
            self.assertNotIn("externo", exp["tarea"]["trabajadoras"])
            self.assertNotEqual(exp["tarea"]["jueza_id"], "externo")
            self.assertTrue(any("sensible" in a for a in exp["tarea"]["avisos"]))
            # La petición del usuario nunca llegó al modelo externo (solo la calibración de la elección)
            al_externo = json.dumps([p["cuerpo"] for p in api.peticiones if p["cuerpo"].get("model") == "modelo-externo"],
                                    ensure_ascii=False)
            self.assertNotIn("Mis datos médicos", al_externo)
            self.assertIn("Mis datos médicos", json.dumps([p["cuerpo"] for p in api.peticiones], ensure_ascii=False))
        finally:
            api.cerrar()

    def test_demo_si_no_hay_modelos_reales_suficientes(self):
        """Un solo modelo real (p. ej. uno de Ollama) no basta: se sigue en modo demostración."""
        demo = [modelo("a"), modelo("b"), modelo("c")]
        reales = [modelo("ollama-x", proveedor="local", modelo_api="x"), modelo("ollama-y", proveedor="local", modelo_api="y")]
        prov = {"local": {"tipo": "openai", "url_base": "http://127.0.0.1:9", "variable_clave": None}}
        s = sistema(demo + reales[:1], proveedores=prov)
        self.assertTrue(s.reg.modo_demo_activo())
        self.assertIn("Solo hay 1 modelo real", s.reg.motivo_demo())
        self.assertEqual({m.id for m in s.reg.disponibles()}, {"a", "b", "c"})  # nunca se mezclan
        self.assertIn("En pausa", s.reg.disponibilidad(s.reg.modelos["ollama-x"])[1])
        self.assertEqual(s.preguntar(PREGUNTA)["tarea"]["estado"], "completada")
        s2 = sistema(demo + reales, proveedores=prov)
        self.assertFalse(s2.reg.modo_demo_activo())
        self.assertIsNone(s2.reg.motivo_demo())
        self.assertEqual({m.id for m in s2.reg.disponibles()}, {"ollama-x", "ollama-y"})

    def test_tareas_sensibles_no_generan_lecciones(self):
        s = sistema()
        t, o = _tarea_con_propuesta(s, "icaro", sensibilidad="sensible")
        casos = s.aprendizaje.registrar_errores(t, o, [_fila_eval(o["P1"])], [],
                                                {"errores_confirmados": [{"propuesta": "P1", "categoria": "conocimiento",
                                                                          "descripcion": "x", "evidencia": "y"}]}, "atenea")
        self.assertEqual(casos[0]["estado"], "confirmado")
        self.assertEqual(s.memoria.lecciones_activas("icaro"), [])

    def test_presupuesto_diario_y_de_tarea(self):
        s = sistema(tareas={"presupuesto_diario_usd": 0.001, "presupuesto_tarea_usd": 0.0005})
        s.bd.insertar("llamadas", {"id": nuevo_id("ll"), "ts_inicio": ahora_iso(), "modelo_id": "atenea", "rol": "trabajadora",
                                   "estado": "ok", "coste_usd": 0.002})
        with self.assertRaises(ErrorValidacion) as ctx:
            s.crear_tarea(PREGUNTA)
        self.assertEqual(ctx.exception.codigo, 429)
        # Presupuesto de tarea agotado: la jueza no puede pedir correcciones
        torpe = {"error": 1.0, "habilidad_evaluadora": 1, "falsos_positivos": 0}
        s2 = sistema([modelo("a"), modelo("b"), modelo("c"), modelo("t", torpe)])
        exp = s2.preguntar(PREGUNTA, presupuesto_usd=0.0)
        self.assertEqual(max(p["version"] for p in exp["propuestas"]), 1)
        self.assertTrue(any("Presupuesto" in a for a in exp["tarea"]["avisos"]))

    def test_retencion_borra_contenido_y_conserva_metricas(self):
        s = sistema()
        exp = s.preguntar(PREGUNTA, retencion_dias=1)
        tid = exp["tarea"]["id"]
        s.bd.ejecutar("UPDATE tareas SET expira_en = '2000-01-01T00:00:00+00:00' WHERE id = ?", (tid,))
        self.assertEqual(s.memoria.purgar_expirados(), 1)
        t = s.tarea(tid)
        self.assertEqual(t["peticion"], TOMBSTONE)
        self.assertEqual(t["contenido_eliminado"], 1)
        self.assertTrue(all(p["texto"] == TOMBSTONE for p in s.bd.todos("SELECT texto FROM propuestas WHERE tarea_id = ?", (tid,))))
        self.assertTrue(all(e["justificacion"] == TOMBSTONE for e in s.bd.todos("SELECT justificacion FROM evaluaciones WHERE tarea_id = ?", (tid,))))
        self.assertIsNotNone(t["confianza"])  # las métricas se conservan
        self.assertEqual(s.memoria.purgar_expirados(), 0)

    def test_peticion_repetida_en_marcha_no_se_duplica(self):
        s = sistema()
        t1 = s.crear_tarea("¿Cuál es la capital de Australia?")
        t2 = s.crear_tarea("¿Cuál es la capital de Australia?")
        self.assertEqual(t1["id"], t2["id"])
        self.assertTrue(t2["duplicada"])
        t3 = s.crear_tarea("¿Cuál es la capital de Australia?", sensibilidad="sensible")
        self.assertNotEqual(t1["id"], t3["id"])  # otras opciones: otra tarea
        s.ejecutar(t1["id"])
        t4 = s.crear_tarea("¿Cuál es la capital de Australia?")
        self.assertNotEqual(t1["id"], t4["id"])  # la anterior ya terminó: se puede volver a preguntar
        self.assertEqual(s.bd.escalar("SELECT COUNT(*) FROM tareas"), 3)

    def test_validaciones_de_entrada(self):
        s = sistema()
        for kwargs in ({"peticion": ""}, {"peticion": "x" * 30000}, {"peticion": "hola", "sensibilidad": "secreta"},
                       {"peticion": "hola", "retencion_dias": 0}, {"peticion": "hola", "modelos": ["no-existe"]}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ErrorValidacion):
                    s.crear_tarea(**kwargs)


class TestVerificadoresYUtilidades(unittest.TestCase):
    def test_extraer_expresion(self):
        self.assertEqual(verifiers.extraer_expresion("¿Cuánto es 17 × 24?").strip(), "17 × 24")
        self.assertIsNotNone(verifiers.extraer_expresion("Calcula 2^10"))
        self.assertIsNone(verifiers.extraer_expresion("¿Cuál es la capital de Australia?"))
        self.assertIsNone(verifiers.extraer_expresion("Escribe un ensayo largo sobre la historia del cálculo 3 + 4 en la Antigüedad y su influencia"))
        self.assertEqual(verifiers.calcular("1234 + 5678 × 3"), 18268)
        self.assertEqual(verifiers.calcular("3,5 * 2"), 7)

    def test_comprobar_propuesta(self):
        c = verifiers.calcular("17*24")
        self.assertEqual(verifiers.comprobar_propuesta("17 × 24 = **408**", "17 × 24", c)[0], "correcta")
        self.assertEqual(verifiers.comprobar_propuesta("El resultado es 418.", "17 × 24", c)[0], "incorrecta")
        self.assertEqual(verifiers.comprobar_propuesta("No lo sé.", "17 × 24", c)[0], "indeterminada")
        grande = verifiers.calcular("1000*1000")
        self.assertEqual(verifiers.comprobar_propuesta("Son 1.000.000", "1000*1000", grande)[0], "correcta")

    def test_cuenta_dentro_de_una_peticion_larga(self):
        instruccion = ("\n\nRazona paso a paso de forma breve. Incluye una línea con este formato exacto: "
                       "RESPUESTA: <solo el resultado>. Escribe los números sin separador de miles y usa la coma para los decimales.")
        expr = verifiers.extraer_expresion("Calcula 646 × 294 − 1515 + 648." + instruccion)
        self.assertEqual(expr, "646 × 294 − 1515 + 648")          # «−» tipográfico incluido
        self.assertEqual(verifiers.calcular(expr), 189057)
        self.assertEqual(verifiers.extraer_expresion("Calcula 3,7 − 3,34." + instruccion), "3,7 − 3,34")
        self.assertEqual(verifiers.extraer_expresion("Calcula 646 × 294 y explica los pasos."), "646 × 294")

    def test_no_comprueba_lo_que_no_es_inequivoco(self):
        for peticion in ("Si x = 3 + 2, ¿cuánto vale x al cuadrado?",
                         "Calcula el área de un círculo de radio 3 + 2",
                         "Calcula 3 + 4 y multiplícalo por 2",
                         "Calcula 3 + 4 por el número de días de la semana",
                         "Calcula 10 / 3 y redondea a dos decimales",
                         "Calcula el doble de 3 + 4",
                         "¿Cuánto es 1.234 + 5.678?",                 # ¿miles o decimales?
                         "¿Qué día de la semana fue el 12/10/1492?",    # una fecha no es una división
                         "Calcula 20 % 7",                              # ¿porcentaje o resto?
                         "Tengo 3 cajas. Calcula 3 + 4."):
            self.assertIsNone(verifiers.extraer_expresion(peticion), peticion)
        for peticion in ("¿Qué día de la semana será 100 días después del 1 de enero de 2025?",
                         "¿Qué día de la semana fue el 25 de octubre de 1917 en el calendario juliano?",
                         "¿Qué día de la semana fue el 12 de octubre de 1492?",
                         "¿Cuántos días laborables faltan para el 10 de marzo de 2024 desde el 1 de marzo de 2024?",
                         "Del 10 de marzo de 2025 al 20 de marzo de 2025, ¿cuántos días de vacaciones tengo?",
                         "¿Cuántas veces aparece la letra «a» en la palabra «árbol»?",
                         "¿Qué número es mayor: 1.234 o 1,5?"):
            self.assertEqual(verifiers.comprobaciones(peticion), [], peticion)

    def test_manda_la_respuesta_declarada(self):
        c = verifiers.calcular("17*24")
        def v(texto, expr="17 × 24", correcto=c):
            return verifiers.comprobar_propuesta(texto, expr, correcto)[0]
        self.assertEqual(v("17 × 24 = 408 según P1, pero yo creo que no.\n\nRESPUESTA: 418"), "incorrecta")
        self.assertEqual(v("Hago la cuenta…\n\n**RESPUESTA:** 408"), "correcta")
        self.assertEqual(v("RESPUESTA: 616.271", "616 × 1000 + 271", verifiers.calcular("616*1000+271")), "correcta")
        self.assertEqual(v("RESPUESTA: 616 271", "616 × 1000 + 271", verifiers.calcular("616*1000+271")), "correcta")
        self.assertEqual(v("RESPUESTA: \u221222", "10 − 32", verifiers.calcular("10-32")), "correcta")
        self.assertIn("la propuesta da 418", verifiers.comprobar_propuesta("RESPUESTA: 418 (17 × 24)", "17 × 24", c)[1])
        tercio = verifiers.calcular("10/3")
        self.assertEqual(v("RESPUESTA: 3,33", "10 / 3", tercio), "correcta")        # redondeo de un periódico
        self.assertEqual(v("RESPUESTA: 3,3", "10 / 3", tercio), "indeterminada")
        self.assertEqual(v("RESPUESTA: 3,34", "10 / 3", tercio), "incorrecta")
        exacto = verifiers.calcular("3,7 - 3,34")
        self.assertEqual(v("RESPUESTA: 0,36", "3,7 − 3,34", exacto), "correcta")
        self.assertEqual(v("RESPUESTA: 0,4", "3,7 − 3,34", exacto), "incorrecta")   # tiene resultado exacto corto
        self.assertEqual(v("RESPUESTA: 0,46", "3,7 − 3,34", exacto), "incorrecta")
        grande = verifiers.calcular("2^64")
        self.assertEqual(v("RESPUESTA: 18.446.744.073.709.551.616", "2^64", grande), "correcta")
        self.assertEqual(v("Es enorme: unos 1,8447 × 10^19.", "2^64", grande), "indeterminada")
        self.assertEqual(v("RESPUESTA: 1.84e19", "2^64", grande), "indeterminada")
        self.assertEqual(v("RESPUESTA: 2,1 × 10^19", "2^64", grande), "incorrecta")

    def test_calendario(self):
        sem = verifiers.comprobaciones("¿Qué día de la semana fue (o será) el 2 de julio de 1862?")[0]
        self.assertEqual(sem.resultado, "el 2 de julio de 1862 es miércoles")
        self.assertEqual(sem.juzgar("Razono…\nRESPUESTA: miércoles")[0], "correcta")
        self.assertEqual(sem.juzgar("Razono…\nRESPUESTA: Jueves")[0], "incorrecta")
        self.assertEqual(sem.juzgar("Puede ser martes o miércoles.")[0], "indeterminada")
        ingles = verifiers.comprobaciones("What day of the week was July 4, 1776?")[0]
        self.assertEqual(ingles.juzgar("Answer: Thursday")[0], "correcta")
        faltan = verifiers.comprobaciones("Si hoy es 13 de octubre de 2027, ¿cuántos días faltan para el 17 de febrero de 2028?")[0]
        self.assertIn("127 días", faltan.resultado)
        self.assertEqual(faltan.juzgar("RESPUESTA: 127")[0], "correcta")
        self.assertEqual(faltan.juzgar("RESPUESTA: 126")[0], "incorrecta")
        entre = verifiers.comprobaciones("¿Cuántos días hay entre el 1 de marzo de 2024 y el 10 de marzo de 2024?")[0]
        self.assertEqual(entre.juzgar("RESPUESTA: 9")[0], "correcta")
        self.assertEqual(entre.juzgar("RESPUESTA: 8")[0], "indeterminada")         # quien cuenta solo los de en medio
        self.assertEqual(entre.juzgar("RESPUESTA: 12")[0], "incorrecta")

    def test_letras_y_comparacion(self):
        letras = verifiers.comprobaciones("¿Cuántas veces aparece la letra «r» en la palabra «ferrocarrilero»?")[0]
        self.assertEqual(letras.juzgar("f-e-r-r-o…\nRESPUESTA: 5")[0], "correcta")
        self.assertEqual(letras.juzgar("RESPUESTA: 4")[0], "incorrecta")
        self.assertEqual(letras.juzgar("Hay 3 sílabas con r y 2 más…")[0], "indeterminada")
        ingles = verifiers.comprobaciones("How many times does the letter 'r' appear in 'strawberry'?")[0]
        self.assertEqual(ingles.juzgar("Answer: 2")[0], "incorrecta")
        mayor = verifiers.comprobaciones("¿Qué número es mayor: 9,11 o 9,9?")[0]
        self.assertEqual(mayor.juzgar("9,11 tiene más cifras, pero…\nRESPUESTA: 9,9")[0], "correcta")
        self.assertEqual(mayor.juzgar("RESPUESTA: 9,11")[0], "incorrecta")
        self.assertEqual(mayor.juzgar("Compara 9,11 y 9,9.")[0], "indeterminada")

    def test_conclusion_y_acuerdo(self):
        peticion = "¿Cuánto es 17 × 24?"
        self.assertIsNone(verifiers.verificar_conclusion("¿Cuál es la capital de Australia?", "Canberra"))
        self.assertEqual(verifiers.verificar_conclusion(peticion, "RESPUESTA: 418")["veredicto"], "incorrecta")
        self.assertEqual(verifiers.verificar_conclusion(peticion, "Es 408.")["veredicto"], "correcta")
        evid = verifiers.comprobar(peticion, [{"etiqueta": "P1", "texto": "RESPUESTA: 418"}])
        self.assertEqual((evid[0]["veredicto"], evid[0]["error"]), ("incorrecta", "Resultado numérico incorrecto"))
        self.assertEqual(verifiers.acuerdo(["x\nRESPUESTA: 616271", "RESPUESTA: 616.271", "**RESPUESTA:** 616751"]), (2, 3))
        self.assertEqual(verifiers.acuerdo(["RESPUESTA: Martes", "RESPUESTA: martes, 2 de julio"]), (2, 2))
        self.assertEqual(verifiers.acuerdo(["RESPUESTA: 5", "RESPUESTA: 0,5"]), (1, 2))
        self.assertIsNone(verifiers.acuerdo(["RESPUESTA: 5", "Creo que 5"]))

    def test_calculadora_segura(self):
        for malicioso in ("__import__('os')", "2**10**10", "(lambda: 1)()", "a + 1"):
            with self.assertRaises(Exception):
                verifiers.calcular(malicioso)

    def test_extraer_json(self):
        self.assertEqual(extraer_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(extraer_json('Aquí tienes: {"a": {"b": "texto con } llave"}} fin'), {"a": {"b": "texto con } llave"}})
        self.assertIsNone(extraer_json("sin json"))
        self.assertIsNone(extraer_json("[1, 2]"))

    def test_extraer_json_con_latex_sin_escapar(self):
        # Caso real: una evaluadora escribió \( ... \) dentro del JSON y se perdía toda su evaluación.
        texto = ('{"evaluaciones": [{"propuesta": "P1", "errores": [{"afirmacion": '
                 '"La integral de \\( f(x) = x \\) en \\([0, 1]\\) es \\( 0.25 \\)"}]},'
                 ' {"propuesta": "P2", "justificacion": "Usa \\frac{1}{2}, \\times y \\nabla"}]}')
        datos = extraer_json(texto)
        self.assertEqual(len(datos["evaluaciones"]), 2, "debe leer el objeto externo, no uno interior")
        self.assertIn("\\( 0.25 \\)", datos["evaluaciones"][0]["errores"][0]["afirmacion"])
        self.assertEqual(datos["evaluaciones"][1]["justificacion"], "Usa \\frac{1}{2}, \\times y \\nabla")
        # Los escapes legítimos se respetan.
        self.assertEqual(extraer_json('{"a": "Paso 1\\nPaso 2 \\(x\\)"}'), {"a": "Paso 1\nPaso 2 \\(x\\)"})
        self.assertEqual(extraer_json('{"a": "\\\\frac{1}{2} \\"y\\" \\u00e9"}'), {"a": '\\frac{1}{2} "y" é'})


class TestComprobacionesExactasEnElCiclo(unittest.TestCase):
    """La jueza no puede contradecir una comprobación exacta sin que SARA lo note."""

    def ciclo(self, modo):
        api = ApiFalsa()
        api.modo = modo
        try:
            modelos = [modelo(f"llm{i}", proveedor="falsa", modelo_api=f"modelo-{i}", privado=False) for i in range(4)]
            s = sistema(modelos, proveedores={"falsa": {"tipo": "openai", "url_base": api.url, "variable_clave": None}},
                        modo_demo="nunca")
            return s.preguntar("¿Cuánto es 17 × 24?")
        finally:
            api.cerrar()

    def test_la_jueza_rectifica_ante_la_comprobacion(self):
        exp = self.ciclo("cuenta")
        t = exp["tarea"]
        self.assertIn("RESPUESTA: 408", t["respuesta_final"])
        self.assertEqual(t["confianza"], 0.95)
        traza = t["resolucion"]["trazabilidad"]
        self.assertEqual(traza["revision_conclusion"]["antes"]["veredicto"], "incorrecta")
        self.assertEqual(traza["revision_conclusion"]["despues"]["veredicto"], "correcta")
        self.assertEqual([r["accion"] for r in exp["revisiones"]][-1], "revisar_conclusion")
        self.assertFalse(any("no coincide con la comprobación exacta" in a for a in t["avisos"]))
        self.assertEqual(t["resolucion"]["ajuste_confianza"]["original"], 0.9)

    def test_si_la_jueza_insiste_se_avisa_y_baja_la_confianza(self):
        t = self.ciclo("cuenta_terca")["tarea"]
        self.assertIn("RESPUESTA: 418", t["respuesta_final"])
        self.assertEqual(t["confianza"], 0.3)
        self.assertTrue(any("no coincide con la comprobación exacta" in a for a in t["avisos"]))

    def test_calibrar_confianza(self):
        from sara.core import Sara
        resp = lambda v: {"texto": f"Razono.\nRESPUESTA: {v}"}  # noqa: E731
        self.assertEqual(Sara.calibrar_confianza(0.9, {"veredicto": "correcta"}, [])[0], 0.95)
        self.assertEqual(Sara.calibrar_confianza(0.9, {"veredicto": "incorrecta"}, [])[0], 0.3)
        self.assertEqual(Sara.calibrar_confianza(0.9, None, [resp(5), resp(5), resp(6)])[0], 0.77)
        self.assertEqual(Sara.calibrar_confianza(0.9, None, [resp(5), resp(7), resp(6)])[0], 0.63)
        self.assertEqual(Sara.calibrar_confianza(0.9, None, [resp(5), resp(5), resp(5)]), (0.9, None))
        self.assertEqual(Sara.calibrar_confianza(0.6, None, [resp(5), resp(5), resp(6)]), (0.6, None))
        self.assertEqual(Sara.calibrar_confianza(0.9, None, [{"texto": "Sin línea final"}, resp(5)]), (0.9, None))


class TestAPI(unittest.TestCase):
    """API HTTP: flujo completo, autenticación y límites."""

    def arrancar(self, s):
        from http.server import ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), crear_manejador(Aplicacion(s)))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def pedir(self, url, metodo="GET", cuerpo=None, token=None):
        datos = None if cuerpo is None else (cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode())
        req = urllib.request.Request(url, data=datos, method=metodo)
        if datos is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"null"), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null"), dict(e.headers)

    def test_flujo_completo_por_http(self):
        s = sistema()
        base = self.arrancar(s)
        codigo, estado, _ = self.pedir(base + "/api/estado")
        self.assertEqual(codigo, 200)
        self.assertTrue(estado["modo_demo"])
        codigo, r, _ = self.pedir(base + "/api/tareas", "POST", {"peticion": PREGUNTA})
        self.assertEqual(codigo, 202)
        for _ in range(100):
            codigo, exp, _ = self.pedir(base + f"/api/tareas/{r['id']}")
            if exp["terminada"]:
                break
            time.sleep(0.1)
        self.assertEqual(exp["tarea"]["estado"], "completada")
        for ruta in ("/api/modelos", "/api/elecciones", "/api/aprendizaje", "/api/auditoria", "/api/metricas", "/api/config"):
            with self.subTest(ruta=ruta):
                self.assertEqual(self.pedir(base + ruta)[0], 200)
        self.assertTrue(self.pedir(base + "/api/auditoria/verificar")[1]["ok"])
        self.assertEqual(self.pedir(base + "/api/tareas/t_noexiste")[0], 404)
        self.assertEqual(self.pedir(base + "/api/tareas", "POST", b"no es json")[0], 400)
        self.assertEqual(self.pedir(base + "/api/tareas", "POST", {"peticion": ""})[0], 400)
        with urllib.request.urlopen(base + "/") as r:
            self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
            self.assertIn(b"SARA", r.read())
        with urllib.request.urlopen(base + "/metrics") as r:
            self.assertIn(b"sara_tareas", r.read())

    def test_token_obligatorio(self):
        os.environ["SARA_TOKEN"] = "secreto-de-prueba"
        os.environ["SARA_TOKEN_ADMIN"] = "admin-de-prueba"
        try:
            s = sistema()
            base = self.arrancar(s)
            self.assertEqual(self.pedir(base + "/api/salud")[0], 200)
            self.assertEqual(self.pedir(base + "/api/tareas")[0], 401)
            self.assertEqual(self.pedir(base + "/api/tareas", token="incorrecto")[0], 401)
            self.assertEqual(self.pedir(base + "/api/tareas", token="secreto-de-prueba")[0], 200)
            # acciones de administración: hace falta el token de administración
            self.assertEqual(self.pedir(base + "/api/modelos/atenea/estado", "POST", {"estado": "deshabilitado"},
                                        token="secreto-de-prueba")[0], 403)
            self.assertEqual(self.pedir(base + "/api/modelos/atenea/estado", "POST", {"estado": "deshabilitado"},
                                        token="admin-de-prueba")[0], 200)
        finally:
            os.environ.pop("SARA_TOKEN", None)
            os.environ.pop("SARA_TOKEN_ADMIN", None)

    def test_limite_de_peticiones(self):
        s = sistema(limites={"peticiones_por_minuto": 2, "max_cuerpo_bytes": 262144})
        base = self.arrancar(s)
        codigos = [self.pedir(base + "/api/tareas", "POST", {"peticion": ""})[0] for _ in range(3)]
        self.assertEqual(codigos, [400, 400, 429])


if __name__ == "__main__":
    unittest.main()
