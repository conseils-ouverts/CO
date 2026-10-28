"""Extraction de lignes de texte positionnées dans les PDF (PyMuPDF)."""

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .textes import tirets

# Certaines polices des annexes transforment la ligature « ti » en « 7 » : « primi7f ».
LIGATURE_TI = re.compile(r"(?<=[A-Za-zÀ-ÿ])7(?=[a-zà-ÿ])")


@dataclass
class Line:
    page: int          # index de page (0 = première page du PDF)
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    size: float
    bold_prefix: str   # texte des premiers fragments en gras
    bold: bool         # ligne entièrement en gras
    italic: bool       # ligne entièrement en italique


def fix_ligatures(text: str) -> str:
    return LIGATURE_TI.sub("ti", text)


def open_pdf(path: Path) -> pymupdf.Document:
    return pymupdf.open(path)


ALLEGER_DES = 5 * 2**20   # en dessous, le gain est de quelques % (mesuré le 28 octobre 2026)


def alleger(path: Path) -> tuple[int, int] | None:
    """Supprime les objets en double d'un gros PDF, sans perte (même texte, même rendu, mêmes pages).

    Les PV produits depuis 2023 (Aspose) intègrent la police Arial à chaque page : 869 Mo → 39 Mo
    pour celui du 15 décembre 2025. Le fichier n'est remplacé que si le texte de chaque page est
    identique. Renvoie (taille avant, taille après), ou None si rien n'a changé."""
    avant = path.stat().st_size
    if avant < ALLEGER_DES:
        return None
    tmp = path.with_name(path.name + ".allege")
    with pymupdf.open(path) as d:
        d.save(tmp, garbage=4, deflate=True, use_objstms=1)
    with pymupdf.open(path) as a, pymupdf.open(tmp) as b:
        identique = a.page_count == b.page_count and all(a[i].get_text() == b[i].get_text()
                                                         for i in range(a.page_count))
    if not identique or tmp.stat().st_size >= avant:
        tmp.unlink()
        return None
    tmp.replace(path)
    return avant, path.stat().st_size


def _line(page_no: int, bbox, spans: list[dict]) -> Line:
    spans = [{**s, "text": tirets(s["text"])} for s in spans if s["text"]]
    text = "".join(s["text"] for s in spans)
    bold_prefix = ""
    for s in spans:
        if "Bold" not in s["font"] and s["text"].strip():
            break
        bold_prefix += s["text"]
    visible = [s for s in spans if s["text"].strip()] or spans
    return Line(
        page=page_no, x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3], text=text,
        size=max((s["size"] for s in spans), default=0),
        bold_prefix=bold_prefix,
        bold=bool(visible) and all("Bold" in s["font"] for s in visible),
        italic=bool(visible) and all("Italic" in s["font"] or s["flags"] & 2 for s in visible),
    )


def horizontal_lines(page: pymupdf.Page) -> list[Line]:
    """Lignes de texte horizontales, triées dans l'ordre de lecture."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for l in block.get("lines", []):
            if round(l["dir"][0]) == 1 and (line := _line(page.number, l["bbox"], l["spans"])).text.strip():
                lines.append(line)
    lines.sort(key=lambda l: (round(l.y0, 0), l.x0))
    return lines


def rotated_lines(page: pymupdf.Page) -> list[Line]:
    """Lignes écrites de bas en haut (pages en paysage), exprimées dans le repère de lecture :
    x croît de gauche à droite et y de haut en bas, comme sur la page remise à l'endroit.
    La boîte d'origine (repère de la page) reste accessible via `page_bbox`."""
    height = page.rect.height
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for l in block.get("lines", []):
            if (round(l["dir"][0]), round(l["dir"][1])) != (0, -1):
                continue
            x0, y0, x1, y1 = l["bbox"]
            line = _line(page.number, (height - y1, x0, height - y0, x1), l["spans"])
            if line.text.strip():
                lines.append(line)
    lines.sort(key=lambda l: (l.y0, l.x0))
    return lines


def page_bbox(page: pymupdf.Page, x0: float, y0: float, x1: float, y1: float) -> pymupdf.Rect:
    """Repère de lecture d'une page tournée → rectangle dans le repère de la page."""
    height = page.rect.height
    return pymupdf.Rect(y0, height - x1, y1, height - x0)


def render_rotated(page: pymupdf.Page, clip: pymupdf.Rect, dpi: int = 400) -> bytes:
    """Image PNG (niveaux de gris) d'une zone d'une page tournée, remise à l'horizontale."""
    matrix = pymupdf.Matrix(dpi / 72, dpi / 72).prerotate(90)
    return page.get_pixmap(matrix=matrix, clip=clip, colorspace=pymupdf.csGRAY).tobytes("png")


def page_text(doc: pymupdf.Document, first: int = 0, last: int | None = None) -> str:
    last = doc.page_count if last is None else min(last, doc.page_count)
    return tirets("\n".join(doc[i].get_text() for i in range(first, last)))
