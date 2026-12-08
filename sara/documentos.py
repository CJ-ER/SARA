"""Generación de documentos para el modo agente, solo con la biblioteca estándar.

El agente escribe el contenido en Markdown sencillo y este módulo lo convierte a:
  .md / .txt  → tal cual
  .html       → página con estilos sobrios
  .docx       → Word (OOXML mínimo: títulos, párrafos, listas, tablas, citas, código)
  .pdf        → PDF con Helvetica, ajuste de línea y varias páginas
Y las hojas de cálculo:
  .csv / .xlsx → a partir de una lista de filas

Markdown admitido: # títulos (1-3), párrafos, listas con - * y 1., > citas, ``` código,
tablas con |, --- separador, **negrita**, *cursiva*, `código` y [enlaces](url).
"""
from __future__ import annotations

import csv
import html
import io
import re
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

# ============================================================================ Markdown → bloques
_TITULO = re.compile(r"^(#{1,6})\s+(.*)$")
_VIÑETA = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMERO = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_FILA = re.compile(r"^\s*\|(.*)\|\s*$")
_SEPARADOR_TABLA = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def bloques(md: str) -> list[tuple]:
    """Convierte Markdown sencillo en una lista de bloques."""
    lineas = (md or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[tuple] = []
    parrafo: list[str] = []
    i = 0

    def cerrar_parrafo():
        if parrafo:
            out.append(("p", " ".join(s.strip() for s in parrafo)))
            parrafo.clear()

    while i < len(lineas):
        linea = lineas[i]
        s = linea.strip()
        if s.startswith("```"):
            cerrar_parrafo()
            codigo = []
            i += 1
            while i < len(lineas) and not lineas[i].strip().startswith("```"):
                codigo.append(lineas[i])
                i += 1
            out.append(("code", "\n".join(codigo)))
            i += 1
            continue
        if not s:
            cerrar_parrafo()
            i += 1
            continue
        m = _TITULO.match(s)
        if m:
            cerrar_parrafo()
            out.append(("h", min(3, len(m.group(1))), m.group(2).strip().rstrip("#").strip()))
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", s):
            cerrar_parrafo()
            out.append(("hr",))
            i += 1
            continue
        if _FILA.match(s) and i + 1 < len(lineas) and _SEPARADOR_TABLA.match(lineas[i + 1].strip()):
            cerrar_parrafo()
            cabecera = _celdas(s)
            i += 2
            filas = []
            while i < len(lineas) and _FILA.match(lineas[i].strip()):
                filas.append(_celdas(lineas[i].strip()))
                i += 1
            out.append(("table", cabecera, filas))
            continue
        if _VIÑETA.match(linea) and not re.fullmatch(r"\*\*.*\*\*", s):
            cerrar_parrafo()
            items = []
            while i < len(lineas) and _VIÑETA.match(lineas[i]):
                items.append(_VIÑETA.match(lineas[i]).group(1).strip())
                i += 1
            out.append(("ul", items))
            continue
        if _NUMERO.match(linea):
            cerrar_parrafo()
            items = []
            while i < len(lineas) and _NUMERO.match(lineas[i]):
                mm = _NUMERO.match(lineas[i])
                items.append((int(mm.group(1)), mm.group(2).strip()))
                i += 1
            out.append(("ol", items))
            continue
        if s.startswith(">"):
            cerrar_parrafo()
            cita = []
            while i < len(lineas) and lineas[i].strip().startswith(">"):
                cita.append(lineas[i].strip().lstrip(">").strip())
                i += 1
            out.append(("quote", " ".join(cita)))
            continue
        parrafo.append(linea)
        i += 1
    cerrar_parrafo()
    return out


def _celdas(fila: str) -> list[str]:
    fila = fila.strip()
    if fila.startswith("|"):
        fila = fila[1:]
    if fila.endswith("|"):
        fila = fila[:-1]
    return [c.strip() for c in fila.split("|")]


_EN_LINEA = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|(?<![\w*])\*[^*\s][^*]*\*(?![\w*]))")


