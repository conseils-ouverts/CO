"""Délibérations : recherche avec filtres, détail (documents, débat, votes)."""

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query

from . import moteur
from .base import collectivite, connexion, lien_document, row, rows, source_url

router = APIRouter(prefix="/api/deliberations", tags=["délibérations"])


@router.get("")
def recherche(q: str | None = None, seance_id: int | None = None, thematique: str | None = None,
              commission: str | None = None, type_acte: str | None = None, statut: str | None = None,
              division: str | None = Query(None, pattern="^(consensuel|majorite_nette|clive)$"),
              limite: int = Query(50, le=500), decalage: int = 0,
              cid: int = Depends(collectivite), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    where, params = ["d.collectivite_id = ?"], [cid]
    join_fts, ordre_params = "", []
    if r := moteur.requete(q, conn):
        join_fts = "JOIN recherche_deliberation f ON f.rowid = d.id"
        where.append("recherche_deliberation MATCH ?")
        params.append(r.match)
    for cond, value in (("d.seance_id = ?", seance_id), ("d.commission = ?", commission), ("d.statut = ?", statut),
                        ("dd.libelle = ?", division)):
        if value is not None:
            where.append(cond)
            params.append(value)
    if thematique:
        where.append("EXISTS (SELECT 1 FROM deliberation_thematique x JOIN thematique tx ON tx.id = x.thematique_id "
                     "WHERE x.deliberation_id = d.id AND tx.slug = ?)")
        params.append(thematique)
    if type_acte:
        where.append("ta.slug = ?")
        params.append(type_acte)
    snippet = ("snippet(recherche_deliberation, 3, '<mark>', '</mark>', ' … ', 18)" if join_fts else "NULL")
    order = "s.date DESC, d.numero"
    if join_fts:   # paliers et poids des colonnes : voir moteur.py et recherche.py
        paliers, ordre_params = moteur.paliers("recherche_deliberation", r, titre="titre")
        order = ", ".join([*paliers, "bm25(recherche_deliberation, 5, 10, 2, 1)", order])
    base_sql = f"""
        FROM deliberation d {join_fts}
        JOIN seance s ON s.id = d.seance_id
        LEFT JOIN deliberation_division dd ON dd.deliberation_id = d.id
        LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
        LEFT JOIN thematique t ON t.id = dt.thematique_id
        LEFT JOIN classement c ON c.deliberation_id = d.id LEFT JOIN type_acte ta ON ta.id = c.type_acte_id
        WHERE {' AND '.join(where)}"""
    total = conn.execute(f"SELECT COUNT(*) {base_sql}", params).fetchone()[0]
    resultats = rows(conn.execute(f"""
        SELECT d.id, d.numero, d.titre, d.publication, d.commission, d.statut, d.rubrique,
               s.id AS seance_id, s.date, s.titre AS seance,
               t.slug AS thematique, t.libelle AS thematique_libelle, ta.libelle AS type_acte,
               dd.division, dd.libelle AS division_libelle, {snippet} AS extrait
        {base_sql} ORDER BY {order} LIMIT ? OFFSET ?""", [*params, *ordre_params, limite, decalage]))
    return {"total": total, "resultats": resultats}


@router.get("/detail")
def detail_par_parametre(numero: str, cid: int = Depends(collectivite),
                        conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Même chose que /{numero}, le numéro en paramètre : ceux de Lille contiennent une barre
    oblique (« 26/353 »), qu'Apache refuse encodée dans le chemin."""
    return detail(numero, cid, conn)


@router.get("/{numero:path}")
def detail(numero: str, cid: int = Depends(collectivite), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Une délibération, par son numéro (propre à chaque collectivité)."""
    d = row(conn.execute("""
        SELECT d.*, s.date, s.titre AS seance, s.instance, e.prenom || ' ' || e.nom AS rapporteur_elu,
               dd.division, dd.libelle AS division_libelle, dd.base AS division_base,
               c.justification AS classement_justification, c.source AS classement_source,
               ta.slug AS type_acte, ta.libelle AS type_acte_libelle
        FROM deliberation d JOIN seance s ON s.id = d.seance_id
        LEFT JOIN elu e ON e.id = d.rapporteur_elu_id
        LEFT JOIN deliberation_division dd ON dd.deliberation_id = d.id
        LEFT JOIN classement c ON c.deliberation_id = d.id LEFT JOIN type_acte ta ON ta.id = c.type_acte_id
        WHERE d.numero = ? AND d.collectivite_id = ?""", (numero, cid)))
    if d is None:
        raise HTTPException(404, "délibération inconnue")
    did = d["id"]
    d["thematiques"] = rows(conn.execute("""
        SELECT t.slug, t.libelle, dt.principale FROM deliberation_thematique dt JOIN thematique t ON t.id = dt.thematique_id
        WHERE dt.deliberation_id = ? ORDER BY dt.principale DESC, t.ordre""", (did,)))
    d["documents"] = rows(conn.execute(
        "SELECT id, type, titre, url_source, nb_pages, (SELECT url_agora FROM seance WHERE id = seance_id) AS page "
        "FROM document WHERE deliberation_id = ? ORDER BY type DESC", (did,)))
    for doc in d["documents"]:      # PDF supprimés une fois lus : lien vers la source
        doc["url"] = lien_document(doc["url_source"], doc.pop("page"))
        doc["url_source"] = source_url(doc["url_source"])

    # Débat : prises de parole de la section du PV, placées dans la vidéo.
    d["debat"] = rows(conn.execute("""
        SELECT i.type, i.orateur, i.texte, i.page_pv, i.elu_id, e.prenom || ' ' || e.nom AS elu,
               iv.video_id, iv.debut_ms, iv.fin_ms
        FROM intervention i LEFT JOIN intervention_video iv ON iv.intervention_id = i.id
        LEFT JOIN elu e ON e.id = i.elu_id
        WHERE i.section_id = ? ORDER BY i.ordre""", (d["section_id"],))) if d["section_id"] else []
    d["impact"] = row(conn.execute("SELECT * FROM impact WHERE deliberation_id = ?", (did,)))
    if d["impact"]:
        d["impact"]["axes"] = json.loads(d["impact"]["axes"])
    d["articles"] = rows(conn.execute(
        "SELECT titre, media, url, publie_le, debat FROM article WHERE deliberation_id = ? ORDER BY publie_le", (did,)))
    d["reperes"] = rows(conn.execute(
        "SELECT video_id, instant_ms, type, texte FROM repere WHERE deliberation_id = ? ORDER BY instant_ms", (did,)))

    scrutins = rows(conn.execute("""
        SELECT s.*, sv.video_id, sv.instant_ms, sd.division, sd.libelle AS division_libelle
        FROM scrutin s LEFT JOIN scrutin_video sv ON sv.scrutin_id = s.id
        LEFT JOIN scrutin_division sd ON sd.scrutin_id = s.id
        WHERE s.deliberation_id = ? ORDER BY s.ordre""", (did,)))
    for s in scrutins:
        s["groupes"] = rows(conn.execute("""
            SELECT g.nom AS groupe, sg.position, sg.pour, sg.contre, sg.abstention, sg.ne_prend_pas_part
            FROM scrutin_groupe sg JOIN groupe g ON g.id = sg.groupe_id WHERE sg.scrutin_id = ?
            ORDER BY sg.pour + sg.contre + sg.abstention DESC""", (s["id"],)))
        s["votes"] = rows(conn.execute("""
            SELECT e.id AS elu_id, e.prenom, e.nom, g.nom AS groupe, v.position, v.voix, v.source,
                   m.prenom || ' ' || m.nom AS mandataire
            FROM vote v JOIN elu e ON e.id = v.elu_id LEFT JOIN groupe g ON g.id = v.groupe_id
            LEFT JOIN elu m ON m.id = v.mandataire_id
            WHERE v.scrutin_id = ? ORDER BY g.nom, e.nom""", (s["id"],)))
    d["scrutins"] = scrutins
    d["rectifications"] = rows(conn.execute("""
        SELECT r.texte, r.position, e.prenom || ' ' || e.nom AS elu FROM rectification_vote r
        LEFT JOIN elu e ON e.id = r.elu_id WHERE r.deliberation_id = ?""", (did,)))
    return d
