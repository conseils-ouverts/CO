"""Remise en cohérence des élus et des groupes déjà en base.

    python -m traitement.harmonisation                 ce qui serait fait, sans rien changer
    python -m traitement.harmonisation --appliquer

Corrige ce que des erreurs de lecture, corrigées depuis, ont laissé en base, et que relancer
le flux ne corrige pas seul (il complète sans effacer) :
- fiches d'élus invalides : fonction prise pour un prénom (« le Président Bernard », rapporteurs
  des délibérations d'avant 2023), deux élus collés (« Longueval, M V. Lungenstrass », point
  oublié dans une liste d'appel), changement de mandataire (« Monot puis Mme V. Brunel ») ; leurs
  mentions sont retirées et la fiche supprimée ;
- fiches en double d'un même élu, sous un autre nom (« Brunel Vieira » devenue « Brunel »,
  d'après elu_variante) : fusionnées, l'autre nom devient une variante ;
- groupes des PV en double (« Synergies‐Métropole » / « Synergies-Métropole ») : fusionnés.

À lancer après l'import du référentiel des groupes (python -m traitement.groupes), qui donne
les autres noms des élus, puis relancer le flux des séances (niveau 3 --depuis 2 --force, qui
retélécharge les PDF supprimés une fois lus) pour
rattacher aux bons élus ce qui l'était aux fiches supprimées. Sans effet une fois les données
en ordre.
"""

import argparse
import logging
import re
import sqlite3
import sys
from pathlib import Path

from .outils import db
from .outils.config import BASE, ROOT
from .outils.elus import meme_groupe
from .outils.textes import cle
from .sources.pv.debats import FONCTION

log = logging.getLogger("traitement.harmonisation")

INVALIDE = re.compile(rf"^(?:{FONCTION})\b|,|\s+puis\s+")


def _references(conn: sqlite3.Connection, table: str) -> list[tuple[str, str, bool]]:
    """(table, colonne, obligatoire) des colonnes qui désignent une ligne de `table`."""
    out = []
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        notnull = {c["name"]: c["notnull"] for c in conn.execute(f"PRAGMA table_info({t})")}
        out += [(t, fk["from"], bool(notnull[fk["from"]])) for fk in conn.execute(f"PRAGMA foreign_key_list({t})")
                if fk["table"] == table]
    return out


def _poids(conn: sqlite3.Connection, table: str, ident: int) -> int:
    return sum(conn.execute(f"SELECT count(*) FROM {t} WHERE {c} = ?", (ident,)).fetchone()[0]
               for t, c, _ in _references(conn, table))


def fusionner(conn: sqlite3.Connection, table: str, garder: int, absorber: int) -> None:
    """Reporte sur `garder` tout ce qui désigne `absorber`, puis supprime `absorber`. Une ligne
    qui ferait doublon (même élu présent deux fois à une séance) est abandonnée."""
    for t, c, _ in _references(conn, table):
        conn.execute(f"UPDATE OR IGNORE {t} SET {c} = ? WHERE {c} = ?", (garder, absorber))
        conn.execute(f"DELETE FROM {t} WHERE {c} = ?", (absorber,))
    conn.execute(f"DELETE FROM {table} WHERE id = ?", (absorber,))


def fiches_invalides(conn: sqlite3.Connection, appliquer: bool) -> int:
    fiches = [r for r in conn.execute("SELECT id, nom, prenom FROM elu WHERE collectivite_id = 1").fetchall()
              if INVALIDE.search(r["nom"]) or r["prenom"] in ("le", "la")]
    for r in fiches:
        log.info("Fiche invalide supprimée : %s %s (#%d, %d mentions)", r["prenom"], r["nom"], r["id"],
                 _poids(conn, "elu", r["id"]))
        if appliquer:
            for t, c, obligatoire in _references(conn, "elu"):
                conn.execute(f"DELETE FROM {t} WHERE {c} = ?" if obligatoire else f"UPDATE {t} SET {c} = NULL WHERE {c} = ?",
                             (r["id"],))
            conn.execute("DELETE FROM elu WHERE id = ?", (r["id"],))
    return len(fiches)


