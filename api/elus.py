"""Élus : fiche, groupe, prises de parole et votes."""

import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from .base import collectivite, connexion, row, rows

router = APIRouter(prefix="/api/elus", tags=["élus"])


@router.get("")
def liste(cid: int = Depends(collectivite), conn: sqlite3.Connection = Depends(connexion)) -> list[dict]:
    return rows(conn.execute("""
        SELECT e.id, e.civilite, e.prenom, e.nom,
               (SELECT g.nom FROM presence p JOIN groupe g ON g.id = p.groupe_id JOIN seance s ON s.id = p.seance_id
                WHERE p.elu_id = e.id ORDER BY s.date DESC LIMIT 1) AS groupe
        FROM elu e WHERE e.collectivite_id = ? ORDER BY e.nom, e.prenom""", (cid,)))


@router.get("/{elu_id}")
def detail(elu_id: int, conn: sqlite3.Connection = Depends(connexion)) -> dict:
    e = row(conn.execute("SELECT e.*, c.slug AS collectivite FROM elu e JOIN collectivite c ON c.id = e.collectivite_id "
                         "WHERE e.id = ?", (elu_id,)))
    if e is None:
        raise HTTPException(404, "élu inconnu")
    e["presences"] = rows(conn.execute("""
        SELECT s.id AS seance_id, s.date, s.titre, p.statut, g.nom AS groupe FROM presence p
        JOIN seance s ON s.id = p.seance_id LEFT JOIN groupe g ON g.id = p.groupe_id
        WHERE p.elu_id = ? ORDER BY s.date DESC""", (elu_id,)))
    e["interventions"] = rows(conn.execute("""
        SELECT s.seance_id, se.date, s.titre AS section, i.texte, i.page_pv, iv.video_id, iv.debut_ms
        FROM intervention i JOIN section s ON s.id = i.section_id JOIN seance se ON se.id = s.seance_id
        LEFT JOIN intervention_video iv ON iv.intervention_id = i.id
        WHERE i.elu_id = ? AND i.type = 'parole' ORDER BY se.date DESC, i.ordre""", (elu_id,)))
    e["votes"] = rows(conn.execute("""
        SELECT se.date, sc.objet, d.numero, v.position, v.source, g.nom AS groupe
        FROM vote v JOIN scrutin sc ON sc.id = v.scrutin_id JOIN seance se ON se.id = sc.seance_id
        LEFT JOIN deliberation d ON d.id = sc.deliberation_id LEFT JOIN groupe g ON g.id = v.groupe_id
        WHERE v.elu_id = ? ORDER BY se.date DESC, sc.ordre""", (elu_id,)))
    return e
