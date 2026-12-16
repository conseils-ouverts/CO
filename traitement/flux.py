"""Flux de traitement d'une séance : étapes numérotées, exécutées dans l'ordre, à l'un des
trois niveaux de publication :

    1  ordre du jour et vidéo      (le jour de la séance)
    2  délibérations et compte-rendu (J+2 environ)
    3  procès-verbal                (plusieurs mois après)

Chaque niveau complète le précédent sans rien effacer de ce qu'il a produit.

Chaque étape est un module de `traitement/etapes/` (etape_01_sources.py, etape_02_import.py…)
qui expose une fonction `executer(ctx)`. Une étape :
- lit ce que produisent les étapes précédentes (fichiers de la séance, base) ;
- est rejouable : la relancer remplace ce qu'elle avait produit ;
- lève `EtapeIgnoree` quand elle n'a rien à faire (PV pas encore publié, pas de classement…),
  ce qui n'interrompt pas le flux.

Une étape déclare NIVEAU, le niveau à partir duquel elle s'exécute (1 par défaut) ; dans
une exécution de niveau inférieur, elle est ignorée. Les étapes communes à plusieurs niveaux
lisent `ctx.niveau` pour savoir quelles sources utiliser.

Chaque exécution est inscrite dans la table `journal` (commande « etat »).
"""

import importlib
import logging
import pkgutil
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date as Date, datetime
from pathlib import Path
from types import ModuleType

from . import etapes
from .outils import collectivites, db
from .outils.collectivites import Collectivite
from .outils.config import Settings

log = logging.getLogger(__name__)


NIVEAUX = {
    1: "ordre du jour et vidéo",
    2: "délibérations et compte-rendu",
    3: "procès-verbal",
}


class EtapeIgnoree(Exception):
    """L'étape n'a rien à faire pour cette séance (le message dit pourquoi)."""


@dataclass
class Contexte:
    settings: Settings
    instance: str
    date: Date
    options: dict = field(default_factory=dict)
    niveau: int = 3                # niveau de publication demandé
    collectivite: Collectivite = field(default_factory=lambda: collectivites.par_slug(collectivites.DEFAUT))
    _conn: sqlite3.Connection | None = None

    def __post_init__(self) -> None:
        # Les élus et groupes créés ou cherchés pendant le traitement sont ceux de cette collectivité.
        collectivites.definir(self.collectivite.id)

    @property
    def dossier(self) -> Path:
        """Dossier des sources de la séance (donnees/seances/[<collectivité>/]<instance>/<date>/)."""
        return self.settings.seance_dir(self.instance, self.date, self.collectivite.slug)

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = db.connect(self.settings.db_path)
        return self._conn

    def seance_id(self) -> int:
        row = self.conn.execute("SELECT id FROM seance WHERE collectivite_id = ? AND instance = ? AND date = ?",
                                (self.collectivite.id, self.instance, self.date.isoformat())).fetchone()
        if row is None:
            raise EtapeIgnoree("séance absente de la base (étape 2 « import » à lancer)")
        return row["id"]

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


@dataclass(frozen=True)
class Etape:
    numero: int
    nom: str
    titre: str
    module: ModuleType

    @property
    def niveau(self) -> int:
        return getattr(self.module, "NIVEAU", 1)

    def executer(self, ctx: Contexte) -> str | None:
        return self.module.executer(ctx)


def liste_etapes() -> list[Etape]:
    """Étapes découvertes dans traitement/etapes/, triées par numéro (etape_NN_nom.py)."""
    found = []
    for info in pkgutil.iter_modules(etapes.__path__):
        if not info.name.startswith("etape_"):
            continue
        _, numero, nom = info.name.split("_", 2)
        module = importlib.import_module(f"{etapes.__name__}.{info.name}")
        found.append(Etape(int(numero), nom, module.TITRE, module))
    return sorted(found, key=lambda e: e.numero)