def doublons_elus(conn: sqlite3.Connection, appliquer: bool) -> int:
    """Fiches dont le nom est une variante connue d'un autre élu (même prénom, ou initiale)."""
    n = 0
    elus = {r["id"]: r for r in conn.execute("SELECT * FROM elu WHERE collectivite_id = 1").fetchall()}
    absorbee_par: dict[int, int] = {}

    def actuelle(eid: int) -> int:
        while eid in absorbee_par:
            eid = absorbee_par[eid]
        return eid

    for v in conn.execute("SELECT * FROM elu_variante WHERE collectivite_id = 1").fetchall():
        eid = actuelle(v["elu_id"])
        if eid not in elus:
            continue
        for autre in [e for e in elus.values() if e["id"] != eid and cle(e["nom"]) == cle(v["nom"])]:
            prenom = cle(v["prenom"] or elus[eid]["prenom"])
            if autre["prenom"] and prenom and cle(autre["prenom"]).split()[0] != prenom.split()[0]:
                continue
            if not autre["prenom"] and autre["initiale"] and prenom[:1] != cle(autre["initiale"]):
                continue
            a, b = eid, autre["id"]
            garder, absorber = (a, b) if _poids(conn, "elu", a) >= _poids(conn, "elu", b) else (b, a)
            log.info("Même élu : %s %s (#%d) absorbée par %s %s (#%d)", elus[absorber]["prenom"], elus[absorber]["nom"],
                     absorber, elus[garder]["prenom"], elus[garder]["nom"], garder)
            if appliquer:
                g, x = elus[garder], elus[absorber]
                conn.execute("UPDATE elu SET prenom = ?, civilite = COALESCE(civilite, ?), initiale = COALESCE(initiale, ?) "
                             "WHERE id = ?", (g["prenom"] or x["prenom"], x["civilite"], x["initiale"], garder))
                fusionner(conn, "elu", garder, absorber)
                conn.execute("INSERT OR IGNORE INTO elu_variante (elu_id, nom, prenom) VALUES (?, ?, ?)",
                             (garder, x["nom"], x["prenom"] or g["prenom"]))
            del elus[absorber]
            absorbee_par[absorber] = eid = garder
            n += 1
    return n


def doublons_groupes(conn: sqlite3.Connection, appliquer: bool) -> int:
    n = 0
    groupes = conn.execute("SELECT id, nom FROM groupe WHERE collectivite_id = 1 ORDER BY id").fetchall()
    absorbes: set[int] = set()
    for i, a in enumerate(groupes):
        for b in groupes[i + 1:]:
            if a["id"] in absorbes or b["id"] in absorbes or not meme_groupe(a["nom"], b["nom"]):
                continue
            # Le nom complet plutôt que le nom coupé, puis le plus employé.
            garder, absorber = sorted((a, b), key=lambda g: (len(cle(g["nom"])), _poids(conn, "groupe", g["id"])),
                                      reverse=True)
            log.info("Même groupe : « %s » (#%d) absorbé par « %s » (#%d)", absorber["nom"], absorber["id"],
                     garder["nom"], garder["id"])
            if appliquer:
                fusionner(conn, "groupe", garder["id"], absorber["id"])
            absorbes.add(absorber["id"])
            n += 1
    return n


def harmoniser(conn: sqlite3.Connection, appliquer: bool) -> dict[str, int]:
    with conn:
        n = {"fiches invalides": fiches_invalides(conn, appliquer), "élus en double": doublons_elus(conn, appliquer),
             "groupes en double": doublons_groupes(conn, appliquer)}
        if appliquer:
            db.calculer_divisions(conn)
    return n


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.harmonisation", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("--appliquer", action="store_true", help="modifie la base (sinon : simulation)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    conn = db.connect(args.donnees / BASE)
    n = harmoniser(conn, args.appliquer)
    log.info("%s%s", ", ".join(f"{v} {k}" for k, v in n.items()), "" if args.appliquer else " (simulation)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
