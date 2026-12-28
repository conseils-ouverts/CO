"""Étape 11 — Nettoyage : les PDF de la séance supprimés une fois lus.

Le site renvoie au document sur le site de la collectivité (document.url_source) ; le texte,
l'empreinte (sha256), la taille et le nombre de pages restent en base. Un PDF n'est supprimé
que s'il a été lu :
    - tous : importé par l'étape 2 tel qu'il est sur le disque (même empreinte en base), ou déjà
      supprimé une fois puis retéléchargé pour être relu (--force aux étapes 2 et 3) ;
    - le PV, en plus : étape 3 passée sans erreur, au niveau 3, depuis son téléchargement.
Sinon il est gardé jusqu'au prochain passage. Son entrée du manifeste reçoit « supprime_le » :
l'étape 1 ne le retélécharge pas (sauf --force). Le cache de l'OCR (pv.ocr.json) est gardé.

Option --garder-pdf : rien n'est supprimé (mise au point d'une lecture de PDF).
Voir outils/documents.py pour relire un PDF supprimé.
"""

import json
import logging
from datetime import datetime

from ..flux import Contexte, EtapeIgnoree
from ..outils.reseau import sha256_of

TITRE = "Nettoyage (PDF supprimés une fois lus)"
log = logging.getLogger(__name__)


def _pv_lu(ctx: Contexte, depuis: str) -> bool:
    r = ctx.conn.execute("""SELECT statut, niveau, debut FROM journal WHERE collectivite_id = ? AND instance = ?
                            AND date = ? AND etape = 3 ORDER BY id DESC LIMIT 1""",
                         (ctx.collectivite.id, ctx.instance, ctx.date.isoformat())).fetchone()
    return bool(r) and r["statut"] != "erreur" and (r["niveau"] is None or r["niveau"] >= 3) and r["debut"] >= depuis


def executer(ctx: Contexte) -> str:
    if ctx.options.get("garder_pdf"):
        raise EtapeIgnoree("option --garder-pdf")
    path_m = ctx.dossier / "manifeste.json"
    if not path_m.exists():
        raise EtapeIgnoree("pas de manifeste (étape 1 « sources » à lancer)")
    manifest = json.loads(path_m.read_text())
    supprimes, octets, gardes = 0, 0, []
    for d in manifest.get("documents", []):
        path = ctx.dossier / d["fichier"]
        if not path.exists() or path.suffix not in (".pdf", ".doc"):     # .doc : délibération en Word
            continue
        row = ctx.conn.execute("SELECT sha256 FROM document WHERE fichier = ?",
                               (ctx.settings.relative(path),)).fetchone()
        relu = bool(d.get("supprime_le"))       # retéléchargé pour être relu (--force) : déjà importé
        if not row or (not relu and row["sha256"] != sha256_of(path)):
            gardes.append(f"{d['fichier']} (pas encore importé)")
            continue
        if d["type"] == "pv" and not _pv_lu(ctx, d.get("recupere_le") or ""):
            gardes.append(f"{d['fichier']} (pas encore lu par l'étape 3)")
            continue
        octets += path.stat().st_size
        path.unlink()
        d["supprime_le"] = datetime.now().isoformat(timespec="seconds")
        supprimes += 1
    if supprimes:
        path_m.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    for g in gardes:
        log.info("   gardé : %s", g)
    bilan = f"{supprimes} PDF supprimés ({octets / 2**20:.0f} Mo)"
    return bilan + (f", {len(gardes)} gardés" if gardes else "")