def trouver(reference: str) -> Etape:
    """Étape désignée par son numéro (« 3 ») ou son nom (« proces_verbal »)."""
    for e in liste_etapes():
        if reference in (str(e.numero), f"{e.numero:02d}", e.nom):
            return e
    noms = ", ".join(f"{e.numero} {e.nom}" for e in liste_etapes())
    raise ValueError(f"étape inconnue « {reference} » (étapes : {noms})")


def _journal(ctx: Contexte, etape: Etape, debut: datetime, statut: str, message: str | None) -> None:
    with ctx.conn:
        ctx.conn.execute(
            "INSERT INTO journal (collectivite_id, instance, date, etape, nom, debut, duree_s, statut, message, niveau) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ctx.collectivite.id, ctx.instance, ctx.date.isoformat(), etape.numero, etape.nom,
             debut.isoformat(timespec="seconds"), round((datetime.now() - debut).total_seconds(), 1),
             statut, message, ctx.niveau))


def executer(ctx: Contexte, selection: list[Etape]) -> bool:
    """Exécute les étapes dans l'ordre ; s'arrête à la première en erreur. Renvoie True si tout
    s'est bien passé."""
    collectivites.definir(ctx.collectivite.id)
    log.info("%s · niveau %d · %s", ctx.collectivite.nom, ctx.niveau, NIVEAUX[ctx.niveau])
    for etape in selection:
        log.info("── Étape %d · %s", etape.numero, etape.titre)
        debut, t0 = datetime.now(), time.monotonic()
        if etape.niveau > ctx.niveau:
            log.info("   ignorée : réservée au niveau %d", etape.niveau)
            continue
        try:
            message = etape.executer(ctx)
        except EtapeIgnoree as e:
            log.info("   ignorée : %s", e)
            _journal(ctx, etape, debut, "ignoree", str(e))
            continue
        except Exception as e:
            log.exception("   échec de l'étape %d", etape.numero)
            _journal(ctx, etape, debut, "erreur", f"{type(e).__name__} : {e}")
            return False
        log.info("   terminée en %.0f s%s", time.monotonic() - t0, f" : {message}" if message else "")
        _journal(ctx, etape, debut, "ok", message)
    return True


def etat(ctx: Contexte) -> str:
    """Dernière exécution de chaque étape pour la séance."""
    rows = {r["etape"]: r for r in ctx.conn.execute("""
        SELECT j.* FROM journal j
        WHERE j.collectivite_id = ? AND j.instance = ? AND j.date = ? AND j.id = (
            SELECT MAX(id) FROM journal WHERE collectivite_id = j.collectivite_id AND instance = j.instance
                                          AND date = j.date AND etape = j.etape)""",
        (ctx.collectivite.id, ctx.instance, ctx.date.isoformat()))}
    row = ctx.conn.execute("""SELECT n.niveau FROM seance s JOIN seance_niveau n ON n.seance_id = s.id
                              WHERE s.collectivite_id = ? AND s.instance = ? AND s.date = ?""",
                           (ctx.collectivite.id, ctx.instance, ctx.date.isoformat())).fetchone()
    lines = [f"Niveau atteint : {row['niveau']} · {NIVEAUX[row['niveau']]}" if row else "Séance pas encore importée", ""]
    width = max(len(e.titre) for e in liste_etapes())
    newest_before = ""      # exécution la plus récente parmi les étapes précédentes
    for e in liste_etapes():
        r = rows.get(e.numero)
        if r is None:
            lines.append(f"{e.numero:>2}. {e.titre:<{width}}  jamais exécutée")
            continue
        stale = "  ⚠ antérieure à une étape précédente relancée depuis" if r["debut"] < newest_before else ""
        lines.append(f"{e.numero:>2}. {e.titre:<{width}}  {r['statut']:<7} {r['debut']}  {r['message'] or ''}{stale}")
        if r["statut"] == "ok":
            newest_before = max(newest_before, r["debut"])
    return "\n".join(lines)
