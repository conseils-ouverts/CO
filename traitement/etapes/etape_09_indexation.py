"""Étape 9 — Indexation : recherche plein texte (délibérations, débats, sous-titres).

Entrées : délibérations et documents (étape 2), prises de parole (étape 3), sous-titres
(étape 4). Sorties : tables FTS5 recherche_deliberation, recherche_intervention,
recherche_sous_titre, et la table deliberation_division (score de division recopié de sa vue,
pour que le site réponde vite). À relancer après toute étape qui modifie ces textes ou les
votes (dernière du flux).
"""

from ..flux import Contexte
from ..outils import db

TITRE = "Indexation pour la recherche"


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    conn = ctx.conn
    with conn:
        conn.execute("DELETE FROM recherche_deliberation WHERE rowid IN "
                     "(SELECT id FROM deliberation WHERE seance_id = ?)", (seance_id,))
        conn.execute("""
            INSERT INTO recherche_deliberation (rowid, numero, titre, commission, texte)
            SELECT d.id, d.numero, d.titre, COALESCE(d.commission, ''),
                   COALESCE((SELECT GROUP_CONCAT(texte, ' ') FROM document
                             WHERE deliberation_id = d.id AND texte IS NOT NULL), '')
            FROM deliberation d WHERE d.seance_id = ?""", (seance_id,))
        # Index adossés aux tables : reconstruits en entier (quelques secondes).
        conn.execute("INSERT INTO recherche_intervention (recherche_intervention) VALUES ('rebuild')")
        conn.execute("INSERT INTO recherche_sous_titre (recherche_sous_titre) VALUES ('rebuild')")
        db.calculer_divisions(conn)
    n = conn.execute("SELECT COUNT(*) FROM deliberation WHERE seance_id = ?", (seance_id,)).fetchone()[0]
    return f"{n} délibérations indexées, débats et sous-titres réindexés"
