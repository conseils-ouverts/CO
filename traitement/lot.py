"""Traitement par lot des séances d'une ou plusieurs collectivités (autres que la Métropole de Lyon,
dont les séances se traitent une à une avec python -m traitement).

    python -m traitement.lot liste [-c SLUG …]              séances publiées à traiter
    python -m traitement.lot traiter [-c SLUG …] [--sans-presse] [--force] [--depuis-etape N] [--jusqua-etape N]

Pour chaque collectivité (toutes par défaut), chaque séance du conseil publiée depuis la date
`depuis` de traitement/collectivites.toml et jusqu'à aujourd'hui passe par le flux complet
(niveau 3). Le classement par modèle de langue (python -m traitement.classement_llm) se lance à
part, entre les étapes 4 et 5 ; puis l'étape 5 et les suivantes (traiter --depuis-etape 5).
Une séance en erreur n'arrête pas le lot : le bilan final la signale.

Les séances à venir sont suivies automatiquement (python -m traitement.suivi) ; ce module sert
au rattrapage et aux retraitements.
"""

import argparse
import logging
import sys
import time
from datetime import date
from pathlib import Path

from . import flux
from .outils import collectivites, reseau
from .outils.config import ROOT, Settings
from .sources import adaptateurs

log = logging.getLogger("traitement.lot")


def seances(c) -> list[date]:
    module = adaptateurs.module(c.adaptateur)
    aujourd_hui = date.today()
    return [r.date for r in module.seances(c, reseau.session())
            if c.depuis <= r.date.isoformat() and r.date <= aujourd_hui]


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.lot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("--cookies", type=Path)
    sub = parser.add_subparsers(dest="commande", required=True)
    for nom in ("liste", "traiter"):
        p = sub.add_parser(nom)
        p.add_argument("-c", "--collectivite", action="append", help="slug (répétable ; défaut : toutes sauf la Métropole de Lyon)")
        p.add_argument("--date", action="append", help="séance(s) précise(s), AAAA-MM-JJ")
        if nom == "traiter":
            p.add_argument("--sans-presse", action="store_true")
            p.add_argument("--force", action="store_true",
                           help="retélécharger et relire les documents, même ceux supprimés après traitement (étape 11)")
            p.add_argument("--depuis-etape", default="1")
            p.add_argument("--jusqua-etape", default=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    settings = Settings(data_dir=args.donnees.resolve(), cookies=args.cookies)
    choisies = ([collectivites.par_slug(s) for s in args.collectivite] if args.collectivite
                else [c for c in collectivites.toutes() if not c.historique])
    bilan, erreurs = [], []
    for c in choisies:
        try:
            jours = [date.fromisoformat(d) for d in args.date] if args.date else seances(c)
        except Exception as e:
            log.exception("%s : liste des séances illisible", c.nom)
            erreurs.append(f"{c.slug} : liste des séances ({e})")
            continue
        if args.commande == "liste":
            print(f"{c.slug:<20} {len(jours):>3} séance(s) : {', '.join(map(str, jours))}")
            continue
        etapes = flux.liste_etapes()
        first = flux.trouver(args.depuis_etape).numero
        last = flux.trouver(args.jusqua_etape).numero if args.jusqua_etape else etapes[-1].numero
        for jour in jours:
            t0 = time.monotonic()
            ctx = flux.Contexte(settings, "conseil", jour, {"sans_presse": args.sans_presse, "force": args.force}, niveau=3,
                                collectivite=c)
            try:
                ok = flux.executer(ctx, [e for e in etapes if first <= e.numero <= last])
            except Exception as e:      # ne devrait pas arriver : executer journalise ses erreurs
                log.exception("%s %s", c.slug, jour)
                ok = False
            finally:
                ctx.close()
            (bilan if ok else erreurs).append(f"{c.slug} {jour} ({time.monotonic() - t0:.0f} s)")
    if args.commande == "traiter":
        log.info("Bilan : %d séance(s) traitée(s), %d en erreur", len(bilan), len(erreurs))
        for e in erreurs:
            log.warning("  en erreur : %s", e)
    return 1 if erreurs else 0


if __name__ == "__main__":
    sys.exit(main())
