"""Classement thématique provisoire, par lexique appris sur les classements faits à la main.

    python -m traitement.classement_auto evaluer            précision, une séance manuelle mise de côté à tour de rôle
    python -m traitement.classement_auto classer [DATE …]   écrit classements/lexique/conseil_<date>.csv

Pas de modèle de langue : un classifieur bayésien naïf sur les mots du titre de la délibération
et de sa commission (thème juste environ une fois sur deux, type d'acte quatre fois sur cinq), appris sur classements/conseil_<date>.csv (relus à la main) et sur les
descriptions de traitement/thematiques.toml. Quelques règles sur le titre priment pour le type
d'acte (désignation, vœu, compte rendu…). Le résultat est marqué « lexique-provisoire » en base
(étape 5) et n'écrase jamais un classement manuel : un fichier classements/conseil_<date>.csv
reste prioritaire. La justification donne les mots qui ont le plus pesé.
"""

import argparse
import csv
import logging
import math
import re
import sqlite3
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from .outils.config import BASE, ROOT
from .outils.textes import cle

log = logging.getLogger("traitement.classement_auto")

CLASSEMENTS = ROOT / "classements"
SORTIE = CLASSEMENTS / "lexique"
REFERENTIEL = ROOT / "traitement" / "thematiques.toml"
SOURCE = "lexique-provisoire"

VIDES = set("""a au aux avec ce ces dans de des du en et l la le les leur leurs n ne ou par pour
    sa se son sur un une d qu que qui y entre lyon metropole metropolitain metropolitaine
    approbation approuver adoption autorisation autoriser signer signature periode annee
    annees relatif relative individualisation partielle totale autorisation programme
    """.split())

# Règles prioritaires sur le type d'acte (titre normalisé).
TYPES_REGLES = [
    (re.compile(r"\bdesignation|\brepresentants?\b|\bcommission d appel d offres\b"), "designation"),
    (re.compile(r"^voeu|\bvoeu\b|\bmotion\b"), "voeu"),
    (re.compile(r"^compte rendu|\brapport annuel\b|\brapport d activite|\bcommunication\b"), "information"),
    (re.compile(r"\bavis\b"), "avis"),
    (re.compile(r"\bsubvention|\baide financiere|\bfonds de soutien"), "subvention"),
    (re.compile(r"\bbudget\b|\bfiscalite|\btaux d imposition|\btarif|\bdecision modificative|\bcompte administratif"
                r"|\bcompte financier"), "budget-fiscalite"),
    (re.compile(r"\bacquisition|\bcession|\bechange\b|\bvente\b|\bdeclassement|\bservitude"), "foncier"),
    (re.compile(r"\bconvention\b|\bpartenariat|\bprotocole"), "convention"),
    (re.compile(r"\bmarche\b|\bmarches\b|\bdelegation de service public|\bconcession|\baccord cadre"), "contrat"),
    (re.compile(r"\btravaux|\bamenagement|\brehabilitation|\brenovation|\bconstruction"), "travaux"),
    (re.compile(r"\bpersonnel\b|\btableau des effectifs|\bindemnite|\bemplois?\b|\bagents?\b"), "organisation-interne"),
    (re.compile(r"\bplan\b|\bschema\b|\bprogramme local|\bstrategie|\bcontrat de plan"), "plan-strategie"),
    (re.compile(r"\bquitus|\bremise gracieuse|\badmission en non valeur|\bregularisation|\breglement interieur"),
     "gestion-courante"),
]


def mots(texte: str) -> list[str]:
    return [m for m in cle(texte or "").split() if len(m) > 2 and m not in VIDES and not m.isdigit()]


class Bayes:
    def __init__(self) -> None:
        self.docs = Counter()
        self.freq: dict[str, Counter] = defaultdict(Counter)
        self.vocab: set[str] = set()

    def apprendre(self, classe: str, termes: list[str], poids: int = 1) -> None:
        self.docs[classe] += poids
        for t in termes:
            self.freq[classe][t] += poids
            self.vocab.add(t)

    def scores(self, termes: list[str]) -> list[tuple[float, str, list[str]]]:
        total_docs = sum(self.docs.values())
        v = len(self.vocab) + 1
        out = []
        for c in self.docs:
            n = sum(self.freq[c].values())
            contrib = {t: math.log((self.freq[c][t] + 1) / (n + v)) for t in termes if t in self.vocab}
            s = math.log(self.docs[c] / total_docs) + sum(contrib.values())
            fort = sorted((t for t in contrib if self.freq[c][t]), key=lambda t: -self.freq[c][t])[:4]
            out.append((s, c, fort))
        return sorted(out, reverse=True)


# Réglages évalués le 2026-10-27 (une séance relue mise de côté à tour de rôle, 374 délibérations) :
# thème juste 52 % avec la commission comptée 5 fois, 49 % sans ce poids ; ajouter le début du
# texte de la délibération fait baisser (32-43 % : son vocabulaire administratif noie le sujet),
# tout comme les plus proches voisins TF-IDF (43 %).
COMMISSION_POIDS = 5


