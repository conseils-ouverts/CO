"""Flux de traitement des séances, en trois niveaux de publication.

    python -m traitement niveau 1 2026-09-28            ordre du jour et vidéo (jour de la séance)
    python -m traitement niveau 2 2026-04-22            + délibérations et compte-rendu (J+2)
    python -m traitement niveau 3 2025-12-15            + procès-verbal (plusieurs mois après)
    python -m traitement tout 2025-12-15                = niveau 3
    python -m traitement niveau 3 2025-12-15 --depuis 3 … à partir de l'étape 3
    python -m traitement etape 4 2025-12-15             une seule étape (numéro ou nom), niveau 3
    python -m traitement etapes                         liste des étapes et de leur niveau
    python -m traitement etat 2025-12-15                niveau atteint, dernière exécution des étapes
    python -m traitement reindexer                      index de recherche de toutes les séances

Consultation :
    python -m traitement seances --annee 2025           séances listées par Agora
    python -m traitement chapitres 2025-12-15           chapitres de la vidéo
    python -m traitement moments 2025-12-15             moments crousti
    python -m traitement moments-cles 2025-12-15        moments clés (décisions à impact)
    python -m traitement resume 2025-12-15              résumé de la séance
"""

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path

from . import flux
from .etapes import etape_06_chapitrage as chapitrage
from .etapes import etape_07_moments as moments
from .etapes import etape_08_moments_cles as moments_cles
from .etapes import etape_09_indexation as indexation
from .etapes import etape_10_resume as resume
from .outils import collectivites, db, reseau
from .outils.config import INSTANCES, ROOT, Settings
from .sources import agora

log = logging.getLogger("traitement")


