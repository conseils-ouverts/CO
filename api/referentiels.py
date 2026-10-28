"""Référentiels pour les filtres : thématiques, types d'acte, commissions, groupes."""

import sqlite3

from fastapi import APIRouter, Depends

from .base import connexion, rows

router = APIRouter(prefix="/api", tags=["référentiels"])


@router.get("/referentiels")
def referentiels(conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return {
        "thematiques": rows(conn.execute("""
            SELECT t.slug, t.libelle, t.description,
                   (SELECT COUNT(*) FROM deliberation_thematique dt WHERE dt.thematique_id = t.id AND dt.principale = 1)
                       AS nb
            FROM thematique t ORDER BY t.ordre""")),
        "types_acte": rows(conn.execute("SELECT slug, libelle FROM type_acte ORDER BY ordre")),
        "commissions": [r[0] for r in conn.execute(
            "SELECT DISTINCT commission FROM deliberation WHERE commission IS NOT NULL ORDER BY 1")],
        "groupes": [r[0] for r in conn.execute("SELECT nom FROM groupe ORDER BY nom")],
    }