def tramos(texto: str) -> list[dict]:
    """Texto en línea → tramos con formato: [{t, b, i, c, url}]."""
    out = []
    pos = 0
    for m in _EN_LINEA.finditer(texto or ""):
        if m.start() > pos:
            out.append({"t": texto[pos:m.start()]})
        tok = m.group(0)
        if tok.startswith("**"):
            out.append({"t": tok[2:-2], "b": True})
        elif tok.startswith("`"):
            out.append({"t": tok[1:-1], "c": True})
        elif tok.startswith("["):
            mm = re.match(r"\[([^\]]+)\]\(([^)\s]+)\)", tok)
            out.append({"t": mm.group(1), "url": mm.group(2)})
        else:
            out.append({"t": tok[1:-1], "i": True})
        pos = m.end()
    if pos < len(texto or ""):
        out.append({"t": texto[pos:]})
    return [t for t in out if t["t"]]


def texto_plano(texto: str) -> str:
    return "".join(t["t"] + (f" ({t['url']})" if t.get("url") and t["url"] != t["t"] else "") for t in tramos(texto))


# ============================================================================ HTML
_CSS = """body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;max-width:46rem;margin:3rem auto;
padding:0 1.25rem;line-height:1.6;color:#1d1d1f}h1{font-size:2rem;line-height:1.2}h2{margin-top:2rem}
table{border-collapse:collapse;width:100%;margin:1rem 0}th,td{border:1px solid #ccc;padding:.4rem .6rem;text-align:left}
th{background:#f3f3f3}code,pre{font-family:ui-monospace,Consolas,monospace;background:#f5f5f5;border-radius:4px}
pre{padding:.8rem;overflow:auto}code{padding:0 .25rem}blockquote{border-left:3px solid #bbb;margin:1rem 0;
padding:.2rem 1rem;color:#555}hr{border:0;border-top:1px solid #ddd;margin:2rem 0}"""


def _html_linea(texto: str) -> str:
    partes = []
    for t in tramos(texto):
        x = html.escape(t["t"])
        if t.get("c"):
            x = f"<code>{x}</code>"
        if t.get("b"):
            x = f"<strong>{x}</strong>"
        if t.get("i"):
            x = f"<em>{x}</em>"
        if t.get("url"):
            x = f'<a href="{html.escape(t["url"], quote=True)}">{x}</a>'
        partes.append(x)
    return "".join(partes)


def a_html(md: str, titulo: str | None = None) -> str:
    cuerpo = []
    if titulo:
        cuerpo.append(f"<h1>{html.escape(titulo)}</h1>")
    for b in bloques(md):
        k = b[0]
        if k == "h":
            nivel = min(3, b[1] + 1) if titulo else b[1]  # con título propio, los # del texto bajan un nivel
            cuerpo.append(f"<h{nivel}>{_html_linea(b[2])}</h{nivel}>")
        elif k == "p":
            cuerpo.append(f"<p>{_html_linea(b[1])}</p>")
        elif k == "ul":
            cuerpo.append("<ul>" + "".join(f"<li>{_html_linea(x)}</li>" for x in b[1]) + "</ul>")
        elif k == "ol":
            inicio = b[1][0][0] if b[1] else 1
            cuerpo.append(f'<ol start="{inicio}">' + "".join(f"<li>{_html_linea(x)}</li>" for _, x in b[1]) + "</ol>")
        elif k == "quote":
            cuerpo.append(f"<blockquote>{_html_linea(b[1])}</blockquote>")
        elif k == "code":
            cuerpo.append(f"<pre><code>{html.escape(b[1])}</code></pre>")
        elif k == "hr":
            cuerpo.append("<hr>")
        elif k == "table":
            cab = "".join(f"<th>{_html_linea(c)}</th>" for c in b[1])
            filas = "".join("<tr>" + "".join(f"<td>{_html_linea(c)}</td>" for c in f) + "</tr>" for f in b[2])
            cuerpo.append(f"<table><thead><tr>{cab}</tr></thead><tbody>{filas}</tbody></table>")
    return (f'<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{html.escape(titulo or 'Documento')}</title><style>{_CSS}</style></head>\n<body>\n"
            + "\n".join(cuerpo) + "\n</body></html>\n")


