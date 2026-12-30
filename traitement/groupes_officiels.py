"""Mandats et groupes politiques officiels des collectivités autres que la Métropole de Lyon
(traitement/groupes_officiels.toml), chargés dans les tables mandat et groupe_politique.

    python -m traitement.groupes_officiels [-c SLUG …]     charge ou met à jour (défaut : toutes)

Un groupe déjà présent garde son identifiant ; un groupe retiré du fichier est supprimé. Les
résumés de séance (étape 10) se refont d'eux-mêmes quand la liste des groupes change.
"""

import argparse
import logging
import sqlite3
import sys
import tomllib
from functools import cache
from pathlib import Path

from . import presidences
from .outils import collectivites, db
from .outils.config import ROOT, Settings

log = logging.getLogger(__name__)
FICHIER = Path(__file__).with_name("groupes_officiels.toml")


@cache
def referentiel() -> dict[str, list[dict]]:
    with open(FICHIER, "rb") as f:
        return {slug: sorted(m, key=lambda x: x["installation"]) for slug, m in tomllib.load(f).items()}


def charger(conn: sqlite3.Connection, c) -> dict[str, int]:
    """Mandats et groupes de la collectivité `c` d'après le fichier ; renvoie les nombres écrits."""
    if c.id == 1:
        raise ValueError("la Métropole de Lyon a son propre référentiel (python -m traitement.groupes)")
    mandats = referentiel().get(c.slug, [])
    n = {"mandats": 0, "groupes": 0, "groupes_retires": 0}
    with conn:
        for i, m in enumerate(mandats):
            fin = mandats[i + 1]["installation"] if i + 1 < len(mandats) else None
            p = presidences.titulaire(c.slug, m["installation"])
            president = f"{p['prenom']} {p['nom']}" if p else None
            mid = conn.execute("""
                INSERT INTO mandat (collectivite_id, periode, installation, fin, president) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (collectivite_id, periode) DO UPDATE SET installation = excluded.installation,
                    fin = excluded.fin, president = excluded.president
                RETURNING id""", (c.id, m["periode"], m["installation"], fin, president)).fetchone()[0]
            n["mandats"] += 1
            existants = dict(conn.execute("SELECT nom, id FROM groupe_politique WHERE mandat_id = ?", (mid,)).fetchall())
            for nom in m["groupes"]:
                if nom not in existants:
                    conn.execute("INSERT INTO groupe_politique (mandat_id, nom) VALUES (?, ?)", (mid, nom))
                n["groupes"] += 1
            for nom, gid in existants.items():
                if nom not in m["groupes"]:
                    conn.execute("DELETE FROM groupe_politique WHERE id = ?", (gid,))
                    n["groupes_retires"] += 1
        periodes = [m["periode"] for m in mandats]
        conn.execute(f"DELETE FROM mandat WHERE collectivite_id = ? AND periode NOT IN ({','.join('?' * len(periodes))})",
                     (c.id, *periodes))
    return n


def sans_groupes(conn: sqlite3.Connection) -> list[str]:
    """Collectivités sans aucun groupe politique en base (à compléter dans le fichier)."""
    return [r[0] for r in conn.execute("""
        SELECT c.slug FROM collectivite c WHERE NOT EXISTS (
            SELECT 1 FROM groupe_politique gp JOIN mandat m ON m.id = gp.mandat_id WHERE m.collectivite_id = c.id)
        ORDER BY c.id""")]


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.groupes_officiels", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("-c", "--collectivite", action="append", help="slug (répétable ; défaut : toutes)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    conn = db.connect(Settings(data_dir=args.donnees.resolve()).db_path)
    collectivites.charger(conn)
    for slug in args.collectivite or list(referentiel()):
        c = collectivites.par_slug(slug)
        n = charger(conn, c)
        log.info("%s : %d mandat(s), %d groupe(s)%s", c.nom, n["mandats"], n["groupes"],
                 f", {n['groupes_retires']} retiré(s)" if n["groupes_retires"] else "")
    for slug in sans_groupes(conn):
        log.warning("%s : aucun groupe politique (à saisir dans %s)", slug, FICHIER.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
