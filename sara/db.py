"""MEMORY (almacenamiento): base de datos SQLite.

Una sola conexión compartida y protegida por un cerrojo: suficiente para un
servicio local y sin problemas de bloqueo en WSL (/mnt/c).

Los registros históricos están protegidos con *triggers*:
- auditoría, votos y elecciones no se pueden modificar ni borrar;
- las respuestas congeladas, las evaluaciones, las revisiones de la jueza y
  las llamadas a modelos no se pueden alterar. La única modificación permitida
  es sustituir el contenido por la marca de la política de retención.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .util import TOMBSTONE, dumps, loads

VERSION_ESQUEMA = 1

_T = TOMBSTONE.replace("'", "''")

ESQUEMA = f"""
CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT);

CREATE TABLE IF NOT EXISTS tareas (
    id TEXT PRIMARY KEY,
    creada_en TEXT NOT NULL,
    actualizada_en TEXT,
    terminada_en TEXT,
    peticion TEXT NOT NULL,
    hash_peticion TEXT NOT NULL,
    estado TEXT NOT NULL,
    fase TEXT,
    fases TEXT,
    sensibilidad TEXT NOT NULL DEFAULT 'normal',
    alto_impacto INTEGER NOT NULL DEFAULT 0,
    retencion_dias INTEGER NOT NULL,
    expira_en TEXT,
    contenido_eliminado INTEGER NOT NULL DEFAULT 0,
    modelos_solicitados TEXT,
    trabajadoras TEXT,
    jueza_id TEXT,
    eleccion_id TEXT,
    presupuesto_usd REAL,
    coste_usd REAL NOT NULL DEFAULT 0,
    integridad TEXT,
    motivos_integridad TEXT,
    avisos TEXT,
    respuesta_final TEXT,
    confianza REAL,
    confianza_etiqueta TEXT,
    resolucion TEXT,
    error TEXT,
    revision_humana TEXT,
    conversacion_id TEXT,
    contexto TEXT,
    tipo TEXT,
    objetivo TEXT,
    cliente TEXT,
    agente TEXT
);
CREATE TABLE IF NOT EXISTS evidencias_servidor (
    id TEXT PRIMARY KEY,
    tarea_id TEXT NOT NULL,
    ronda INTEGER NOT NULL,
    orden INTEGER NOT NULL,
    area TEXT,
    titulo TEXT,
    comando TEXT NOT NULL,
    pedido_por TEXT,
    motivo TEXT,
    estado TEXT NOT NULL,
    codigo INTEGER,
    salida TEXT,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidencias_tarea ON evidencias_servidor(tarea_id, ronda, orden);
CREATE INDEX IF NOT EXISTS idx_tareas_creada ON tareas(creada_en);

CREATE TABLE IF NOT EXISTS arreglos (
    id TEXT PRIMARY KEY,
    tarea_id TEXT NOT NULL,
    orden INTEGER NOT NULL,
    hallazgo TEXT,
    gravedad TEXT,
    categoria TEXT,
    descripcion TEXT,
    comandos TEXT,
    ficheros TEXT,
    verificar TEXT,
    espera TEXT,
    recargar TEXT,
    acceso_critico INTEGER DEFAULT 0,
    manual INTEGER DEFAULT 0,
    nota_manual TEXT,
    estado TEXT NOT NULL,
    respaldo TEXT,
    salida_antes TEXT,
    salida_despues TEXT,
    aplicado_en TEXT,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_arreglos_tarea ON arreglos(tarea_id, orden);

CREATE TABLE IF NOT EXISTS agente_pasos (
    id TEXT PRIMARY KEY,
    tarea_id TEXT NOT NULL,
    n INTEGER NOT NULL,
    herramienta TEXT NOT NULL,
    argumentos TEXT,
    descripcion TEXT,
    modifica INTEGER DEFAULT 0,
    propuestas TEXT,
    elegida TEXT,
    via TEXT,
    motivo TEXT,
    jueza_id TEXT,
    estado TEXT NOT NULL,
    resultado TEXT,
    ok INTEGER,
    aprobado_por TEXT,
    creada_en TEXT NOT NULL,
    resuelta_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_agente_pasos ON agente_pasos(tarea_id, n);

CREATE TABLE IF NOT EXISTS modelos_estado (
    modelo_id TEXT PRIMARY KEY,
    estado TEXT NOT NULL,
    desde TEXT NOT NULL,
    reincorporado_en TEXT,
    nota TEXT
);

CREATE TABLE IF NOT EXISTS llamadas (
    id TEXT PRIMARY KEY,
    ts_inicio TEXT NOT NULL,
    ts_fin TEXT,
    tarea_id TEXT,
    eleccion_id TEXT,
    recuperacion_id TEXT,
    modelo_id TEXT NOT NULL,
    proveedor TEXT,
    modelo_api TEXT,
    modelo_reportado TEXT,
    rol TEXT NOT NULL,
    estado TEXT NOT NULL,
    error TEXT,
    latencia_ms INTEGER,
    tokens_entrada INTEGER,
    tokens_salida INTEGER,
    coste_usd REAL NOT NULL DEFAULT 0,
    hash_contexto TEXT,
    texto TEXT
);
CREATE INDEX IF NOT EXISTS idx_llamadas_tarea ON llamadas(tarea_id);
CREATE INDEX IF NOT EXISTS idx_llamadas_ts ON llamadas(ts_inicio);

CREATE TABLE IF NOT EXISTS propuestas (
    id TEXT PRIMARY KEY,
    tarea_id TEXT NOT NULL,
    modelo_id TEXT NOT NULL,
    llamada_id TEXT,
    etiqueta TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    padre_id TEXT,
    solicitud_correccion TEXT,
    hash_peticion TEXT NOT NULL,
    contexto_aplicado TEXT,
    texto TEXT,
    hash_respuesta TEXT,
    estado TEXT NOT NULL,
    error TEXT,
    conflicto_jueza INTEGER NOT NULL DEFAULT 0,
    creada_en TEXT NOT NULL,
    congelada_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_propuestas_tarea ON propuestas(tarea_id);
CREATE INDEX IF NOT EXISTS idx_propuestas_modelo ON propuestas(modelo_id);

CREATE TABLE IF NOT EXISTS evaluaciones (
    id TEXT PRIMARY KEY,
    tarea_id TEXT NOT NULL,
    evaluadora_id TEXT NOT NULL,
    etiqueta_evaluadora TEXT NOT NULL,
    propuesta_id TEXT NOT NULL,
    hash_propuesta TEXT NOT NULL,
    version_rubrica TEXT NOT NULL,
    puntuaciones TEXT,
    puntuacion_total REAL,
    justificacion TEXT,
    errores_senalados TEXT,
    senala_error INTEGER NOT NULL DEFAULT 0,
    abstencion INTEGER NOT NULL DEFAULT 0,
    conflicto TEXT,
    similitud_con_propia REAL,
    mismo_origen INTEGER,
    calidad_jueza REAL,
    creada_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eval_tarea ON evaluaciones(tarea_id);
CREATE INDEX IF NOT EXISTS idx_eval_evaluadora ON evaluaciones(evaluadora_id);

CREATE TABLE IF NOT EXISTS elecciones (
    id TEXT PRIMARY KEY,
    periodo TEXT NOT NULL,
    tipo TEXT NOT NULL,
    creada_en TEXT NOT NULL,
    version_reglas TEXT NOT NULL,
    reglas TEXT NOT NULL,
    candidatas TEXT,
    elegibilidad TEXT,
    metricas TEXT,
    puntuaciones TEXT,
    jueza_id TEXT,
    suplente_id TEXT,
    margen REAL,
    participacion REAL,
    abstenciones TEXT,
    conflictos TEXT,
    desempate TEXT,
    estado TEXT NOT NULL,
    motivo TEXT
);
CREATE INDEX IF NOT EXISTS idx_elecciones_periodo ON elecciones(periodo);

CREATE TABLE IF NOT EXISTS votos (
    id TEXT PRIMARY KEY,
    eleccion_id TEXT NOT NULL,
    votante_id TEXT NOT NULL,
    ranking TEXT,
    puntos TEXT,
    justificacion TEXT,
    abstencion INTEGER NOT NULL DEFAULT 0,
    valido INTEGER NOT NULL DEFAULT 1,
    creada_en TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS revisiones_jueza (
    id TEXT PRIMARY KEY,
    tarea_id TEXT NOT NULL,
    jueza_id TEXT NOT NULL,
    ronda INTEGER NOT NULL,
    accion TEXT NOT NULL,
    contenido TEXT,
    valida INTEGER NOT NULL DEFAULT 1,
    creada_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revisiones_tarea ON revisiones_jueza(tarea_id);

CREATE TABLE IF NOT EXISTS casos_error (
    id TEXT PRIMARY KEY,
    tarea_id TEXT,
    propuesta_id TEXT,
    modelo_id TEXT NOT NULL,
    categoria TEXT NOT NULL,
    descripcion TEXT,
    evidencia TEXT,
    estado TEXT NOT NULL,
    origen TEXT NOT NULL,
    senalado_por TEXT,
    confirmado_por TEXT,
    sensible INTEGER NOT NULL DEFAULT 0,
    nota TEXT,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_errores_modelo ON casos_error(modelo_id);

CREATE TABLE IF NOT EXISTS recuperaciones (
    id TEXT PRIMARY KEY,
    modelo_id TEXT NOT NULL,
    errores TEXT,
    estado TEXT NOT NULL,
    intento INTEGER NOT NULL DEFAULT 1,
    jueza_id TEXT,
    explicacion TEXT,
    leccion TEXT,
    puntuacion REAL,
    nota TEXT,
    creada_en TEXT NOT NULL,
    cerrada_en TEXT
);

CREATE TABLE IF NOT EXISTS pruebas_recuperacion (
    id TEXT PRIMARY KEY,
    recuperacion_id TEXT NOT NULL,
    numero INTEGER NOT NULL,
    enunciado TEXT,
    criterio TEXT,
    respuesta TEXT,
    aprobada INTEGER,
    justificacion TEXT,
    creada_en TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lecciones (
    id TEXT PRIMARY KEY,
    modelo_id TEXT NOT NULL,
    caso_error_id TEXT,
    recuperacion_id TEXT,
    texto TEXT NOT NULL,
    activa INTEGER NOT NULL DEFAULT 1,
    creada_en TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auditoria (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    accion TEXT NOT NULL,
    objeto TEXT,
    detalle TEXT,
    hash_prev TEXT NOT NULL,
    hash TEXT NOT NULL
);

-- Registros inmutables ------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS auditoria_no_update BEFORE UPDATE ON auditoria
BEGIN SELECT RAISE(ABORT, 'La auditoría es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS auditoria_no_delete BEFORE DELETE ON auditoria
BEGIN SELECT RAISE(ABORT, 'La auditoría es inmutable'); END;

CREATE TRIGGER IF NOT EXISTS votos_no_update BEFORE UPDATE ON votos
BEGIN SELECT RAISE(ABORT, 'Los votos registrados no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS votos_no_delete BEFORE DELETE ON votos
BEGIN SELECT RAISE(ABORT, 'Los votos registrados no se pueden borrar'); END;

CREATE TRIGGER IF NOT EXISTS elecciones_no_update BEFORE UPDATE ON elecciones
BEGIN SELECT RAISE(ABORT, 'Las elecciones registradas no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS elecciones_no_delete BEFORE DELETE ON elecciones
BEGIN SELECT RAISE(ABORT, 'Las elecciones registradas no se pueden borrar'); END;

CREATE TRIGGER IF NOT EXISTS propuestas_congeladas BEFORE UPDATE OF texto, hash_respuesta, modelo_id, tarea_id, etiqueta, version, hash_peticion ON propuestas
WHEN OLD.congelada_en IS NOT NULL AND (NEW.texto IS NOT '{_T}' OR NEW.hash_respuesta IS NOT OLD.hash_respuesta
     OR NEW.modelo_id IS NOT OLD.modelo_id OR NEW.tarea_id IS NOT OLD.tarea_id OR NEW.etiqueta IS NOT OLD.etiqueta
     OR NEW.version IS NOT OLD.version OR NEW.hash_peticion IS NOT OLD.hash_peticion)
BEGIN SELECT RAISE(ABORT, 'Respuesta congelada: no se puede modificar'); END;
CREATE TRIGGER IF NOT EXISTS propuestas_no_delete BEFORE DELETE ON propuestas
BEGIN SELECT RAISE(ABORT, 'Las respuestas no se pueden borrar'); END;

CREATE TRIGGER IF NOT EXISTS evaluaciones_fijas BEFORE UPDATE OF evaluadora_id, propuesta_id, hash_propuesta, puntuaciones, puntuacion_total, senala_error, abstencion, version_rubrica ON evaluaciones
BEGIN SELECT RAISE(ABORT, 'Las evaluaciones registradas no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS evaluaciones_texto BEFORE UPDATE OF justificacion, errores_senalados ON evaluaciones
WHEN NEW.justificacion IS NOT '{_T}'
BEGIN SELECT RAISE(ABORT, 'Las evaluaciones registradas no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS evaluaciones_no_delete BEFORE DELETE ON evaluaciones
BEGIN SELECT RAISE(ABORT, 'Las evaluaciones no se pueden borrar'); END;

CREATE TRIGGER IF NOT EXISTS revisiones_fijas BEFORE UPDATE ON revisiones_jueza
WHEN NEW.contenido IS NOT '{_T}' OR NEW.accion IS NOT OLD.accion OR NEW.jueza_id IS NOT OLD.jueza_id
     OR NEW.ronda IS NOT OLD.ronda OR NEW.tarea_id IS NOT OLD.tarea_id
BEGIN SELECT RAISE(ABORT, 'Las decisiones de la jueza no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS revisiones_no_delete BEFORE DELETE ON revisiones_jueza
BEGIN SELECT RAISE(ABORT, 'Las decisiones de la jueza no se pueden borrar'); END;

CREATE TRIGGER IF NOT EXISTS llamadas_fijas BEFORE UPDATE OF id, modelo_id, rol, estado, latencia_ms, tokens_entrada, tokens_salida, coste_usd, tarea_id ON llamadas
BEGIN SELECT RAISE(ABORT, 'Las llamadas registradas no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS llamadas_texto BEFORE UPDATE OF texto ON llamadas
WHEN NEW.texto IS NOT '{_T}'
BEGIN SELECT RAISE(ABORT, 'Las llamadas registradas no se pueden modificar'); END;
CREATE TRIGGER IF NOT EXISTS llamadas_no_delete BEFORE DELETE ON llamadas
BEGIN SELECT RAISE(ABORT, 'Las llamadas no se pueden borrar'); END;

CREATE TRIGGER IF NOT EXISTS errores_no_delete BEFORE DELETE ON casos_error
BEGIN SELECT RAISE(ABORT, 'Los casos de error no se pueden borrar'); END;
"""

# Columnas que se guardan como JSON y se decodifican al leer.
COLUMNAS_JSON = {
    "fases", "modelos_solicitados", "trabajadoras", "motivos_integridad", "avisos",
    "resolucion", "revision_humana", "contexto_aplicado", "puntuaciones",
    "errores_senalados", "reglas", "candidatas", "elegibilidad", "metricas",
    "abstenciones", "conflictos", "ranking", "puntos", "contenido", "senalado_por",
    "errores", "detalle", "contexto", "comandos", "ficheros", "respaldo",
    "agente", "argumentos", "propuestas",
}


class BD:
    def __init__(self, ruta: str | Path):
        self.ruta = str(ruta)
        if self.ruta != ":memory:":
            Path(self.ruta).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.ruta, check_same_thread=False, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(ESQUEMA)
            self._migrar()
            self.conn.execute(
                "INSERT OR IGNORE INTO meta(clave, valor) VALUES('version_esquema', ?)", (str(VERSION_ESQUEMA),)
            )

    def _migrar(self) -> None:
        """Añade a una base de datos anterior las columnas nuevas (sin tocar los datos)."""
        columnas = {f[1] for f in self.conn.execute("PRAGMA table_info(tareas)")}
        for col in ("conversacion_id", "contexto", "tipo", "objetivo", "cliente", "agente"):
            if col not in columnas:
                self.conn.execute(f"ALTER TABLE tareas ADD COLUMN {col} TEXT")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_tareas_conversacion ON tareas(conversacion_id)")

    # -- utilidades -----------------------------------------------------------
    @staticmethod
    def _codificar(valor: Any) -> Any:
        if isinstance(valor, (dict, list, tuple)):
            return dumps(list(valor) if isinstance(valor, tuple) else valor)
        if isinstance(valor, bool):
            return int(valor)
        return valor

    @staticmethod
    def _fila(fila: sqlite3.Row | None) -> dict | None:
        if fila is None:
            return None
        d = dict(fila)
        for col in COLUMNAS_JSON.intersection(d):
            if isinstance(d[col], str):
                d[col] = loads(d[col], d[col])
        return d

    def ejecutar(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, tuple(self._codificar(p) for p in params))

    def uno(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self.lock:
            return self._fila(self.conn.execute(sql, tuple(params)).fetchone())

    def todos(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            return [self._fila(f) for f in self.conn.execute(sql, tuple(params)).fetchall()]  # type: ignore[misc]

    def escalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        with self.lock:
            fila = self.conn.execute(sql, tuple(params)).fetchone()
            return None if fila is None else fila[0]

    def insertar(self, tabla: str, datos: dict) -> None:
        columnas = ", ".join(datos)
        marcas = ", ".join("?" for _ in datos)
        self.ejecutar(f"INSERT INTO {tabla} ({columnas}) VALUES ({marcas})", datos.values())

    def actualizar(self, tabla: str, ident: Any, datos: dict, clave: str = "id") -> None:
        if not datos:
            return
        asignaciones = ", ".join(f"{c} = ?" for c in datos)
        self.ejecutar(f"UPDATE {tabla} SET {asignaciones} WHERE {clave} = ?", [*datos.values(), ident])

    @contextmanager
    def transaccion(self) -> Iterator[None]:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def cerrar(self) -> None:
        with self.lock:
            self.conn.close()
