"""Maire ou président en fonction à une date (traitement/presidences.toml), et rattachement à sa
fiche d'élu des prises de parole du PV désignées par la seule fonction (« M. le Maire »).

    python -m traitement.presidences [-c SLUG …]     rattache les prises de parole déjà importées

L'étape 3 (lecture générique des PV) rattache d'elle-même les séances qu'elle lit.
"""

import argparse
import logging
import sqlite3
import sys
import tomllib
from functools import cache
from pathlib import Path

from .outils import collectivites, db
from .outils.config import ROOT, Settings
from .outils.elus import elu_id

log = logging.getLogger(__name__)
FICHIER = Path(__file__).with_name("presidences.toml")
# Fonction seule, telle que l'écrit pv_generique (« Maire », « Président », « Présidente ») : pas
# « Maire du 2e arrondissement », « Vice-Président » ni « Maire adjoint ».
FONCTIONS = ("Maire", "Président", "Présidente")


@cache
def _periodes() -> dict[str, list[dict]]:
    with open(FICHIER, "rb") as f:
        return {slug: sorted(p, key=lambda x: x["de"]) for slug, p in tomllib.load(f).items()}


def titulaire(slug: str, jour: str) -> dict | None:
    """Maire ou président de la collectivité au jour dit (AAAA-MM-JJ), d'après presidences.toml."""
    avant = [p for p in _periodes().get(slug, []) if p["de"] <= jour]
    return avant[-1] if avant else None


def president_id(conn: sqlite3.Connection, slug: str, jour: str) -> int | None:
    """Fiche d'élu du maire ou du président en fonction (créée s'il le faut), None si inconnu."""
    p = titulaire(slug, jour)
    if p is None:
        return None
    return elu_id(conn, p["nom"], p["prenom"], civilite=p["civilite"], jour=jour)


def rattacher(conn: sqlite3.Connection, c) -> int:
    """Rattache les prises de parole « M. le Maire » / « Mme la Présidente » sans fiche de la collectivité."""
    rows = conn.execute(f"""
        SELECT i.id, s.date FROM intervention i JOIN section x ON x.id = i.section_id
        JOIN seance s ON s.id = x.seance_id
        WHERE s.collectivite_id = ? AND i.type = 'parole' AND i.elu_id IS NULL
          AND i.fonction IN ({",".join("?" * len(FONCTIONS))})""", (c.id, *FONCTIONS)).fetchall()
    n = 0
    with collectivites.dans(c.id), conn:
        par_jour: dict[str, int | None] = {}
        for iid, jour in rows:
            if jour not in par_jour:
                par_jour[jour] = president_id(conn, c.slug, jour)
            if par_jour[jour]:
                conn.execute("UPDATE intervention SET elu_id = ? WHERE id = ?", (par_jour[jour], iid))
                n += 1
    return n


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.presidences", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("-c", "--collectivite", action="append", help="slug (répétable ; défaut : toutes)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    conn = db.connect(Settings(data_dir=args.donnees.resolve()).db_path)
    collectivites.charger(conn)
    for slug in args.collectivite or list(_periodes()):
        c = collectivites.par_slug(slug)
        log.info("%s : %d prise(s) de parole rattachée(s) au maire ou au président", c.nom, rattacher(conn, c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
