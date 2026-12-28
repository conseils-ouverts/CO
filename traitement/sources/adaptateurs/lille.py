"""Ville de Lille : pages du site lille.fr.

    /Votre-Mairie/Le-conseil-municipal/Listes-des-deliberations-des-seances-du-conseil-municipal
        « Liste des délibérations du conseil municipal du 16 octobre 2026 (.pdf) »
        « Procès verbal du CM du 8 décembre 2023 (.pdf) »

La liste (PDF) donne pour chaque délibération son numéro (« 26/353 »), son titre et son résultat
(« Adoptée à l'unanimité. »). De juillet 2020 à juin 2022, il n'y a pas de liste, et deux listes
(30/09/2022, 23/06/2023) sont des images : les délibérations sont alors lues dans le procès-verbal
(« 20/293 - SCIC … - Désignation … » puis, après les débats, « Adoptée. » ou « Adoptées. » pour le groupe).
Une liste ou un PV sans texte (image) est lu par OCR (tesseract). Le texte intégral des délibérations n'est publié que dans les
recueils des actes (un PDF par mois ou par jour, sans découpage) : il n'est pas repris.
Les vidéos sont hébergées par Vodalys, sans sous-titres : pas de texte des débats.
"""

import glob
import logging
import os
import re
from datetime import date
from urllib.parse import urljoin

import pymupdf
from bs4 import BeautifulSoup

from ...outils.textes import espaces, parse_date_fr
from . import DelibSource, DocSource, SeanceSource, statut_de

log = logging.getLogger(__name__)
BASE = "https://www.lille.fr"
PAGE = BASE + "/Votre-Mairie/Le-conseil-municipal/Listes-des-deliberations-des-seances-du-conseil-municipal"
LIGNE = re.compile(r"^(\d{2}/\d{2,4})(?:\s+(.*))?$")
RESULTAT = re.compile(r"^(Adoptée?s?|Rejetée?s?|Retirée?s?|Le Conseil Municipal prend acte|Prend acte|"
                      r"Le Conseil Municipal a pris acte|Non adoptée?)\b.*", re.I)


def seances(c, s) -> list[SeanceSource]:
    r = s.get(PAGE, timeout=(15, 60))
    r.raise_for_status()
    found: dict[date, SeanceSource] = {}
    for a in BeautifulSoup(r.text, "html.parser").find_all("a", href=True):
        texte = espaces(a.get_text()).replace(" (.pdf)", "")
        if m := re.search(r"Liste des délibérations du conseil municipal du (\d{1,2}(?:er)? \w+ \d{4})", texte):
            kind = "compte_rendu"
        elif m := re.search(r"Procès[- ]verbal du CM du (\d{1,2}(?:er)? \w+ \d{4})", texte):
            kind = "pv"
        else:
            continue
        d = parse_date_fr(m.group(1))
        if d is None or d.isoformat() < c.depuis:
            continue
        sc = found.setdefault(d, SeanceSource(d, f"{c.assemblee} du {d:%d/%m/%Y}", url=PAGE))
        if kind not in {x.type for x in sc.documents}:
            sc.documents.append(DocSource(kind, urljoin(BASE, a["href"]), texte))
    return sorted(found.values(), key=lambda x: x.date)


def parse_liste(texte: str) -> list[DelibSource]:
    out: list[DelibSource] = []
    courant: list[str] = []

    def clore() -> None:
        if not out or not courant:
            return
        lignes = [espaces(l) for l in courant if espaces(l)]
        resultat = None
        for i, l in enumerate(lignes):
            if RESULTAT.match(l):
                resultat, lignes = " ".join(lignes[i:]).rstrip("."), lignes[:i]
                break
        out[-1].titre = espaces(" ".join(lignes)).rstrip(".")
        out[-1].resultat = resultat
        out[-1].statut = statut_de(resultat) or ("adoptee" if resultat and "acte" in resultat.lower() else None)

    for ligne in texte.splitlines():
        if m := LIGNE.match(ligne.strip()):
            clore()
            courant = [m.group(2) or ""]
            out.append(DelibSource(numero=m.group(1), titre="", ordre=len(out) + 1))
        elif out:
            courant.append(ligne)
    clore()
    return out


PV_DELIB = re.compile(r"^(?P<numero>\d{2}/\d{2,4})\s*[-–]\s*(?P<titre>.*)$")
PV_ORATEUR = re.compile(r"^(M\.|Mme|Monsieur|Madame)\s+\S.{0,80}?\s[-–]\s")


def parse_pv(texte: str) -> list[DelibSource]:
    """Délibérations d'un PV de la Ville de Lille : titre sur une ou plusieurs lignes (jusqu'au point final),
    résultat (« Adoptée. », « Adoptées. ») valant pour les délibérations présentées depuis le précédent.
    Un numéro vu deux fois (sommaire) garde sa première place et son titre le plus long."""
    lignes = [espaces(l) for l in texte.splitlines()]
    lignes = [l for l in lignes if l]
    par_numero: dict[str, DelibSource] = {}
    en_attente: list[DelibSource] = []
    i = 0
    while i < len(lignes):
        l = lignes[i]
        if m := PV_DELIB.match(l):
            morceaux = [m.group("titre")]
            while not morceaux[-1].endswith(".") and i + 1 < len(lignes) and len(morceaux) < 8:
                suite = lignes[i + 1]
                if PV_DELIB.match(suite) or PV_ORATEUR.match(suite) or RESULTAT.match(suite):
                    break
                morceaux.append(suite)
                i += 1
            titre = espaces(" ".join(morceaux)).rstrip(".").strip(" -–")
            d = par_numero.get(m.group("numero"))
            if d is None:
                d = par_numero[m.group("numero")] = DelibSource(numero=m.group("numero"), titre=titre,
                                                                  ordre=len(par_numero) + 1)
            elif len(titre) > len(d.titre):
                d.titre = titre
            if d not in en_attente:
                en_attente.append(d)
        elif RESULTAT.match(l) and en_attente:
            resultat = l.rstrip(".")
            for d in en_attente:
                if d.resultat is None:
                    d.resultat = resultat
                    d.statut = statut_de(resultat) or ("adoptee" if "acte" in resultat.lower() else None)
            en_attente = []
        i += 1
    return [d for d in par_numero.values() if d.titre]


def _tessdata() -> str | None:
    return os.environ.get("TESSDATA_PREFIX") or next(iter(sorted(glob.glob("/usr/share/tesseract-ocr/*/tessdata"))), None)


def _texte(s, url: str) -> str:
    """Texte du PDF ; par OCR (tesseract) s'il n'est fait que d'images (liste du 23/06/2023 : 45 s)."""
    r = s.get(url, timeout=(15, 120))
    r.raise_for_status()
    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        texte = "\n".join(page.get_text() for page in doc)
        if len(texte.strip()) < 50 and doc.page_count and (tessdata := _tessdata()):
            log.info("PDF sans texte, lu par OCR (%d pages) : %s", doc.page_count, url)
            texte = "\n".join(page.get_textpage_ocr(language="fra", dpi=300, full=True, tessdata=tessdata).extractText()
                              for page in doc)
    return texte


def deliberations(c, s, seance: SeanceSource) -> list[DelibSource]:
    liste = next((d for d in seance.documents if d.type == "compte_rendu"), None)
    out = parse_liste(_texte(s, liste.url)) if liste else []
    pv = next((d for d in seance.documents if d.type == "pv"), None)
    if not out and pv:      # pas de liste (2020-2022), ou liste scannée sans texte
        out = parse_pv(_texte(s, pv.url))
        log.info("Délibérations lues dans le procès-verbal : %d", len(out))
    return out
