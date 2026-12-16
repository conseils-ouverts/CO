"""Étape 5 — Classement : thématiques grand public et type d'acte de chaque délibération.

Entrées : classements/<instance>_<date>.csv (préparé ou relu à la main), délibérations en
base (étape 2), référentiel traitement/thematiques.toml.
Sorties : classement, deliberation_thematique. Conservées quand les autres étapes sont
relancées ; ignorée tant que le fichier de la séance n'existe pas.

Pour l'instant, le classement est fait à la main (ou relu) dans ce fichier CSV versionné,
colonnes :

    numero, type_acte, thematique_principale, thematiques_secondaires (slugs séparés par « ; »),
    justification, titre (pour la relecture, ignoré à l'import)

Les slugs sont ceux de traitement/thematiques.toml (règles de classement en tête du fichier). Ces fichiers serviront aussi de jeu de
référence pour évaluer un classement automatique.
"""

import csv
import logging
from datetime import date, datetime
from pathlib import Path

from ..flux import Contexte, EtapeIgnoree
from ..outils import db
from ..outils.config import ROOT, Settings

TITRE = "Classement thématique"
log = logging.getLogger(__name__)

CLASSEMENTS = ROOT / "classements"
MAX_SECONDAIRES = 2


def nom_fichier(instance: str, day: date | str, collectivite: str = "metropole-lyon") -> str:
    """« conseil_2025-12-15.csv » pour la Métropole de Lyon, « ville-nantes_conseil_2026-06-19.csv »
    pour les autres collectivités."""
    prefixe = "" if collectivite == "metropole-lyon" else f"{collectivite}_"
    return f"{prefixe}{instance}_{day if isinstance(day, str) else day.isoformat()}.csv"


def default_file(instance: str, day: date, collectivite: str = "metropole-lyon") -> Path:
    return CLASSEMENTS / nom_fichier(instance, day, collectivite)


def executer(ctx: Contexte) -> str:
    path = ctx.options.get("fichier_classement") or default_file(ctx.instance, ctx.date, ctx.collectivite.slug)
    source = ctx.options.get("source_classement", "manuel")
    # À défaut de classement manuel : celui du modèle de langue (python -m traitement.classement_llm),
    # sinon le classement provisoire par lexique (python -m traitement.classement_auto).
    if not path.exists() and not ctx.options.get("fichier_classement"):
        for dossier, nom in (("modele", "modele-de-langue"), ("lexique", "lexique-provisoire")):
            if (CLASSEMENTS / dossier / path.name).exists():
                path, source = CLASSEMENTS / dossier / path.name, nom
                break
    if not path.exists():
        raise EtapeIgnoree(f"pas de fichier de classement ({path.relative_to(ROOT)})")
    ctx.seance_id()
    n = import_csv(ctx.settings, path, source, ctx.collectivite.id)
    return f"{n} délibérations classées ({path.name})"


def import_csv(settings: Settings, path: Path, source: str = "manuel", collectivite_id: int = 1) -> int:
    conn = db.connect(settings.db_path)
    themes = dict(conn.execute("SELECT slug, id FROM thematique"))
    types = dict(conn.execute("SELECT slug, id FROM type_acte"))
    delibs = dict(conn.execute("SELECT numero, id FROM deliberation WHERE collectivite_id = ?", (collectivite_id,)))

    rows, errors = [], []
    with path.open(newline="") as f:
        for line, row in enumerate(csv.DictReader(f), 2):
            numero = row["numero"].strip()
            principale = row["thematique_principale"].strip()
            secondaires = [s.strip() for s in row["thematiques_secondaires"].split(";") if s.strip()]
            type_acte = row["type_acte"].strip()
            problems = []
            if numero not in delibs:
                problems.append(f"délibération {numero} absente de la base")
            for slug in [principale, *secondaires]:
                if slug not in themes:
                    problems.append(f"thématique inconnue « {slug} »")
            if principale in secondaires:
                problems.append("thématique principale répétée en secondaire")
            if len(secondaires) > MAX_SECONDAIRES:
                problems.append(f"plus de {MAX_SECONDAIRES} thématiques secondaires")
            if type_acte and type_acte not in types:
                problems.append(f"type d'acte inconnu « {type_acte} »")
            if problems:
                errors.append(f"ligne {line} ({numero}) : " + " ; ".join(problems))
            rows.append((numero, principale, secondaires, type_acte, row.get("justification", "").strip()))
    if errors:
        raise ValueError(f"{path.name} : classement non importé\n  " + "\n  ".join(errors))

    now = datetime.now().isoformat(timespec="seconds")
    with conn:
        for numero, principale, secondaires, type_acte, justification in rows:
            delib_id = delibs[numero]
            conn.execute("INSERT OR REPLACE INTO classement VALUES (?, ?, ?, ?, ?)", (
                delib_id, types.get(type_acte), source, justification or None, now))
            conn.execute("DELETE FROM deliberation_thematique WHERE deliberation_id = ?", (delib_id,))
            conn.execute("INSERT INTO deliberation_thematique VALUES (?, ?, 1)", (delib_id, themes[principale]))
            conn.executemany("INSERT INTO deliberation_thematique VALUES (?, ?, 0)",
                             [(delib_id, themes[s]) for s in secondaires])
    conn.close()
    return len(rows)
