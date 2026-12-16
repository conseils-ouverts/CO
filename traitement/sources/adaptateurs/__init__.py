"""Adaptateurs de sources : ce qui distingue une collectivité d'une autre dans le flux.

Chaque adaptateur (un module de ce paquet, nommé comme le champ `adaptateur` de
traitement/collectivites.toml) expose deux fonctions :

    seances(c, s) -> list[SeanceSource]
        séances du conseil publiées par la collectivité (toutes, la sélection se fait ensuite) ;
    deliberations(c, s, seance) -> list[DelibSource]
        délibérations de la séance, avec ce que la source en dit (titre, PDF, rapporteur, vote…).

`c` est la collectivité (outils/collectivites.Collectivite, réglages dans c.source), `s` une
session HTTP (outils/reseau.session). Le reste du flux (téléchargement, import, PV, vidéo,
classement, moments, résumé, index) est commun : étapes génériques de traitement/etapes/.

La Métropole de Lyon garde son flux d'origine (sources/agora.py, ordre du jour, PV d'Agora).
"""

import importlib
from dataclasses import asdict, dataclass, field
from datetime import date

ADAPTATEURS = ("webdelib", "arcade", "actes", "mel", "lille")


@dataclass
class DocSource:
    type: str                       # ordre_du_jour, pv, compte_rendu
    url: str
    titre: str


@dataclass
class DelibSource:
    numero: str                     # numéro officiel, unique dans la collectivité
    titre: str
    url: str | None = None          # PDF de la délibération
    ordre: int | None = None        # rang dans l'ordre du jour
    commission: str | None = None
    rapporteur: str | None = None
    resultat: str | None = None     # « Adoptée à l'unanimité », « Retiré de l'ordre du jour »…
    statut: str | None = None       # adoptee, rejetee, retiree
    date_publication: str | None = None
    vote: dict | None = None        # {pour, contre, abstention, contre_noms…} quand la source le donne
    annexes: list[str] = field(default_factory=list)


@dataclass
class SeanceSource:
    date: date
    titre: str
    url: str | None = None          # page de la séance chez la collectivité
    documents: list[DocSource] = field(default_factory=list)
    video_url: str | None = None    # vidéo officielle donnée par la source (YouTube…)
    extra: dict = field(default_factory=dict)   # ce dont l'adaptateur a besoin pour les délibérations

    def manifeste(self) -> dict:
        d = asdict(self)
        d["date"] = self.date.isoformat()
        return d


def module(nom: str):
    if nom not in ADAPTATEURS:
        raise ValueError(f"adaptateur inconnu « {nom} »")
    return importlib.import_module(f"{__name__}.{nom}")


def statut_de(resultat: str | None) -> str | None:
    """Statut normalisé d'après le libellé du résultat donné par la source."""
    if not resultat:
        return None
    r = resultat.lower()
    if "retir" in r:
        return "retiree"
    if "rejet" in r or "non adopt" in r:
        return "rejetee"
    if "adopt" in r or "unanim" in r or "approuv" in r:
        return "adoptee"
    return None
