"""PDF des séances : gardés le temps du traitement, supprimés une fois lus (étape 11).

Le texte, l'empreinte (sha256), la taille et le nombre de pages restent en base ; le site
renvoie au document sur le site de la collectivité (document.url_source). L'entrée du
manifeste d'un PDF supprimé reçoit « supprime_le » : l'étape 1 ne le retélécharge pas, les
étapes 2 et 3 gardent ce qu'elles en avaient tiré.

Pour relire un PDF supprimé (lecture améliorée, harmonisation…), l'option --force le
retélécharge depuis sa source, à l'étape 1 comme aux étapes 2 et 3, qui le demandent alors
elles-mêmes (niveau 3 DATE --depuis 2 --force) ; l'étape 11 le supprime de nouveau.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from . import reseau
from .pdf import alleger

log = logging.getLogger(__name__)


def manifeste(dossier: Path) -> dict:
    path = dossier / "manifeste.json"
    return json.loads(path.read_text()) if path.exists() else {}


def entree(dossier: Path, fichier: str) -> dict | None:
    """Entrée du manifeste pour `fichier` (chemin relatif au dossier de la séance)."""
    return next((d for d in manifeste(dossier).get("documents", []) if d["fichier"] == fichier), None)


def supprime(dossier: Path, fichier: str) -> bool:
    """Le PDF a été lu puis supprimé (étape 11)."""
    e = entree(dossier, fichier)
    return bool(e and e.get("supprime_le")) and not (dossier / fichier).exists()


def obtenir(ctx, fichier: str) -> Path | None:
    """Chemin du PDF `fichier` s'il est présent ; retéléchargé depuis sa source s'il a été
    supprimé après traitement et que l'option --force est donnée ; None sinon."""
    path = ctx.dossier / fichier
    if path.exists():
        return path
    e = entree(ctx.dossier, fichier)
    if not (ctx.options.get("force") and e and e.get("supprime_le")):
        return None
    log.info("%s supprimé après traitement : retéléchargé depuis la source pour être relu.", fichier)
    reseau.download(reseau.session(), e["url"], path, force=True)
    alleger(path)
    return path
