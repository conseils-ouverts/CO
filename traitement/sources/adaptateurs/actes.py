"""Portail « Diffusion des actes réglementaires » (deliberations.toulouse.fr) : Ville de Toulouse
(nomDuSite=1) et Toulouse Métropole (nomDuSite=2).

    ?p=recherche&nomDuSite=N                liste déroulante des séances (option AAAA-MM-JJ)
    POST ?p=ajaxRechercheDocument            résultats d'une séance (HTML dans une chaîne JSON),
                                             40 par page au plus : référence, titre, type, PDF

Types de document : Ordre du jour, Procès-verbal, Liste des délibérations examinées,
Compte-rendu de décisions, Délibération. Seules les délibérations adoptées sont publiées.
Complément : le jeu de données ouvert de la collectivité (data.toulouse-metropole.fr) donne le
rapporteur, le rang dans l'ordre du jour et le vote (pour, contre, noms des opposants).
"""

import json
import logging
import re
import time
from datetime import date
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ...outils.textes import espaces
from . import DelibSource, DocSource, SeanceSource, statut_de

log = logging.getLogger(__name__)
PAR_PAGE = 40
TYPES = {"ordre du jour": "ordre_du_jour", "procès-verbal": "pv", "liste des délibérations examinées": "compte_rendu"}
# Jeux de données ouverts (Opendatasoft) : délibérations du mandat, avec le vote.
OPENDATA = {1: "deliberations-a-partir-de-mars-2026-mairie-de-toulouse",
            2: "deliberations-a-partir-d-avril-2026-toulouse-metropole"}
ODS = "https://data.toulouse-metropole.fr/api/explore/v2.1/catalog/datasets/{}/exports/json"
MOIS = {"janv": 1, "févr": 2, "fevr": 2, "mars": 3, "avr": 4, "mai": 5, "juin": 6, "juil": 7, "août": 8,
        "aout": 8, "sept": 9, "oct": 10, "nov": 11, "déc": 12, "dec": 12}


def seances(c, s) -> list[SeanceSource]:
    base, site = c.source["base"], c.source["site"]
    r = s.get(urljoin(base, f"?p=recherche&nomDuSite={site}"), timeout=(15, 120))
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    select = soup.find("select", id="inputSeanceDelib")
    out = []
    for o in select.find_all("option") if select else []:
        v = o.get("value") or ""
        if re.match(r"\d{4}-\d{2}-\d{2}$", v):
            d = date.fromisoformat(v)
            if v < c.depuis or not _est_conseil(c, s, d):
                continue        # avant la période suivie, ou séance du bureau (Toulouse Métropole)
            out.append(SeanceSource(d, f"{c.assemblee} du {d:%d/%m/%Y}",
                                    url=urljoin(base, f"?p=recherche&nomDuSite={site}")))
    return sorted(out, key=lambda x: x.date)


def _est_conseil(c, s, jour: date) -> bool:
    """Le portail liste ensemble séances du conseil et du bureau : la colonne « type de séance »
    des actes de la date tranche."""
    base, site = c.source["base"], c.source["site"]
    r = s.post(urljoin(base, f"?p=ajaxRechercheDocument&nomDuSite={site}"), timeout=(15, 120), data={
        "nomDuSite": site, "seance": jour.isoformat(), "nbElement": 15, "page": 1, "typetri": "Asc",
        "tri": "ref_doc", "typeRecherche": "AND", "recherche": ""})
    r.raise_for_status()
    soup = BeautifulSoup(json.loads(r.text), "html.parser")
    types = {espaces(tr.find_all("td")[4].get_text()).lower() for tr in soup.find_all("tr")
             if len(tr.find_all("td")) >= 5}
    return any("conseil" in t for t in types)


