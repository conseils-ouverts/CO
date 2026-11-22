"""Recherche transversale : délibérations, débats (PV) et texte des vidéos (moteur de la page d'accueil).

Le texte des vidéos n'est cherché que dans les séances sans procès-verbal (« transcriptions ») : pour
les autres, les débats du PV, placés dans la vidéo, le remplacent."""

import sqlite3

from fastapi import APIRouter, Depends, Query

from .base import connexion, rows
from .deliberations import fts_query

router = APIRouter(prefix="/api/recherche", tags=["recherche"])

TYPES = ("deliberations", "debats", "transcriptions")
TABLES = {"deliberations": "recherche_deliberation", "debats": "recherche_intervention",
          "transcriptions": "recherche_sous_titre"}
SANS_PV = "NOT EXISTS (SELECT 1 FROM section WHERE seance_id = v.seance_id)"
COMPTES = {t: f"SELECT count(*) FROM {table} WHERE {table} MATCH ?" for t, table in TABLES.items()} | {
    "transcriptions": f"""SELECT count(*) FROM recherche_sous_titre f JOIN sous_titre st ON st.id = f.rowid
                         JOIN video v ON v.id = st.video_id WHERE recherche_sous_titre MATCH ? AND {SANS_PV}"""}

REQUETES = {
    "deliberations": """
        SELECT d.numero, d.titre, d.statut, s.id AS seance_id, s.date, t.libelle AS thematique_libelle,
               snippet(recherche_deliberation, 3, '<mark>', '</mark>', ' … ', 24) AS extrait
        FROM recherche_deliberation f JOIN deliberation d ON d.id = f.rowid JOIN seance s ON s.id = d.seance_id
        LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
        LEFT JOIN thematique t ON t.id = dt.thematique_id
        WHERE recherche_deliberation MATCH ? ORDER BY bm25(recherche_deliberation) LIMIT ? OFFSET ?""",
    "debats": """
        SELECT i.orateur, e.prenom || ' ' || e.nom AS elu, i.elu_id, sec.seance_id, se.date, sec.titre AS section,
               i.page_pv, iv.video_id, iv.debut_ms,
               snippet(recherche_intervention, 0, '<mark>', '</mark>', ' … ', 30) AS extrait
        FROM recherche_intervention f JOIN intervention i ON i.id = f.rowid
        JOIN section sec ON sec.id = i.section_id JOIN seance se ON se.id = sec.seance_id
        LEFT JOIN elu e ON e.id = i.elu_id LEFT JOIN intervention_video iv ON iv.intervention_id = i.id
        WHERE recherche_intervention MATCH ? ORDER BY bm25(recherche_intervention) LIMIT ? OFFSET ?""",
    "transcriptions": f"""
        SELECT st.video_id, st.debut_ms, v.seance_id, v.partie, se.date,
               snippet(recherche_sous_titre, 0, '<mark>', '</mark>', ' … ', 20) AS extrait
        FROM recherche_sous_titre f JOIN sous_titre st ON st.id = f.rowid
        JOIN video v ON v.id = st.video_id JOIN seance se ON se.id = v.seance_id
        WHERE recherche_sous_titre MATCH ? AND {SANS_PV} ORDER BY bm25(recherche_sous_titre) LIMIT ? OFFSET ?""",
}


@router.get("")
def recherche(q: str = Query(..., min_length=2), limite: int = Query(20, le=100), decalage: int = Query(0, ge=0),
              type: str | None = Query(None, pattern="^(deliberations|debats|transcriptions)$"),
              conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Les trois sources (ou une seule avec `type`), et le nombre total de résultats de chacune."""
    fq = fts_query(q)
    types = (type,) if type else TYPES
    if not fq:
        return {t: [] for t in types} | {"totaux": {t: 0 for t in types}}
    out = {t: rows(conn.execute(REQUETES[t], (fq, limite, decalage))) for t in types}
    out["totaux"] = {t: conn.execute(COMPTES[t], (fq,)).fetchone()[0] for t in types}
    return out