# ============================================================================ DOCX
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_XML_MALO = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _x(s: str) -> str:
    return html.escape(_XML_MALO.sub("", s or ""), quote=True)


def _run(t: dict) -> str:
    rpr = ""
    if t.get("b"):
        rpr += "<w:b/>"
    if t.get("i"):
        rpr += "<w:i/>"
    if t.get("c"):
        rpr += '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>'
    if t.get("url"):
        rpr += '<w:color w:val="1F5FBF"/><w:u w:val="single"/>'
    texto = t["t"] + (f" ({t['url']})" if t.get("url") and t["url"] != t["t"] else "")
    return f'<w:r>{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{_x(texto)}</w:t></w:r>'


def _parrafo(texto: str, estilo: str | None = None, extra_ppr: str = "", runs: str | None = None) -> str:
    ppr = (f'<w:pStyle w:val="{estilo}"/>' if estilo else "") + extra_ppr
    contenido = runs if runs is not None else "".join(_run(t) for t in tramos(texto))
    return f'<w:p>{"<w:pPr>" + ppr + "</w:pPr>" if ppr else ""}{contenido}</w:p>'


def a_docx(md: str, titulo: str | None = None) -> bytes:
    cuerpo: list[str] = []
    nums: list[str] = ['<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>']
    siguiente_num = 2
    if titulo:
        cuerpo.append(_parrafo("", "Title", runs=_run({"t": titulo})))
    for b in bloques(md):
        k = b[0]
        if k == "h":
            cuerpo.append(_parrafo(b[2], f"Heading{b[1]}"))
        elif k == "p":
            cuerpo.append(_parrafo(b[1]))
        elif k == "ul":
            for item in b[1]:
                cuerpo.append(_parrafo(item, "ListParagraph", '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'))
        elif k == "ol":
            nid = siguiente_num
            siguiente_num += 1
            inicio = b[1][0][0] if b[1] else 1
            nums.append(f'<w:num w:numId="{nid}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0">'
                        f'<w:startOverride w:val="{inicio}"/></w:lvlOverride></w:num>')
            for _, item in b[1]:
                cuerpo.append(_parrafo(item, "ListParagraph", f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{nid}"/></w:numPr>'))
        elif k == "quote":
            cuerpo.append(_parrafo(b[1], "Quote"))
        elif k == "code":
            for linea in (b[1].split("\n") or [""]):
                cuerpo.append(_parrafo("", "Code", runs=_run({"t": linea or " "})))
        elif k == "hr":
            cuerpo.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="BBBBBB"/></w:pBdr></w:pPr></w:p>')
        elif k == "table":
            ncols = max([len(b[1])] + [len(f) for f in b[2]])
            ancho = int(9000 / max(1, ncols))
            grid = "".join(f'<w:gridCol w:w="{ancho}"/>' for _ in range(ncols))
            filas_xml = []
            for n, fila in enumerate([b[1]] + b[2]):
                celdas = []
                for c in range(ncols):
                    texto = fila[c] if c < len(fila) else ""
                    runs = "".join(_run({**t, "b": t.get("b") or n == 0}) for t in tramos(texto)) or _run({"t": ""})
                    sombra = '<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>' if n == 0 else ""
                    celdas.append(f'<w:tc><w:tcPr><w:tcW w:w="{ancho}" w:type="dxa"/>{sombra}</w:tcPr>'
                                  f"<w:p>{runs}</w:p></w:tc>")
                filas_xml.append("<w:tr>" + "".join(celdas) + "</w:tr>")
            borde = '<w:{0} w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
            bordes = "".join(borde.format(l) for l in ("top", "left", "bottom", "right", "insideH", "insideV"))
            cuerpo.append(f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>{bordes}</w:tblBorders>'
                          f'<w:tblCellMar><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>'
                          f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{''.join(filas_xml)}</w:tbl>")
            cuerpo.append("<w:p/>")
    documento = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document xmlns:w="{_W}" '
                 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>'
                 + "".join(cuerpo)
                 + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1418" w:right="1418" w:bottom="1418" '
                   'w:left="1418" w:header="709" w:footer="709" w:gutter="0"/></w:sectPr></w:body></w:document>')
    numeracion = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:numbering xmlns:w="{_W}">'
                  '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/><w:lvl w:ilvl="0">'
                  '<w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/>'
                  '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
                  '<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/><w:lvl w:ilvl="0">'
                  '<w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>'
                  '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
                  + "".join(nums) + "</w:numbering>")
    estilos = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles xmlns:w="{_W}">'
               '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
               '<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="es-ES"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
               '<w:spacing w:after="140" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
               '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
               '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
               '<w:qFormat/><w:pPr><w:spacing w:after="240"/></w:pPr><w:rPr><w:sz w:val="52"/><w:szCs w:val="52"/></w:rPr></w:style>'
               + "".join(
                   f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:basedOn w:val="Normal"/>'
                   f'<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="{b}" w:after="120"/>'
                   f'<w:outlineLvl w:val="{n - 1}"/></w:pPr><w:rPr><w:b/><w:sz w:val="{s}"/><w:szCs w:val="{s}"/></w:rPr></w:style>'
                   for n, s, b in ((1, 34, 360), (2, 28, 300), (3, 24, 240)))
               + '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/>'
                 '<w:qFormat/><w:pPr><w:spacing w:after="60"/><w:ind w:left="720"/></w:pPr></w:style>'
                 '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/><w:qFormat/>'
                 '<w:pPr><w:ind w:left="567"/></w:pPr><w:rPr><w:i/><w:color w:val="555555"/></w:rPr></w:style>'
                 '<w:style w:type="paragraph" w:styleId="Code"><w:name w:val="Code"/><w:basedOn w:val="Normal"/>'
                 '<w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>'
                 '</w:pPr><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:sz w:val="19"/></w:rPr></w:style>'
                 "</w:styles>")
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{_x(titulo or '')}</dc:title><dc:creator>SARA</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{ahora}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{ahora}</dcterms:modified></cp:coreProperties>')
    tipos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
             '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
             "</Types>")
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            "</Relationships>")
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
                "</Relationships>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipos)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", documento)
        z.writestr("word/styles.xml", estilos)
        z.writestr("word/numbering.xml", numeracion)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("docProps/core.xml", core)
    return buf.getvalue()


