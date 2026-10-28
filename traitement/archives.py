"""Import des archives 2020-2026 (dossier « Débats Métropole - sources ») dans la plateforme.

    python -m traitement.archives preparer DOSSIER          transcriptions → cache de l'étape 4
    python -m traitement.archives traiter [DATE …]          flux niveau 3 de chaque séance, sans vidéo
    python -m traitement.archives bilan                     état de chaque séance des archives

Le dossier fournit, pour chaque séance du Conseil depuis avril 2020, les vidéos YouTube qui la
couvrent (donnees/proces-verbaux.json) et leur transcription Whisper (large-v3-turbo, sans nom
d'orateur). `preparer` range ces transcriptions dans donnees/seances/conseil/<date>/video/
sous la forme du cache Whisper de l'étape 4 (<id>.whisper-large-v3-turbo.json) et note dans
donnees/archives.json les vidéos de chaque séance (dans l'ordre des parties) et les adresses de
sa page et de son PV sur Agora, utilisées si l'index d'Agora omet la séance.

Les segments des archives n'ont pas l'horodatage de chaque mot : il est réparti dans le
segment au prorata de la longueur des mots (segments de 3 à 6 s, donc à quelques secondes près).

`traiter` lance ensuite le flux (niveau 3) séance par séance, avec ces vidéos lues depuis
YouTube (pas de copie locale) ; une séance en erreur n'arrête pas les suivantes. Les séances
déjà traitées en production sont laissées telles quelles (option --toutes pour les reprendre).
Les commissions générales (sans PV ni délibérations) ne sont pas importées.
"""

import argparse
import json
import logging
import sys
import time
from datetime import date
from pathlib import Path

from . import flux
from .outils.config import ROOT, Settings

log = logging.getLogger("traitement.archives")

MODELE = "large-v3-turbo"
DEJA_EN_PRODUCTION = {"2025-12-15", "2026-03-26", "2026-04-22", "2026-06-22", "2026-09-28"}


def _mots(debut: float, fin: float, texte: str) -> list[list]:
    """Horodatage approché de chaque mot : la durée du segment répartie selon leur longueur."""
    mots = texte.split()
    total = sum(len(m) + 1 for m in mots) or 1
    out, t = [], debut
    for m in mots:
        d = (fin - debut) * (len(m) + 1) / total
        out.append([round(t, 2), round(t + d, 2), m])
        t += d
    return out


def preparer(dossier: Path, settings: Settings) -> dict[str, dict]:
    inventaire = json.loads((dossier / "donnees" / "proces-verbaux.json").read_text())
    seances: dict[str, list[str]] = {}
    for s in inventaire["seances"]:
        if s["instance"] != "Conseil":
            log.info("%s : %s ignorée (pas de PV ni de délibérations)", s["date"], s["instance"])
            continue
        ids = []
        video_dir = settings.seance_dir("conseil", date.fromisoformat(s["date"])) / "video"
        for v in s["videos"]:
            ids.append(v["id"])
            cache = video_dir / f"{v['id']}.whisper-{MODELE}.json"
            if cache.exists():
                continue
            segments = json.loads((dossier / "seances" / v["dossier"] / "segments.json").read_text())
            video_dir.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"modele": MODELE, "langue": "fr", "source": "archives Débats Métropole",
                                         "segments": [{"debut": round(g["start"], 2), "fin": round(g["end"], 2),
                                                       "texte": g["text"].strip(),
                                                       "mots": _mots(g["start"], g["end"], g["text"])}
                                                      for g in segments]}, ensure_ascii=False))
        seances[s["date"]] = {"videos": ids, "url_agora": s.get("page_seance_agora"), "url_pv": s.get("url_pdf")}
    (settings.data_dir / "archives.json").write_text(json.dumps(seances, indent=1))
    log.info("%d séances préparées (%d vidéos)", len(seances), sum(len(s["videos"]) for s in seances.values()))
    return seances


def traiter(settings: Settings, dates: list[str], toutes: bool) -> int:
    seances = json.loads((settings.data_dir / "archives.json").read_text())
    dates = dates or sorted(seances)
    echecs = []
    for d in dates:
        if d in DEJA_EN_PRODUCTION and not toutes:
            log.info("%s : déjà en production, laissée telle quelle", d)
            continue
        s = seances[d]
        log.info("===== Séance du %s (%d vidéo(s)) =====", d, len(s["videos"]))
        t0 = time.monotonic()
        ctx = flux.Contexte(settings, "conseil", date.fromisoformat(d),
                            {"sans_video": True, "video_ids": s["videos"], "url_agora": s["url_agora"],
                             "url_pv": s["url_pv"]}, niveau=3)
        try:
            ok = flux.executer(ctx, flux.liste_etapes())
        except Exception:
            log.exception("%s : erreur inattendue", d)
            ok = False
        finally:
            ctx.close()
        log.info("%s : %s en %.0f min", d, "terminée" if ok else "EN ERREUR", (time.monotonic() - t0) / 60)
        if not ok:
            echecs.append(d)
    if echecs:
        log.warning("Séances en erreur : %s", ", ".join(echecs))
    return 1 if echecs else 0


def bilan(settings: Settings) -> None:
    seances = json.loads((settings.data_dir / "archives.json").read_text())
    for d in sorted(seances):
        ctx = flux.Contexte(settings, "conseil", date.fromisoformat(d), {}, niveau=3)
        try:
            print(f"=== {d}\n{flux.etat(ctx)}\n")
        except ValueError as e:
            print(f"=== {d} : {e}\n")
        finally:
            ctx.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.archives", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("--cookies", type=Path, help="cookies YouTube au format Netscape")
    sub = parser.add_subparsers(dest="commande", required=True)
    p = sub.add_parser("preparer")
    p.add_argument("dossier", type=Path, help="dossier « Débats Métropole - sources » décompressé")
    p = sub.add_parser("traiter")
    p.add_argument("dates", nargs="*", help="séances à traiter (AAAA-MM-JJ) ; défaut : toutes")
    p.add_argument("--toutes", action="store_true", help="reprend aussi les séances déjà en production")
    sub.add_parser("bilan")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    settings = Settings(data_dir=args.donnees.resolve(), cookies=args.cookies)
    if args.commande == "preparer":
        preparer(args.dossier, settings)
        return 0
    if args.commande == "traiter":
        return traiter(settings, args.dates, args.toutes)
    bilan(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
