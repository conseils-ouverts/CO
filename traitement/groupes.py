"""Mandats, groupes politiques et appartenance datée des élus, depuis groupes.json des archives.

    python -m traitement.groupes donnees/archives/debats-metropole/donnees/groupes.json

Le fichier (archives « Débats Métropole », état au 5 octobre 2026) donne, pour les mandats
2020-2026 et 2026-2032, chaque groupe (majorité ou opposition, orientation, présidence) et
chacun de ses membres avec ses dates d'entrée et de sortie et la source de chaque fait.
Tables remplies : mandat, groupe_politique, appartenance, elu_variante (autres noms des élus)
et groupe_correspondance qui relie les noms de groupe écrits dans les PV (table groupe) au
référentiel ; l'étape 3 y ajoute ensuite les noms de groupe des nouvelles séances. Relancer
l'import remplace ces tables ; les élus sont rapprochés de ceux des PV (nom, prénom ou autre
nom), ou créés.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

from .outils import db
from .outils.config import BASE, ROOT
from .outils.elus import elu_id
from .outils.textes import cle

log = logging.getLogger("traitement.groupes")

VIDES = {"de", "la", "le", "les", "et", "des", "du", "l", "d", "a", "pour", "en"}
# Autres noms que groupes.json ne donne pas (variantes_orthographe), relevés dans les PV.
VARIANTES_PV = {("Batal", "Abdel"): ["Abdesselam Batal"]}


def _variante(texte: str, prenom: str) -> tuple[str, str]:
    """« Vinciane Brunel » → ("Brunel", "Vinciane") ; le prénom connu sert à couper le texte."""
    if prenom and texte.startswith(prenom + " "):
        return texte[len(prenom) + 1:], prenom
    premier, _, reste = texte.partition(" ")
    return (reste, premier) if reste else (texte, prenom)


def membre_id(conn, e: dict) -> int:
    """Fiche de l'élu sous son nom ou l'un de ses autres noms (fiche venue des PV, souvent), créée
    à défaut ; ses autres noms sont notés dans elu_variante."""
    prenom = e.get("prenom", "")
    noms = [(e["nom"], prenom)] + [_variante(v, prenom) for v in
                                   [*e.get("variantes_orthographe", []), *VARIANTES_PV.get((e["nom"], prenom), [])]]
    eid = next((i for nom, p in noms if (i := elu_id(conn, nom, p, creer=False))), None) or elu_id(conn, e["nom"], prenom)
    conn.executemany("INSERT OR IGNORE INTO elu_variante (elu_id, nom, prenom) VALUES (?, ?, ?)",
                     [(eid, nom, p) for nom, p in noms[1:]])
    return eid


def _mots(nom: str) -> set[str]:
    # « Socialistes » / « Socialiste », « Élus » / « Elus », « citoyen·nes » / « Citoyen.nes »
    return {m.rstrip("s") for m in cle(nom).split() if m not in VIDES}


def ressemblance(a: str, b: str) -> float:
    x, y = _mots(a), _mots(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def importer(conn, data: dict) -> dict[str, int]:
    n = {"mandats": 0, "groupes": 0, "appartenances": 0, "elus_crees": 0, "correspondances": 0}
    # Référentiel de la Métropole de Lyon (id 1) : les autres collectivités ne sont pas touchées.
    conn.executescript("""
        DELETE FROM groupe_correspondance WHERE groupe_id IN (SELECT id FROM groupe WHERE collectivite_id = 1);
        DELETE FROM appartenance WHERE groupe_politique_id IN (SELECT gp.id FROM groupe_politique gp
                                   JOIN mandat m ON m.id = gp.mandat_id WHERE m.collectivite_id = 1);
        DELETE FROM elu_variante WHERE collectivite_id = 1;
        DELETE FROM groupe_politique WHERE mandat_id IN (SELECT id FROM mandat WHERE collectivite_id = 1);
        DELETE FROM mandat WHERE collectivite_id = 1;""")
    avant = conn.execute("SELECT count(*) FROM elu").fetchone()[0]
    noms: dict[int, list[str]] = {}         # groupe du référentiel → noms successifs
    for m in data["mandats"]:
        p = m.get("president_metropole") or {}
        mandat = conn.execute("INSERT INTO mandat (periode, installation, fin, president, parti_president, majorite) "
                              "VALUES (?, ?, ?, ?, ?, ?)", (m["periode"], m["installation"], m.get("fin"),
                                                            p.get("nom"), p.get("parti"), m.get("majorite"))).lastrowid
        n["mandats"] += 1
        for g in m["groupes"]:
            gid = conn.execute("INSERT INTO groupe_politique (mandat_id, nom, orientation, famille_politique, majorite, "
                               "statut, president) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (mandat, g["nom"], g.get("orientation"), g.get("famille_politique"),
                                None if g.get("majorite") is None else int(g["majorite"]), g.get("statut"),
                                g.get("president"))).lastrowid
            n["groupes"] += 1
            noms[gid] = [g["nom"], *(x["nom"] for x in g.get("noms_successifs", []))]
            for e in g["membres"]:
                precision = "; ".join(f"{k.split('_')[0]} : {e[k]}" for k in ("de_precision", "a_precision") if e.get(k))
                conn.execute("INSERT INTO appartenance (groupe_politique_id, elu_id, de, a, precision, circonscription, "
                             "note, sources) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (gid, membre_id(conn, e), e.get("de"), e.get("a"),
                              precision or None, e.get("circonscription"), e.get("note"),
                              json.dumps(e.get("sources", []), ensure_ascii=False)))
                n["appartenances"] += 1
    n["elus_crees"] = conn.execute("SELECT count(*) FROM elu").fetchone()[0] - avant
    n["correspondances"] = correspondances(conn, noms)
    return n


def correspondances(conn, noms: dict[int, list[str]] | None = None, groupes: list[int] | None = None) -> int:
    """Chaque nom de groupe des PV → groupe du référentiel le plus ressemblant (sous l'un de ses
    noms successifs), dans chaque mandat où ce nom apparaît (d'après la date des séances).

    `noms` : noms successifs de chaque groupe du référentiel (groupes.json) ; à défaut (étape 3,
    pour les groupes d'une nouvelle séance), son nom et ceux des groupes des PV déjà rattachés.
    `groupes` : groupes des PV à rapprocher (défaut : tous)."""
    if noms is None:
        noms = {r[0]: [r[1]] for r in conn.execute("SELECT gp.id, gp.nom FROM groupe_politique gp JOIN mandat m ON m.id = gp.mandat_id WHERE m.collectivite_id = 1")}
        for gp, nom in conn.execute("SELECT c.groupe_politique_id, g.nom FROM groupe_correspondance c "
                                    "JOIN groupe g ON g.id = c.groupe_id"):
            noms[gp].append(nom)
    mandats = conn.execute("SELECT id, installation, coalesce(fin, '9999') AS fin FROM mandat "
                           "WHERE collectivite_id = 1").fetchall()
    n = 0
    for g in conn.execute("SELECT id, nom FROM groupe WHERE collectivite_id = 1").fetchall():
        if groupes is not None and g["id"] not in groupes:
            continue
        dates = [r[0] for r in conn.execute("""
            SELECT DISTINCT s.date FROM seance s JOIN scrutin sc ON sc.seance_id = s.id
            JOIN scrutin_groupe sg ON sg.scrutin_id = sc.id WHERE sg.groupe_id = ?
            UNION SELECT DISTINCT s.date FROM seance s JOIN presence p ON p.seance_id = s.id WHERE p.groupe_id = ?""",
                                                 (g["id"], g["id"]))]
        for m in mandats:
            if dates and not any(m["installation"] <= d < m["fin"] for d in dates):
                continue
            candidats = conn.execute("SELECT id, nom FROM groupe_politique WHERE mandat_id = ?", (m["id"],)).fetchall()
            def score(c) -> float:
                return max(ressemblance(g["nom"], nom) for nom in noms.get(c["id"], [c["nom"]]))
            meilleur = max(candidats, key=score, default=None)
            if meilleur and score(meilleur) >= 0.4:
                conn.execute("INSERT OR IGNORE INTO groupe_correspondance VALUES (?, ?)", (g["id"], meilleur["id"]))
                n += 1
            elif dates:
                log.warning("Groupe du PV sans correspondance (%s) : %s", m["installation"][:4], g["nom"])
    return n


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.groupes", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fichier", type=Path)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    conn = db.connect(args.donnees / BASE)
    with conn:
        n = importer(conn, json.loads(args.fichier.read_text()))
    log.info("%s", ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in n.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