# ============================================================================ PDF
# Anchuras de Helvetica (unidades de 1/1000 em) para ASCII 32..126, de su AFM estándar.
_ANCHO_HELV = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
    556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833,
    722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556,
    556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334,
    260, 334, 584,
]
_BASE_ACENTO = str.maketrans("áéíóúüñÁÉÍÓÚÜÑàèìòùÀÈÌÒÙçÇ", "aeiouunAEIOUUNaeiouAEIOUcC")


def _ancho(texto: str, fuente: str, tam: float) -> float:
    total = 0
    for ch in texto.translate(_BASE_ACENTO):
        o = ord(ch)
        if fuente == "F4":  # Courier: monoespaciada
            total += 600
        elif 32 <= o <= 126:
            total += _ANCHO_HELV[o - 32]
        else:
            total += 556
    if fuente == "F2":
        total *= 1.06
    return total * tam / 1000.0


def _pdf_texto(s: str) -> str:
    datos = (s or "").encode("cp1252", errors="replace")
    return datos.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").decode("latin-1")


def a_pdf(md: str, titulo: str | None = None) -> bytes:
    ancho_pag, alto_pag, margen = 595.0, 842.0, 56.0
    util = ancho_pag - 2 * margen
    paginas: list[list[str]] = [[]]
    estado = {"y": alto_pag - margen}

    def asegurar(alto: float) -> None:
        """Si no cabe `alto` en la página actual, empieza otra."""
        if estado["y"] - alto < margen:
            paginas.append([])
            estado["y"] = alto_pag - margen

    def fuente_de(t: dict, negrita: bool, cursiva: bool, mono: bool) -> str:
        if mono or t.get("c"):
            return "F4"
        if t.get("b") or negrita:
            return "F2"
        if t.get("i") or cursiva:
            return "F3"
        return "F1"

    def ajustar(texto: str, tam: float, ancho: float, negrita=False, cursiva=False) -> list[list[tuple[str, str]]]:
        """Parte el texto en líneas que caben en `ancho`. Cada línea: [(texto, fuente)]."""
        palabras: list[tuple[str, str]] = []
        for t in tramos(texto):
            fuente = fuente_de(t, negrita, cursiva, False)
            contenido = t["t"] + (f" ({t['url']})" if t.get("url") and t["url"] != t["t"] else "")
            for trozo in re.split(r"(\s+)", contenido):
                if trozo:
                    palabras.append((trozo, fuente))
        lineas: list[list[tuple[str, str]]] = []
        linea: list[tuple[str, str]] = []
        ocupado = 0.0
        for palabra, fuente in palabras:
            if palabra.isspace():
                if linea:
                    linea.append((" ", fuente))
                    ocupado += _ancho(" ", fuente, tam)
                continue
            w = _ancho(palabra, fuente, tam)
            if ocupado + w > ancho and linea:
                while linea and linea[-1][0] == " ":
                    linea.pop()
                lineas.append(linea)
                linea, ocupado = [], 0.0
            if w > ancho:  # palabra más larga que la línea: se corta por caracteres
                trozo = ""
                for ch in palabra:
                    if trozo and _ancho(trozo + ch, fuente, tam) > ancho:
                        lineas.append([(trozo, fuente)])
                        trozo = ""
                    trozo += ch
                linea, ocupado = [(trozo, fuente)], _ancho(trozo, fuente, tam)
                continue
            linea.append((palabra, fuente))
            ocupado += w
        while linea and linea[-1][0] == " ":
            linea.pop()
        if linea:
            lineas.append(linea)
        return lineas

    def pintar(segmentos: list[tuple[str, str]], tam: float, x: float, base: float) -> None:
        for texto, fuente in segmentos:
            if texto:
                paginas[-1].append(f"BT /{fuente} {tam:.1f} Tf {x:.2f} {base:.2f} Td ({_pdf_texto(texto)}) Tj ET")
                x += _ancho(texto, fuente, tam)

    def parrafo(texto: str, tam: float = 11, x0: float = margen, ancho: float = util, negrita=False, cursiva=False,
                despues: float = 6, marca: str | None = None, x_marca: float = margen) -> None:
        lineas = ajustar(texto, tam, ancho, negrita, cursiva)
        if not lineas:
            estado["y"] -= tam * 0.8
            return
        alto = tam * 1.45
        for k, segmentos in enumerate(lineas):
            asegurar(alto)
            base = estado["y"] - tam * 1.15
            if k == 0 and marca:
                pintar([(marca, "F1")], tam, x_marca, base)
            pintar(segmentos, tam, x0, base)
            estado["y"] -= alto
        estado["y"] -= despues

    def codigo(texto: str, tam: float = 9.5) -> None:
        por_linea = max(10, int(util / (0.6 * tam)))  # Courier es monoespaciada
        alto = tam * 1.4
        for linea in (texto or "").split("\n"):
            trozos = [linea[i:i + por_linea] for i in range(0, len(linea), por_linea)] or [""]
            for trozo in trozos:
                asegurar(alto)
                if trozo:
                    pintar([(trozo, "F4")], tam, margen + 6, estado["y"] - tam * 1.1)
                estado["y"] -= alto
        estado["y"] -= 6

    if titulo:
        parrafo(titulo, tam=20, negrita=True, despues=10)
    for b in bloques(md):
        k = b[0]
        if k == "h":
            tam = {1: 16, 2: 13.5, 3: 12}[b[1]]
            estado["y"] -= 6
            asegurar(tam * 4)  # un título no se queda solo al pie de la página
            parrafo(b[2], tam=tam, negrita=True, despues=4)
        elif k == "p":
            parrafo(b[1])
        elif k == "ul":
            for item in b[1]:
                parrafo(item, x0=margen + 16, ancho=util - 16, despues=2, marca=chr(8226), x_marca=margen + 4)
            estado["y"] -= 4
        elif k == "ol":
            for num, item in b[1]:
                parrafo(item, x0=margen + 20, ancho=util - 20, despues=2, marca=f"{num}.", x_marca=margen)
            estado["y"] -= 4
        elif k == "quote":
            parrafo(b[1], x0=margen + 18, ancho=util - 18, cursiva=True)
        elif k == "code":
            codigo(b[1])
        elif k == "hr":
            asegurar(16)
            estado["y"] -= 6
            paginas[-1].append(f"0.75 G 0.6 w {margen:.2f} {estado['y']:.2f} m {ancho_pag - margen:.2f} {estado['y']:.2f} l S 0 G")
            estado["y"] -= 10
        elif k == "table":
            cabecera, filas = b[1], b[2]
            ncols = max([len(cabecera)] + [len(f) for f in filas]) or 1
            col = util / ncols
            tam, alto = 9.5, 9.5 * 1.45
            for n, fila in enumerate([cabecera] + filas):
                celdas = [ajustar(fila[c] if c < len(fila) else "", tam, col - 6, negrita=(n == 0)) for c in range(ncols)]
                alto_fila = max(1, max(len(c) for c in celdas)) * alto + 4
                asegurar(min(alto_fila, alto_pag - 2 * margen))
                arriba = estado["y"]
                for c, lineas in enumerate(celdas):
                    for k2, segmentos in enumerate(lineas):
                        pintar(segmentos, tam, margen + c * col + 3, arriba - tam * 1.15 - k2 * alto)
                estado["y"] = arriba - alto_fila
                paginas[-1].append(f"0.8 G 0.4 w {margen:.2f} {estado['y'] + 1:.2f} m {ancho_pag - margen:.2f} "
                                   f"{estado['y'] + 1:.2f} l S 0 G")
            estado["y"] -= 8
    # --- objetos del PDF -----------------------------------------------------------------
    objetos: list[bytes] = []

    def obj(contenido: bytes) -> int:
        objetos.append(contenido)
        return len(objetos)

    fuentes = {
        "F1": obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"),
        "F2": obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"),
        "F3": obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique /Encoding /WinAnsiEncoding >>"),
        "F4": obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"),
    }
    recursos = ("<< /Font << " + " ".join(f"/{k} {v} 0 R" for k, v in fuentes.items()) + " >> >>").encode()
    id_paginas = len(objetos) + 2 * len(paginas) + 1  # el árbol de páginas va después de las páginas
    ids_pagina = []
    for n, ops in enumerate(paginas):
        pie = f"BT /F1 8.0 Tf {ancho_pag / 2 - 8:.2f} {margen / 2:.2f} Td ({n + 1}/{len(paginas)}) Tj ET"
        flujo = zlib.compress(("\n".join([o for o in ops if o] + [pie])).encode("latin-1"))
        id_flujo = obj(b"<< /Length " + str(len(flujo)).encode() + b" /Filter /FlateDecode >>\nstream\n" + flujo + b"\nendstream")
        ids_pagina.append(obj(f"<< /Type /Page /Parent {id_paginas} 0 R /MediaBox [0 0 {ancho_pag:.0f} {alto_pag:.0f}] "
                              f"/Contents {id_flujo} 0 R /Resources ".encode() + recursos + b" >>"))
    assert obj(("<< /Type /Pages /Kids [" + " ".join(f"{i} 0 R" for i in ids_pagina) + f"] /Count {len(ids_pagina)} >>").encode()) == id_paginas
    info = obj(("<< /Title (" + _pdf_texto(titulo or "") + ") /Producer (SARA) >>").encode("latin-1"))
    catalogo = obj(f"<< /Type /Catalog /Pages {id_paginas} 0 R >>".encode())
    salida = io.BytesIO()
    salida.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    posiciones = []
    for n, contenido in enumerate(objetos, 1):
        posiciones.append(salida.tell())
        salida.write(f"{n} 0 obj\n".encode() + contenido + b"\nendobj\n")
    xref = salida.tell()
    salida.write(f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode())
    for p in posiciones:
        salida.write(f"{p:010d} 00000 n \n".encode())
    salida.write(f"trailer\n<< /Size {len(objetos) + 1} /Root {catalogo} 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return salida.getvalue()


# ============================================================================ hojas de cálculo
def _columna(n: int) -> str:
    letras = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        letras = chr(65 + r) + letras
    return letras


def _es_numero(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    return bool(re.fullmatch(r"-?\d+(\.\d+)?", str(v).strip())) and len(str(v).strip()) < 16


def a_xlsx(filas: list[list], nombre_hoja: str = "Hoja1") -> bytes:
    xml_filas = []
    anchos: dict[int, int] = {}
    for r, fila in enumerate(filas):
        celdas = []
        for c, v in enumerate(fila):
            ref = f"{_columna(c)}{r + 1}"
            estilo = ' s="1"' if r == 0 else ""
            if v is None or v == "":
                continue
            anchos[c] = max(anchos.get(c, 8), min(60, len(str(v)) + 2))
            if _es_numero(v):
                celdas.append(f'<c r="{ref}"{estilo}><v>{v}</v></c>')
            else:
                celdas.append(f'<c r="{ref}" t="inlineStr"{estilo}><is><t xml:space="preserve">{_x(str(v))}</t></is></c>')
        xml_filas.append(f'<row r="{r + 1}">' + "".join(celdas) + "</row>")
    cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{w}" customWidth="1"/>' for c, w in sorted(anchos.items()))
    hoja = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            + (f"<cols>{cols}</cols>" if cols else "") + "<sheetData>" + "".join(xml_filas) + "</sheetData></worksheet>")
    libro = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
             '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
             f'<sheets><sheet name="{_x(nombre_hoja[:31])}" sheetId="1" r:id="rId1"/></sheets></workbook>')
    estilos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
               '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
               '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
               '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
               '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
               '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
               '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>')
    tipos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
             '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
             '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
             "</Types>")
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>")
    libro_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                  '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                  '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                  '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                  "</Relationships>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipos)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", libro)
        z.writestr("xl/_rels/workbook.xml.rels", libro_rels)
        z.writestr("xl/worksheets/sheet1.xml", hoja)
        z.writestr("xl/styles.xml", estilos)
    return buf.getvalue()