def _resultats(c, s, jour: date) -> list[tuple[str, str, str, str]]:
    """(référence, titre, type, url du PDF) de tous les actes de la séance."""
    base, site = c.source["base"], c.source["site"]
    out, page = [], 1
    while True:
        r = s.post(urljoin(base, f"?p=ajaxRechercheDocument&nomDuSite={site}"), timeout=(15, 120), data={
            "nomDuSite": site, "seance": jour.isoformat(), "nbElement": PAR_PAGE, "page": page,
            "typetri": "Asc", "tri": "ref_doc", "typeRecherche": "AND", "recherche": ""})
        r.raise_for_status()
        soup = BeautifulSoup(json.loads(r.text), "html.parser")
        lignes = 0
        for tr in soup.find_all("tr"):
            tds = tr.find_all("td")
            a = tr.find("a", href=re.compile(r"data/archive"))
            if len(tds) < 3 or not a:
                continue
            ref, titre, kind = (espaces(t.get_text()) for t in tds[:3])
            out.append((ref, titre, kind, urljoin(base, a["href"])))
            lignes += 1
        total = re.search(r"(\d+)\s*acte", soup.get_text())
        if not lignes or (total and len(out) >= int(total.group(1))):
            return out
        page += 1
        time.sleep(0.5)


_cache_od: dict[int, list[dict]] = {}


def _opendata(c, s) -> list[dict]:
    site = c.source["site"]
    if site not in _cache_od:
        try:
            r = s.get(ODS.format(OPENDATA[site]), timeout=(15, 180))
            r.raise_for_status()
            _cache_od[site] = r.json()
        except Exception as e:        # complément seulement
            log.warning("Données ouvertes indisponibles (%s)", e)
            _cache_od[site] = []
    return _cache_od[site]


def _date_od(texte: str | None) -> date | None:
    """« 09-avr-26 » → 2026-04-09."""
    m = re.match(r"(\d{1,2})-([a-zéû]+)\.?-(\d{2})", texte or "")
    if not m or (mois := MOIS.get(m.group(2)[:4].rstrip("."), MOIS.get(m.group(2)[:3]))) is None:
        return None
    return date(2000 + int(m.group(3)), mois, int(m.group(1)))


def _vote(r: dict) -> dict | None:
    v = {k: r.get(f"nombre_{k}") for k in ("pour", "contre", "abstention")}
    v |= {f"{k}_noms": r.get(f"{k}_noms") for k in ("contre", "abstention", "non_vote")}
    v["votants"] = r.get("nombre_votants")
    v = {k: val for k, val in v.items() if val not in (None, "")}
    return v or None


def deliberations(c, s, seance: SeanceSource) -> list[DelibSource]:
    actes = _resultats(c, s, seance.date)
    seance.documents = []
    for ref, titre, kind, url in actes:
        if (t := TYPES.get(kind.lower())) and t not in {d.type for d in seance.documents}:
            seance.documents.append(DocSource(t, url, titre))
    od = {}
    for r in _opendata(c, s):
        jour = _date_od(r.get("date_conseil") or r.get("date_seance"))
        if jour == seance.date and r.get("reference"):
            od[r["reference"].replace("DEL-", "")] = r
    out = []
    for ref, titre, kind, url in actes:
        if kind.lower() != "délibération":
            continue
        r = od.get(ref.replace("DEL-", ""), {})
        rang = r.get("ndeg_passage_cm") or r.get("ndeg_passage_odj")
        resultat = r.get("type_vote")
        rapporteur = r.get("nom_rapporteur")
        out.append(DelibSource(
            numero=ref, titre=titre, url=url,
            commission=r.get("libelle_domaine_de_competence"),
            rapporteur=re.sub(r"\s+-\s+.*$", "", rapporteur) if rapporteur else None,
            resultat=resultat, statut=statut_de(resultat) or "adoptee",
            date_publication=r.get("date_prefecture"), vote=_vote(r)))
        out[-1].ordre = float(rang) if isinstance(rang, (int, float)) else None
    out.sort(key=lambda d: (d.ordre is None, d.ordre or 0, d.numero))
    for i, d in enumerate(out, 1):
        d.ordre = i
    return out
