"""Recherche transversale : délibérations, débats (PV) et texte des vidéos (moteur de la page d'accueil)."""

import sqlite3

from fastapi import APIRouter, Depends, Query

from .base import connexion, rows
from .deliberations import fts_query

router = APIRouter(prefix="/api/recherche", tags=["recherche"])

TYPES = ("deliberations", "debats", "videos")
PAR_DEFAUT = ("deliberations", "debats")      # onglets du moteur de recherche du site
TABLES = {"deliberations": "recherche_deliberation", "debats": "recherche_intervention", "videos": "recherche_sous_titre"}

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
    "videos": """
        SELECT st.video_id, st.debut_ms, v.seance_id, v.partie, se.date,
               snippet(recherche_sous_titre, 0, '<mark>', '</mark>', ' … ', 20) AS extrait
        FROM recherche_sous_titre f JOIN sous_titre st ON st.id = f.rowid
        JOIN video v ON v.id = st.video_id JOIN seance se ON se.id = v.seance_id
        WHERE recherche_sous_titre MATCH ? ORDER BY bm25(recherche_sous_titre) LIMIT ? OFFSET ?""",
}


@router.get("")
def recherche(q: str = Query(..., min_length=2), limite: int = Query(20, le=100), decalage: int = Query(0, ge=0),
              type: str | None = Query(None, pattern="^(deliberations|debats|videos)$"),
              conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Délibérations et débats (ou une seule source avec `type`, dont « videos » : texte des vidéos,
    plus proposé par le site), et le nombre total de résultats de chacune."""
    fq = fts_query(q)
    types = (type,) if type else PAR_DEFAUT
    if not fq:
        return {t: [] for t in types} | {"totaux": {t: 0 for t in types}}
    out = {t: rows(conn.execute(REQUETES[t], (fq, limite, decalage))) for t in types}
    out["totaux"] = {t: conn.execute(f"SELECT count(*) FROM {TABLES[t]} WHERE {TABLES[t]} MATCH ?", (fq,)).fetchone()[0]
                     for t in types}
    return out