def a_csv(filas: list[list]) -> str:
    buf = io.StringIO()
    escritor = csv.writer(buf, delimiter=";")  # ";" para que Excel en español lo abra por columnas
    for fila in filas:
        escritor.writerow(["" if v is None else v for v in fila])
    return buf.getvalue()


# ============================================================================ punto de entrada
FORMATOS_DOCUMENTO = {".md", ".txt", ".html", ".htm", ".docx", ".pdf"}
FORMATOS_HOJA = {".csv", ".xlsx"}


def guardar_documento(destino: Path, contenido: str, titulo: str | None = None) -> str:
    ext = destino.suffix.lower()
    if ext not in FORMATOS_DOCUMENTO:
        raise ValueError(f"formato no admitido: {ext or '(sin extensión)'}; usa .docx, .pdf, .html, .md o .txt")
    destino.parent.mkdir(parents=True, exist_ok=True)
    if ext in (".md", ".txt"):
        texto = (f"# {titulo}\n\n" if titulo and ext == ".md" else (f"{titulo}\n\n" if titulo else "")) + (contenido or "")
        destino.write_text(texto, encoding="utf-8")
    elif ext in (".html", ".htm"):
        destino.write_text(a_html(contenido, titulo), encoding="utf-8")
    elif ext == ".docx":
        destino.write_bytes(a_docx(contenido, titulo))
    else:
        destino.write_bytes(a_pdf(contenido, titulo))
    return f"{destino.name} ({destino.stat().st_size} bytes)"


def guardar_hoja(destino: Path, filas: list[list]) -> str:
    ext = destino.suffix.lower()
    if ext not in FORMATOS_HOJA:
        raise ValueError(f"formato no admitido: {ext or '(sin extensión)'}; usa .xlsx o .csv")
    if not isinstance(filas, list) or not all(isinstance(f, list) for f in filas):
        raise ValueError("«filas» debe ser una lista de filas, y cada fila una lista de valores")
    destino.parent.mkdir(parents=True, exist_ok=True)
    if ext == ".csv":
        destino.write_text(a_csv(filas), encoding="utf-8-sig")
    else:
        destino.write_bytes(a_xlsx(filas))
    return f"{destino.name} ({len(filas)} filas)"
