"""Línea de órdenes de SARA.

    python -m sara                      → arranca el servidor y abre el navegador
    python -m sara servidor [--no-abrir] [--host H] [--puerto P]
    python -m sara preguntar "¿...?"    → ejecuta una petición en la terminal
    python -m sara modelos              → catálogo y disponibilidad
    python -m sara eleccion             → celebra una elección extraordinaria
    python -m sara auditoria            → verifica la cadena de auditoría
    python -m sara listar-modelos PROV  → ids de modelos de un proveedor compatible con OpenAI
    python -m sara mantenimiento        → retención, elección del periodo y recuperaciones
    python -m sara pruebas              → ejecuta las pruebas automáticas
"""

from __future__ import annotations

import argparse
import sys

if sys.version_info < (3, 10):
    sys.stderr.write("SARA necesita Python 3.10 o superior. Tienes %s.\n" % sys.version.split()[0])
    sys.exit(1)


def _sistema():
    from .config import Config
    from .core import Sara
    from .logs import configurar

    cfg = Config()
    configurar(cfg.ruta(cfg["datos"]["ruta_logs"]))
    return Sara(cfg)


def _imprimir_expediente(e: dict) -> None:
    t = e["tarea"]
    print("\n" + "─" * 70)
    print(f"Tarea {t['id']} · estado: {t['estado']} · integridad: {t['integridad']}")
    if t.get("error"):
        print(f"Error: {t['error']}")
    print(f"Jueza: {t.get('jueza') or 'ninguna'} · confianza: {t.get('confianza_etiqueta')} "
          f"({(t.get('confianza') or 0):.0%}) · coste: {e['coste_usd']:.6f} USD")
    print("─" * 70)
    for p in e["propuestas"]:
        version = f" v{p['version']}" if p["version"] > 1 else ""
        print(f"\n[{p['etiqueta']}{version}] {p.get('modelo') or ''} · {p['estado']} · {p.get('latencia_ms') or 0} ms")
        print((p.get("texto") or p.get("error") or "")[:600])
    print("\n" + "═" * 70 + "\nRESPUESTA FINAL\n" + "═" * 70)
    print(t.get("respuesta_final") or "(sin respuesta)")
    r = t.get("resolucion") or {}
    for d in r.get("desacuerdos_pendientes") or []:
        print(f"\n⚠ Desacuerdo pendiente: {d.get('tema')}: {d.get('detalle')}")
    for c in e["errores"]:
        print(f"• Error {c['estado']} en {c.get('propuesta')} ({c.get('modelo')}): {c.get('descripcion')}")
    for a in t.get("avisos") or []:
        print(f"· {a}")
    for m in t.get("motivos_integridad") or []:
        print(f"· Integridad: {m}")
    print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sara", description="SARA · Sistema de Agentes con Revisión y Aprendizaje")
    sub = parser.add_subparsers(dest="orden")
    p_srv = sub.add_parser("servidor", help="Arranca la interfaz web")
    p_srv.add_argument("--host")
    p_srv.add_argument("--puerto", type=int)
    p_srv.add_argument("--no-abrir", action="store_true", help="No abrir el navegador")
    p_srv.add_argument("--abrir", action="store_true", help="Abrir el navegador (por defecto)")
    p_pre = sub.add_parser("preguntar", help="Ejecuta una petición en la terminal")
    p_pre.add_argument("peticion")
    p_pre.add_argument("--modelos", help="ids separados por comas")
    p_pre.add_argument("--sensible", action="store_true")
    sub.add_parser("modelos", help="Muestra el catálogo y la disponibilidad")
    p_el = sub.add_parser("eleccion", help="Celebra una elección extraordinaria")
    p_el.add_argument("--motivo", default="Convocada desde la terminal")
    sub.add_parser("auditoria", help="Verifica la cadena de auditoría")
    p_lm = sub.add_parser("listar-modelos", help="Lista los ids de un proveedor compatible con OpenAI")
    p_lm.add_argument("proveedor")
    sub.add_parser("mantenimiento", help="Retención, elección y recuperaciones pendientes")
    sub.add_parser("pruebas", help="Ejecuta las pruebas automáticas")
    args = parser.parse_args(argv)
    orden = args.orden or "servidor"

    if orden == "pruebas":
        import unittest
        from pathlib import Path

        raiz = Path(__file__).resolve().parent.parent
        suite = unittest.defaultTestLoader.discover(str(raiz / "tests"), top_level_dir=str(raiz))
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1

    sistema = _sistema()

    if orden == "servidor":
        from .api import servir

        abrir = False if getattr(args, "no_abrir", False) else None
        servir(sistema, getattr(args, "host", None), getattr(args, "puerto", None), abrir)
        return 0

    if orden == "preguntar":
        modelos = [m.strip() for m in args.modelos.split(",")] if args.modelos else None
        try:
            e = sistema.preguntar(args.peticion, modelos=modelos, sensibilidad="sensible" if args.sensible else "normal",
                                  actor="terminal")
        except ValueError as err:
            print(f"Error: {err}", file=sys.stderr)
            return 1
        _imprimir_expediente(e)
        return 0 if e["tarea"]["estado"] != "fallida" else 1

    if orden == "modelos":
        print(f"Modo demo: {'sí' if sistema.reg.modo_demo_activo() else 'no'}\n")
        for m in sistema.modelos():
            marca = "✔" if m["disponible"] else "·"
            print(f" {marca} {m['id']:<24} {m['nombre']:<28} {m['proveedor']:<11} {m['estado']:<16} {m['motivo_disponibilidad']}")
        return 0

    if orden == "eleccion":
        e = sistema.convocar_eleccion(args.motivo, actor="terminal", en_segundo_plano=False)
        if not e:
            print("No se pudo celebrar la elección.")
            return 1
        print(f"Periodo {e['periodo']} · jueza: {sistema.nombre(e['jueza_id'])} · suplente: {sistema.nombre(e['suplente_id'])}")
        for mid, p in ((e.get("puntuaciones") or {}).get("por_modelo") or {}).items():
            print(f"  {sistema.nombre(mid):<28} métricas {p['objetiva']:.3f} · votos {p['votos']} · final {p['final']:.3f} · puesto {p['puesto']}")
        return 0

    if orden == "auditoria":
        r = sistema.aud.verificar()
        print("Cadena íntegra" if r["ok"] else f"¡Cadena rota en la entrada {r['primer_fallo']}!", f"({r['entradas']} entradas)")
        return 0 if r["ok"] else 1

    if orden == "listar-modelos":
        from .providers.apis import ProveedorOpenAI

        prov = sistema.reg.proveedores_cfg.get(args.proveedor)
        if not prov or prov.get("tipo") != "openai":
            print("Proveedor no encontrado o no compatible con OpenAI (mira config/modelos.json)", file=sys.stderr)
            return 1
        try:
            ids = ProveedorOpenAI(args.proveedor, prov, sistema.reg.clave(args.proveedor)).listar_modelos()
        except Exception as err:
            print(f"No se pudo consultar: {err}", file=sys.stderr)
            return 1
        print("\n".join(ids))
        return 0

    if orden == "mantenimiento":
        print(sistema.mantenimiento())
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
