"""Collectivités suivies (traitement/collectivites.toml) et collectivité en cours de traitement.

La collectivité en cours est une variable de contexte : les fonctions qui créent ou cherchent des
élus et des groupes (outils/elus.py) la lisent, sans qu'il faille la passer à chaque appel.
Par défaut : la Métropole de Lyon (id 1), pour que les commandes historiques ne changent pas.
"""

import sqlite3
import tomllib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

FICHIER = Path(__file__).resolve().parent.parent / "collectivites.toml"
DEFAUT = "metropole-lyon"


@dataclass(frozen=True)
class Collectivite:
    id: int
    slug: str
    nom: str
    nature: str
    ville: str
    assemblee: str
    president: str
    logo: str
    couleur: str
    adaptateur: str
    depuis: str
    enregistrement: bool = False
    youtube: dict = field(default_factory=dict)
    vodalys: str = ""                  # client Vodalys (vidéos des séances : sources/vodalys.py)
    source: dict = field(default_factory=dict)

    @property
    def historique(self) -> bool:
        """La Métropole de Lyon : flux d'origine (Agora), dossiers à l'ancien emplacement."""
        return self.slug == DEFAUT


def toutes() -> list[Collectivite]:
    data = tomllib.loads(FICHIER.read_text())
    return [Collectivite(**c) for c in data["collectivite"]]


def par_slug(slug: str) -> Collectivite:
    for c in toutes():
        if c.slug == slug:
            return c
    raise ValueError(f"collectivité inconnue « {slug} » (connues : {', '.join(c.slug for c in toutes())})")


def par_id(cid: int) -> Collectivite:
    return next(c for c in toutes() if c.id == cid)


_courante: ContextVar[int] = ContextVar("collectivite", default=1)


def courante() -> int:
    """Identifiant de la collectivité en cours de traitement."""
    return _courante.get()


@contextmanager
def dans(cid: int):
    """Le temps du bloc, `cid` est la collectivité en cours."""
    jeton = _courante.set(cid)
    try:
        yield
    finally:
        _courante.reset(jeton)


def definir(cid: int) -> None:
    _courante.set(cid)


def charger(conn: sqlite3.Connection) -> None:
    """Recopie le référentiel en base (table collectivite), par identifiant."""
    for c in toutes():
        conn.execute("""
            INSERT INTO collectivite (id, slug, nom, nature, ville, assemblee, president, logo, couleur, depuis)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET slug = excluded.slug, nom = excluded.nom, nature = excluded.nature,
                ville = excluded.ville, assemblee = excluded.assemblee, president = excluded.president,
                logo = excluded.logo, couleur = excluded.couleur, depuis = excluded.depuis""",
                     (c.id, c.slug, c.nom, c.nature, c.ville, c.assemblee, c.president, c.logo, c.couleur,
                      c.depuis))
