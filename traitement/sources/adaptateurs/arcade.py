"""Portail « Arcade » (leaa-citoyens.nantesmetropole.fr) : Ville de Nantes et Nantes Métropole.

API publique sans authentification (celle qu'appelle l'application JavaScript du portail) :
    public/api/entities/search/findBySpecification?viewName=…&filter=…
        filter « entityType.code = SEANCE,parameters.SEANCE_ASSEMBLY_LABEL in Conseil Municipal » : séances
        filter « parent.id = <id> » : enfants d'une entité
    arcade/api/entities/content/<contentId> : fichier (PDF), à demander avec Accept: application/pdf
        ou */* (un navigateur qui suit le lien reçoit une erreur 500 : le site renvoie donc à la
        page de la séance, page_seance)

Arborescence : SEANCE → REPORT (rapport : titre, rapporteur) et SEANCE_ANNEXE (procès-verbal, ordre
du jour, liste des délibérations examinées…) ; REPORT → DELIB (numéro dans la séance, résultat du
vote, PDF), COMMISSION, REPORT_ANNEXE. Les numéros de délibération (« 006 ») ne sont uniques que
dans la séance à la Ville (« 006 ») : le numéro retenu est alors « 2026-06-19-006 » ; ceux de la
Métropole (« 2026-104 ») sont gardés tels quels.
"""

import logging
import re
import time
from datetime import date
from urllib.parse import quote, urljoin

from ...outils.textes import espaces
from . import DelibSource, DocSource, SeanceSource, statut_de

log = logging.getLogger(__name__)
PAUSE_S = 0.3
ANNEXES = (("procès-verbal", "pv"), ("procès verbal", "pv"), ("ordre du jour", "ordre_du_jour"),
           ("compte-rendu", "compte_rendu"), ("liste des délibérations", "compte_rendu"))


def _chercher(c, s, filtre: str, taille: int = 200) -> list[dict]:
    base, vue = c.source["base"], c.source["vue"]
    out, page = [], 0
    while True:
        url = urljoin(base, f"public/api/entities/search/findBySpecification?viewName={vue}"
                            f"&filter={quote(filtre)}&size={taille}&page={page}&sort=executionDate,desc")
        r = s.get(url, timeout=(15, 120))
        r.raise_for_status()
        d = r.json()
        out += d.get("content", [])
        info = d.get("page", {})
        page += 1
        if page >= info.get("totalPages", 1):
            return out
        time.sleep(PAUSE_S)


def _params(e: dict) -> dict:
    return {p["propertyTypeCode"]: p.get("value") for p in e.get("parameters", [])}


def page_seance(c, entite: int) -> str:
    """Page de la séance sur le portail, qui liste ses délibérations et leurs fichiers : le lien à
    donner au public, car les PDF (arcade/api/entities/content/…) ne s'ouvrent pas d'un clic (le
    portail répond 500 quand le navigateur demande une page ; seul son script les affiche)."""
    return urljoin(c.source["base"], f"arcade/index.html#/portal/advancedListing/{c.source['vue']}/details/{entite}")


def _contenu(c, content_id: str | None) -> str | None:
    return urljoin(c.source["base"], f"arcade/api/entities/content/{content_id}") if content_id else None


def seances(c, s) -> list[SeanceSource]:
    filtre = f"entityType.code = SEANCE,parameters.SEANCE_ASSEMBLY_LABEL in {c.source['assemblee']}"
    out = []
    for e in _chercher(c, s, filtre):
        p = _params(e)
        debut = p.get("SEANCE_START_DATE") or ""
        if not re.match(r"\d{8}", debut):
            continue
        d = date(int(debut[:4]), int(debut[4:6]), int(debut[6:8]))
        video = (p.get("SEANCE_VIDEO_URL") or "").strip() or None
        out.append(SeanceSource(d, f"{p.get('SEANCE_ASSEMBLY_LABEL') or c.assemblee} du {d:%d/%m/%Y}",
                                url=page_seance(c, e["id"]),
                                video_url=video, extra={"entite": e["id"]}))
    return sorted(out, key=lambda x: x.date)


