"""Collectivités couvertes : de quoi choisir la sienne (nom, logo, couleur) et ce qu'on y trouve."""

import sqlite3

from fastapi import APIRouter, Depends

from .base import connexion, rows

router = APIRouter(prefix="/api/collectivites", tags=["collectivités"])


@router.get("")
def liste(conn: sqlite3.Connection = Depends(connexion)) -> list[dict]:
    """Les collectivités, la Métropole de Lyon d'abord, puis par ville."""
    return rows(conn.execute("""
        SELECT c.slug, c.nom, c.nature, c.ville, c.assemblee, c.president, c.logo, c.couleur, c.depuis,
               (SELECT count(*) FROM seance s WHERE s.collectivite_id = c.id) AS nb_seances,
               (SELECT count(*) FROM deliberation d WHERE d.collectivite_id = c.id) AS nb_deliberations,
               (SELECT min(s.date) FROM seance s WHERE s.collectivite_id = c.id) AS premiere_seance,
               (SELECT max(s.date) FROM seance s WHERE s.collectivite_id = c.id) AS derniere_seance
        FROM collectivite c ORDER BY c.id != 1, c.ville, c.nature"""))
