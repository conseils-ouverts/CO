"""Étape 9 — Indexation : recherche plein texte (délibérations, débats, sous-titres).

Entrées : délibérations et documents (étape 2), prises de parole (étape 3), sous-titres
(étape 4). Sorties : tables FTS5 recherche_deliberation, recherche_intervention,
recherche_sous_titre, et la table deliberation_division (score de division recopié de sa vue,
pour que le site réponde vite). À relancer après toute étape qui modifie ces textes ou les
votes (dernière du flux).

Le texte indexé d'une délibération est son PDF sans l'en-tête administratif (liste des présents
et des pouvoirs, commissions, service : tout ce qui précède « Le Conseil, »), sans les pieds de
page ni les mentions finales (signature, transmission en préfecture), précédé des communes
concernées ; puis les annexes. Sinon le nom de chaque élu présent, ou « commission consultée »,
trouverait toutes les délibérations.

Tout réindexer (après un changement de ces règles) : `python -m traitement reindexer`.
"""

import re
import sqlite3

from ..flux import Contexte
from ..outils import db

TITRE = "Indexation pour la recherche"

DEBUT_DU_TEXTE = re.compile(r"\n\s*(?:Le Conseil|La Commission permanente)\s*,?\s*\n")
PIED_DE_PAGE = re.compile(r"(?m)^\s*Métropole\s+de\s+Lyon\s+-\s+(?:Conseil|Commission permanente)\s+du\s.*$")
MENTIONS_FINALES = re.compile(r"\n\s*Et ont signé les membres présents")


def texte_deliberation(texte: str) -> str:
    """Corps d'une délibération (PDF de type « deliberation »), sans en-tête ni mentions finales."""
    if m := DEBUT_DU_TEXTE.search(texte):
        texte = texte[m.end():]
    if m := MENTIONS_FINALES.search(texte):
        texte = texte[:m.start()]
    return PIED_DE_PAGE.sub("", texte)


def indexer_deliberations(conn: sqlite3.Connection, seance_id: int | None = None) -> int:
    """(Ré)indexe les délibérations d'une séance, ou toutes."""
    ids = [r[0] for r in conn.execute("SELECT id FROM deliberation WHERE ?1 IS NULL OR seance_id = ?1",
                                      (seance_id,))]
    conn.executemany("DELETE FROM recherche_deliberation WHERE rowid = ?", [(i,) for i in ids])
    for d_id in ids:
        d = conn.execute("SELECT numero, titre, commission, communes FROM deliberation WHERE id = ?",
                         (d_id,)).fetchone()
        textes = [texte_deliberation(t) if typ == "deliberation" else t for typ, t in conn.execute(
            "SELECT type, texte FROM document WHERE deliberation_id = ? AND texte IS NOT NULL "
            "ORDER BY type != 'deliberation', id", (d_id,))]
        conn.execute("INSERT INTO recherche_deliberation (rowid, numero, titre, commission, texte) "
                     "VALUES (?, ?, ?, ?, ?)",
                     (d_id, d[0], d[1], d[2] or "", "\n".join([d[3] or "", *textes])))
    return len(ids)


def reindexer_tout(conn: sqlite3.Connection) -> str:
    # Assez de cache pour garder la transaction en mémoire jusqu'au commit : la base est en mode
    # « rollback journal », et des pages écrites plus tôt bloqueraient les lectures du site.
    conn.execute("PRAGMA cache_size = -600000")   # 600 Mo au plus
    with conn:
        n = indexer_deliberations(conn)
        conn.execute("INSERT INTO recherche_intervention (recherche_intervention) VALUES ('rebuild')")
        conn.execute("INSERT INTO recherche_sous_titre (recherche_sous_titre) VALUES ('rebuild')")
        for t in ("recherche_deliberation", "recherche_intervention", "recherche_sous_titre"):
            conn.execute(f"INSERT INTO {t} ({t}) VALUES ('optimize')")
    return f"{n} délibérations, débats et sous-titres réindexés"


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    conn = ctx.conn
    with conn:
        n = indexer_deliberations(conn, seance_id)
        # Index adossés aux tables : reconstruits en entier (quelques secondes).
        conn.execute("INSERT INTO recherche_intervention (recherche_intervention) VALUES ('rebuild')")
        conn.execute("INSERT INTO recherche_sous_titre (recherche_sous_titre) VALUES ('rebuild')")
        db.calculer_divisions(conn)
    return f"{n} délibérations indexées, débats et sous-titres réindexés"