def deliberations(c, s, seance: SeanceSource) -> list[DelibSource]:
    enfants = _chercher(c, s, f"parent.id = {seance.extra['entite']}")
    docs = []
    for e in enfants:
        if e.get("entityTypeCode") == "SEANCE_ANNEXE" and e.get("contentId"):
            titre = espaces(e.get("name") or "")
            for motif, kind in ANNEXES:
                if motif in titre.lower() and kind not in {d.type for d in docs}:
                    docs.append(DocSource(kind, _contenu(c, e["contentId"]), titre))
    seance.documents = docs
    out = []
    rapports = [e for e in enfants if e.get("entityTypeCode") == "REPORT"]
    for rapport in rapports:
        p = _params(rapport)
        time.sleep(PAUSE_S)
        sous = _chercher(c, s, f"parent.id = {rapport['id']}")
        delib = next((e for e in sous if e.get("entityTypeCode") == "DELIB"), None)
        commission = next((espaces(_params(e).get("COMMISSION_TITLE") or e.get("name") or "")
                           for e in sous if e.get("entityTypeCode") == "COMMISSION"), None)
        if commission:
            commission = re.sub(r"^\d+\s*-\s*", "", commission)
            if commission.lower().startswith("pas de commission"):
                commission = None
        if delib is None:
            continue    # rapport sans délibération (information, pas encore publiée)
        dp = _params(delib)
        num = (dp.get("DELIB_NUMBER") or "").strip()
        if not num:
            continue
        resultat = espaces(dp.get("DELIB_RESULT_VOTE") or "") or None
        rapporteur = espaces(p.get("REPORT_RAPPORTEUR") or "") or None
        out.append(DelibSource(
            numero=num if re.match(r"^\d{4}-\d+$", num) else f"{seance.date.isoformat()}-{num.zfill(3)}",
            titre=espaces(dp.get("DELIB_TITLE") or rapport.get("name") or ""),
            url=_contenu(c, delib.get("contentId")), commission=commission or None,
            rapporteur=rapporteur, resultat=resultat, statut=statut_de(resultat),
            date_publication=(dp.get("DELIB_LEGAL_RETURN") or "")[:8] and
            f"{dp['DELIB_LEGAL_RETURN'][:4]}-{dp['DELIB_LEGAL_RETURN'][4:6]}-{dp['DELIB_LEGAL_RETURN'][6:8]}",
            vote={"debut_video_s": int(dp["DELIB_VIDEO_START"])} if (dp.get("DELIB_VIDEO_START") or "").isdigit() else None,
        ))
    out.sort(key=lambda d: d.numero)
    for i, d in enumerate(out, 1):
        d.ordre = i
    seance.extra["youtube_ids"] = videos(c, s, seance.date)
    return out


MOIS = ("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre",
        "novembre", "decembre")
YOUTUBE = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")


def videos(c, s, jour: date) -> list[str]:
    """Vidéos YouTube de la séance (non répertoriées sur la chaîne) : celles qu'intègre l'article
    « L'essentiel du conseil … » du site de Nantes (une par jour de séance)."""
    sujet = c.source.get("essentiel")          # « conseil-municipal », « conseil-metropolitain »
    if not sujet:
        return []
    m, a = MOIS[jour.month - 1], jour.year
    jours = [str(jour.day)] + (["1er"] if jour.day == 1 else [])
    suffixes = [f"du-{j}-{m}-{a}" for j in jours] + [f"des-{jour.day}-et-{jour.day + 1}-{m}-{a}"]
    for suffixe in suffixes:
        url = f"https://metropole.nantes.fr/actualites/l-essentiel-du-{sujet}-{suffixe}"
        try:
            r = s.get(url, timeout=(15, 60))
        except Exception as e:
            log.warning("Article de la séance inaccessible (%s) : %s", e, url)
            continue
        time.sleep(PAUSE_S)
        if r.ok:
            ids = list(dict.fromkeys(YOUTUBE.findall(r.text)))
            log.info("Article de la séance : %s (%d vidéo(s))", url, len(ids))
            return ids
    return []
