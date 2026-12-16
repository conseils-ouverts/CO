"""Métropole européenne de Lille : délibérations publiées en données ouvertes (API OGC Features du
géoserveur de la MEL, jeu « Délibérations votées en Conseil et Bureau métropolitains »).

Chaque délibération : numéro (« 26-C-0301 » pour le conseil, « B » pour le bureau), objet, PDF
(diffuweb.lillemetropole.fr), date de la séance, thème, rapporteur (vice-président délégué).
Les séances du conseil sont les dates distinctes des délibérations de catégorie CONSEIL.
L'ordre du jour et la note de synthèse de la prochaine séance sont sur la page du conseil
(lillemetropole.fr/le-conseil-metropolitain) ; les comptes rendus ne sont pas listés.
"""

import logging
import re
from datetime import date

from bs4 import BeautifulSoup

from ...outils.textes import espaces
from . import DelibSource, DocSource, SeanceSource

log = logging.getLogger(__name__)
API = ("https://data.lillemetropole.fr/geoserver/ogc/features/v1/collections/"
       "mel_administration_et_action_publique:deliberation/items?f=application/json&limit=20000")
PAGE_CONSEIL = "https://www.lillemetropole.fr/le-conseil-metropolitain"
_cache: list[dict] = []


def _toutes(s) -> list[dict]:
    if not _cache:
        r = s.get(API, timeout=(15, 300))
        r.raise_for_status()
        _cache.extend(f["properties"] for f in r.json()["features"])
    return _cache


def _conseil(c, s) -> list[dict]:
    return [p for p in _toutes(s) if p.get("categorie") == "CONSEIL" and (p.get("date_delib") or "")[:10] >= c.depuis]


def _documents_page(s) -> dict[date, list[DocSource]]:
    """Ordre du jour, note de synthèse et convocation de la prochaine séance (page du conseil)."""
    out: dict[date, list[DocSource]] = {}
    try:
        r = s.get(PAGE_CONSEIL, timeout=(15, 60))
        r.raise_for_status()
    except Exception as e:
        log.warning("Page du conseil de la MEL indisponible (%s)", e)
        return out
    for a in BeautifulSoup(r.text, "html.parser").find_all("a", href=True):
        texte = espaces(a.get_text())
        m = re.search(r"Ordre du jour du Conseil métropolitain du (\d{1,2} \w+ \d{4})", texte)
        if m and "Note" not in texte:
            from ...outils.textes import parse_date_fr
            if d := parse_date_fr(m.group(1)):
                out.setdefault(d, []).append(DocSource("ordre_du_jour", a["href"], texte.replace(" (.pdf)", "")))
    return out


def seances(c, s) -> list[SeanceSource]:
    dates = sorted({date.fromisoformat(p["date_delib"][:10]) for p in _conseil(c, s)})
    docs = _documents_page(s)
    return [SeanceSource(d, f"{c.assemblee} du {d:%d/%m/%Y}", url=PAGE_CONSEIL, documents=docs.get(d, []))
            for d in dates]


def _rapporteur(nom: str | None) -> str | None:
    """« VOITURIEZ Anne » → « Anne VOITURIEZ »."""
    if not nom:
        return None
    mots = nom.split()
    nom_famille = [m for m in mots if m.isupper() and len(m) > 1]
    prenoms = [m for m in mots if m not in nom_famille]
    return " ".join([*prenoms, *nom_famille]) if nom_famille and prenoms else nom


def deliberations(c, s, seance: SeanceSource) -> list[DelibSource]:
    rows = [p for p in _conseil(c, s) if p["date_delib"][:10] == seance.date.isoformat()]
    rows.sort(key=lambda p: p["num_delib"])
    return [DelibSource(numero=p["num_delib"], titre=espaces(p.get("objet") or ""), url=p.get("url_delib"),
                        ordre=i, commission=p.get("theme"), rapporteur=_rapporteur(p.get("nom_president")),
                        statut="adoptee")
            for i, p in enumerate(rows, 1)]
