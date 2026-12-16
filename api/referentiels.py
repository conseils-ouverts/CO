"""Référentiels pour les filtres : thématiques, types d'acte, commissions, groupes."""

import sqlite3

from fastapi import APIRouter, Depends

from .base import collectivite, connexion, rows

router = APIRouter(prefix="/api", tags=["référentiels"])


@router.get("/referentiels")
def referentiels(cid: int = Depends(collectivite), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Filtres de la collectivité : thèmes (avec leur nombre de délibérations), commissions, groupes."""
    return {
        "thematiques": rows(conn.execute("""
            SELECT t.slug, t.libelle, t.description,
                   (SELECT COUNT(*) FROM deliberation_thematique dt JOIN deliberation d ON d.id = dt.deliberation_id
                    WHERE dt.thematique_id = t.id AND dt.principale = 1 AND d.collectivite_id = ?) AS nb
            FROM thematique t ORDER BY t.ordre""", (cid,))),
        "types_acte": rows(conn.execute("SELECT slug, libelle FROM type_acte ORDER BY ordre")),
        "commissions": [r[0] for r in conn.execute(
            "SELECT DISTINCT commission FROM deliberation WHERE commission IS NOT NULL AND collectivite_id = ? "
            "ORDER BY 1", (cid,))],
        "groupes": [r[0] for r in conn.execute("SELECT nom FROM groupe WHERE collectivite_id = ? ORDER BY nom",
                                               (cid,))],
    }