def parse_day(text: str) -> date:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"date invalide : {text} (attendu AAAA-MM-JJ)")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees",
                        help="dossier de données (défaut : donnees/ à la racine du dépôt)")
    parser.add_argument("-c", "--collectivite", default=collectivites.DEFAUT,
                        help="collectivité (slug de traitement/collectivites.toml, défaut : metropole-lyon)")
    parser.add_argument("--cookies", type=Path, help="cookies YouTube au format Netscape")
    parser.add_argument("--tesseract", help="chemin de tesseract, si absent du PATH")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="commande", required=True)

    sub.add_parser("etapes", help="liste les étapes du flux")
    sub.add_parser("reindexer", help="refait l'index de recherche de toutes les séances (étape 9)")

    def seance_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("date", type=parse_day, help="date de la séance (AAAA-MM-JJ)")
        p.add_argument("--instance", choices=INSTANCES, default="conseil")

    def options_etapes(p: argparse.ArgumentParser) -> None:
        g = p.add_argument_group("options des étapes")
        g.add_argument("--sans-video", action="store_true",
                       help="1 · sources : ne télécharge pas la vidéo (métadonnées et sous-titres seulement)")
        g.add_argument("--video", action="append", metavar="ID",
                       help="1 · sources : identifiant YouTube à utiliser (répétable) au lieu de la recherche")
        g.add_argument("--force", action="store_true", help="1 · sources : retélécharge les fichiers présents ; "
                       "2, 3 : retélécharge les PDF supprimés après traitement pour les relire")
        g.add_argument("--transcrire", action="store_true",
                       help="4 · transcription : transcrit la vidéo avec Whisper si elle n'a pas de "
                            "sous-titres YouTube (long : ≈ 1 h 20 par séance sur le serveur)")
        g.add_argument("--sans-presse", action="store_true",
                       help="8 · moments clés : sans recherche de presse (axes budget et symbolique seuls)")
        g.add_argument("--fichier", type=Path, help="5 · classement : CSV à importer "
                                                     "(défaut : classements/<instance>_<date>.csv)")
        g.add_argument("--source", default="manuel", help="5 · classement : origine enregistrée en base")
        g.add_argument("--garder-pdf", action="store_true",
                       help="11 · nettoyage : garde les PDF lus (mise au point d'une lecture de PDF)")

    def portee(p: argparse.ArgumentParser) -> None:
        p.add_argument("--depuis", default="1", metavar="ETAPE", help="première étape (numéro ou nom)")
        p.add_argument("--jusqua", default=None, metavar="ETAPE", help="dernière étape (numéro ou nom)")

    p = sub.add_parser("niveau", help="exécute le flux à un niveau de publication (1, 2 ou 3)")
    p.add_argument("niveau", type=int, choices=(1, 2, 3))
    seance_args(p)
    portee(p)
    options_etapes(p)

    p = sub.add_parser("tout", help="exécute le flux complet (niveau 3) pour une séance")
    seance_args(p)
    portee(p)
    options_etapes(p)

    p = sub.add_parser("etape", help="exécute une seule étape pour une séance")
    p.add_argument("etape", help="numéro ou nom de l'étape (voir « etapes »)")
    seance_args(p)
    p.add_argument("--niveau", type=int, choices=(1, 2, 3), default=3, help="niveau de publication (défaut : 3)")
    options_etapes(p)

    seance_args(sub.add_parser("etat", help="dernière exécution de chaque étape pour une séance"))

    p = sub.add_parser("seances", help="liste les séances connues d'Agora")
    p.add_argument("--annee", type=int)
    p.add_argument("--instance", choices=INSTANCES)

    p = sub.add_parser("chapitres", help="affiche les chapitres de la vidéo d'une séance")
    seance_args(p)
    p.add_argument("--par", choices=("ordre", "thematique", "orateur"), default="ordre",
                   help="découpage : ordre de la séance (défaut), thématique ou orateur")
    p.add_argument("--sans-votes", action="store_true", help="n'ajoute pas l'instant des votes")
    p.add_argument("--youtube", action="store_true",
                   help="respecte les règles des chapitres YouTube (au moins 10 s chacun)")

    seance_args(sub.add_parser("moments", help="affiche les moments crousti d'une séance"))
    seance_args(sub.add_parser("moments-cles", help="affiche les moments clés (décisions à impact) d'une séance"))
    seance_args(sub.add_parser("resume", help="affiche le résumé d'une séance"))

    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    settings = Settings(data_dir=args.donnees.resolve(), cookies=args.cookies, tesseract=args.tesseract)

    if args.commande == "etapes":
        for n, label in flux.NIVEAUX.items():
            print(f"Niveau {n} : {label}")
        print()
        for e in flux.liste_etapes():
            print(f"{e.numero:>2}  {e.nom:<16} dès le niveau {e.niveau}  {e.titre}")
        return 0

    if args.commande == "reindexer":
        conn = db.connect(settings.db_path)
        try:
            print(indexation.reindexer_tout(conn))
        finally:
            conn.close()
        return 0

    if args.commande == "seances":
        for r in agora.fetch_index(reseau.session()):
            if (args.annee and r.date.year != args.annee) or (args.instance and r.instance != args.instance):
                continue
            docs = ", ".join(n for n, url in (("PV", r.url_pv), ("CR", r.url_cr)) if url)
            print(f"{r.date}  {r.titre:<45} {docs}")
        return 0

    options, niveau = {}, 3
    if args.commande in ("niveau", "tout", "etape"):
        options = {"sans_video": args.sans_video, "video_ids": args.video, "force": args.force,
                   "transcrire": args.transcrire, "fichier_classement": args.fichier,
                   "source_classement": args.source, "sans_presse": args.sans_presse,
                   "garder_pdf": args.garder_pdf}
        niveau = args.niveau if args.commande in ("niveau", "etape") else 3
    ctx = flux.Contexte(settings, args.instance, args.date, options, niveau=niveau,
                        collectivite=collectivites.par_slug(args.collectivite))
    try:
        if args.commande in ("niveau", "tout"):
            etapes = flux.liste_etapes()
            first = flux.trouver(args.depuis).numero
            last = flux.trouver(args.jusqua).numero if args.jusqua else etapes[-1].numero
            ok = flux.executer(ctx, [e for e in etapes if first <= e.numero <= last])
            return 0 if ok else 1
        if args.commande == "etape":
            return 0 if flux.executer(ctx, [flux.trouver(args.etape)]) else 1
        if args.commande == "etat":
            print(flux.etat(ctx))
            return 0
        seance_id = ctx.seance_id()
        if args.commande == "chapitres":
            print(chapitrage.render(ctx.conn, seance_id, args.par, votes=not args.sans_votes, youtube=args.youtube))
        elif args.commande == "moments-cles":
            print(moments_cles.render(ctx.conn, seance_id))
        elif args.commande == "resume":
            print(resume.render(ctx.conn, seance_id))
        else:
            print(moments.render(ctx.conn, seance_id))
        return 0
    except (ValueError, flux.EtapeIgnoree) as e:
        parser.error(str(e))
    finally:
        ctx.close()


if __name__ == "__main__":
    sys.exit(main())