def termes(titre: str, commission: str | None) -> list[str]:
    return mots(titre) * 2 + [f"commission:{m}" for m in mots(commission or "")] * COMMISSION_POIDS


def _commissions(conn: sqlite3.Connection) -> dict[str, str | None]:
    return dict(conn.execute("SELECT numero, commission FROM deliberation"))


def _manuels(exclure: str | None = None) -> list[tuple[str, dict]]:
    rows = []
    for path in sorted(CLASSEMENTS.glob("conseil_*.csv")):
        if exclure and exclure in path.name:
            continue
        with path.open(newline="") as f:
            rows += [(path.stem, r) for r in csv.DictReader(f)]
    return rows


def entrainer(conn: sqlite3.Connection, exclure: str | None = None) -> tuple[Bayes, Bayes]:
    commissions = _commissions(conn)
    themes, types = Bayes(), Bayes()
    referentiel = tomllib.loads(REFERENTIEL.read_text())
    for t in referentiel["thematique"]:
        themes.apprendre(t["slug"], mots(t["libelle"] + " " + t["description"]), poids=2)
    for _, r in _manuels(exclure):
        x = termes(r["titre"], commissions.get(r["numero"]))
        themes.apprendre(r["thematique_principale"], x)
        if r["type_acte"]:
            types.apprendre(r["type_acte"], x)
    return themes, types


def classer_une(themes: Bayes, types: Bayes, titre: str, commission: str | None) -> dict:
    x = termes(titre, commission)
    scores = themes.scores(x)
    principale, fort = scores[0][1], scores[0][2]
    # Secondaire : seulement si elle est presque aussi probable que la principale.
    secondaires = [c for s, c, _ in scores[1:2] if scores[0][0] - s < 1.0]
    norm = cle(titre)
    type_acte = next((t for rx, t in TYPES_REGLES if rx.search(norm)), None) or types.scores(x)[0][1]
    return {"type_acte": type_acte, "thematique_principale": principale,
            "thematiques_secondaires": ";".join(secondaires),
            "justification": f"{SOURCE} (mots : {', '.join(fort) or 'aucun'})"}


def evaluer(conn: sqlite3.Connection) -> None:
    commissions = _commissions(conn)
    total = bons_theme = bons_type = 0
    for path in sorted(CLASSEMENTS.glob("conseil_*.csv")):
        themes, types = entrainer(conn, exclure=path.name)
        with path.open(newline="") as f:
            rows = list(csv.DictReader(f))
        ok_th = ok_ty = 0
        for r in rows:
            c = classer_une(themes, types, r["titre"], commissions.get(r["numero"]))
            ok_th += c["thematique_principale"] == r["thematique_principale"]
            ok_ty += c["type_acte"] == r["type_acte"]
        print(f"{path.stem:<22} {len(rows):>4} délib.  thème {ok_th / len(rows):5.0%}  type {ok_ty / len(rows):5.0%}")
        total, bons_theme, bons_type = total + len(rows), bons_theme + ok_th, bons_type + ok_ty
    print(f"{'ensemble':<22} {total:>4} délib.  thème {bons_theme / total:5.0%}  type {bons_type / total:5.0%}")


def classer(conn: sqlite3.Connection, dates: list[str]) -> None:
    themes, types = entrainer(conn)
    commissions = _commissions(conn)
    if not dates:
        dates = [d for (d,) in conn.execute("SELECT date FROM seance WHERE instance = 'conseil' ORDER BY date")]
    SORTIE.mkdir(parents=True, exist_ok=True)
    for d in dates:
        if (CLASSEMENTS / f"conseil_{d}.csv").exists():
            log.info("%s : classement manuel présent, rien à faire", d)
            continue
        rows = conn.execute("SELECT d.numero, d.titre FROM deliberation d JOIN seance s "
                            "ON s.id = d.seance_id WHERE s.instance = 'conseil' AND s.date = ? ORDER BY d.numero",
                            (d,)).fetchall()
        if not rows:
            log.info("%s : aucune délibération en base", d)
            continue
        path = SORTIE / f"conseil_{d}.csv"
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, ["numero", "type_acte", "thematique_principale", "thematiques_secondaires",
                                   "justification", "titre"])
            w.writeheader()
            for numero, titre in rows:
                w.writerow({"numero": numero, **classer_une(themes, types, titre, commissions[numero]), "titre": titre})
        log.info("%s : %d délibérations → %s", d, len(rows), path.relative_to(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.classement_auto", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    sub = parser.add_subparsers(dest="commande", required=True)
    sub.add_parser("evaluer")
    sub.add_parser("classer").add_argument("dates", nargs="*")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    conn = sqlite3.connect(args.donnees / BASE)
    if args.commande == "evaluer":
        evaluer(conn)
    else:
        classer(conn, args.dates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
