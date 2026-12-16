"""Ville de Lille : pages du site lille.fr.

    /Votre-Mairie/Le-conseil-municipal/Listes-des-deliberations-des-seances-du-conseil-municipal
        « Liste des délibérations du conseil municipal du 16 octobre 2026 (.pdf) »
        « Procès verbal du CM du 8 décembre 2023 (.pdf) »

La liste (PDF) donne pour chaque délibération son numéro (« 26/353 »), son titre et son résultat
(« Adoptée à l'unanimité. »). Le texte intégral des délibérations n'est publié que dans les
recueils des actes (un PDF par mois ou par jour, sans découpage) : il n'est pas repris.
Les vidéos sont hébergées par Vodalys, sans sous-titres : pas de texte des débats.
"""

import logging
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


def deliberations(c, s, seance: SeanceSource) -> list[DelibSource]:
    liste = next((d for d in seance.documents if d.type == "compte_rendu"), None)
    if liste is None:
        return []
    r = s.get(liste.url, timeout=(15, 120))
    r.raise_for_status()
    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        texte = "\n".join(page.get_text() for page in doc)
    return parse_liste(texte)
