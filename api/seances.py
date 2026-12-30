"""Séances : liste, détail (vidéos, résumé, chapitres, moments, délibérations), transcription."""

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query

from traitement.etapes import etape_06_chapitrage as chapitrage
from traitement.sources import vodalys

from .base import collectivite, connexion, fichier_url, lien_document, row, rows, source_url

router = APIRouter(prefix="/api/seances", tags=["séances"])

NIVEAUX = {1: "ordre du jour et vidéo", 2: "délibérations et compte-rendu", 3: "procès-verbal"}


def _seance(conn: sqlite3.Connection, seance_id: int) -> dict:
    s = row(conn.execute("""
        SELECT s.*, n.niveau, c.slug AS collectivite FROM seance s JOIN seance_niveau n ON n.seance_id = s.id
        JOIN collectivite c ON c.id = s.collectivite_id WHERE s.id = ?""",
                         (seance_id,)))
    if s is None:
        raise HTTPException(404, "séance inconnue")
    s["niveau_libelle"] = NIVEAUX[s["niveau"]]
    return s


@router.get("")
def liste(cid: int = Depends(collectivite), conn: sqlite3.Connection = Depends(connexion)) -> list[dict]:
    return rows(conn.execute("""
        SELECT s.id, s.instance, s.date, s.titre, n.niveau,
               (SELECT COUNT(*) FROM deliberation d WHERE d.seance_id = s.id) AS nb_deliberations,
               (SELECT COUNT(*) FROM video v WHERE v.seance_id = s.id) AS nb_videos,
               (SELECT COUNT(*) FROM moment m WHERE m.seance_id = s.id) AS nb_moments,
               (SELECT COUNT(*) FROM moment_cle mc WHERE mc.seance_id = s.id) AS nb_moments_cles,
               (SELECT COUNT(*) FROM scrutin sc WHERE sc.seance_id = s.id) AS nb_scrutins
        FROM seance s JOIN seance_niveau n ON n.seance_id = s.id
        WHERE s.collectivite_id = ? ORDER BY s.date DESC""", (cid,)))


@router.get("/{seance_id}")
def detail(seance_id: int, conn: sqlite3.Connection = Depends(connexion)) -> dict:
    s = _seance(conn, seance_id)
    videos = rows(conn.execute("""
        SELECT id, youtube_id, titre, partie, debut, duree_s, fichier, origine, transcription, flux
        FROM video WHERE seance_id = ? ORDER BY partie""", (seance_id,)))
    for v in videos:
        v["url"] = fichier_url(v.pop("fichier"))
        if v["origine"] == "vodalys":       # lue depuis le flux HLS de Vodalys (hls.js)
            v["page"] = vodalys.page(v["youtube_id"])
        else:
            v["youtube"] = f"https://www.youtube.com/watch?v={v['youtube_id']}"
            v.pop("flux")

    exact = chapitrage.is_exact(conn, seance_id)
    chapters = chapitrage.by_order(conn, seance_id) if exact else chapitrage.provisional(conn, seance_id)
    type_of = {0: "seance", 1: "point", 2: "vote"}
    chapitres = [{"video_id": c.video_id, "instant_ms": c.ms, "titre": c.title,
                  "type": type_of.get(c.rank, "point")} for c in chapters]

    moments = rows(conn.execute("""
        SELECT m.id, m.video_id, m.type, m.titre, m.score, m.debut_ms, m.fin_ms, m.page_pv, m.indices, m.source
        FROM moment m WHERE m.seance_id = ? ORDER BY m.debut_ms""", (seance_id,)))
    for m in moments:
        m["indices"] = json.loads(m["indices"])
        m["elus"] = rows(conn.execute("""
            SELECT e.id, e.prenom, e.nom, g.nom AS groupe FROM moment_elu me JOIN elu e ON e.id = me.elu_id
            LEFT JOIN presence p ON p.elu_id = e.id AND p.seance_id = ? LEFT JOIN groupe g ON g.id = p.groupe_id
            WHERE me.moment_id = ?""", (seance_id, m["id"])))

    moments_cles = rows(conn.execute("""
        SELECT m.id, m.video_id, m.debut_ms, m.fin_ms, m.titre, m.axes, m.source, d.numero,
               i.montant, i.symbolique, i.nb_articles, i.debat_presse
        FROM moment_cle m JOIN deliberation d ON d.id = m.deliberation_id
        JOIN impact i ON i.deliberation_id = d.id
        WHERE m.seance_id = ? ORDER BY m.video_id IS NULL, m.debut_ms, d.numero""", (seance_id,)))
    for m in moments_cles:
        m["axes"] = json.loads(m["axes"])

    deliberations = rows(conn.execute("""
        SELECT d.id, d.numero, d.titre, d.publication, d.rubrique, d.commission, d.statut, d.debattue,
               dd.division, dd.libelle AS division_libelle, dd.base AS division_base,
               t.slug AS thematique, t.libelle AS thematique_libelle, ta.libelle AS type_acte,
               (SELECT MIN(cs.debut_ms) FROM chapitre_section cs WHERE cs.section_id = d.section_id) AS debut_ms,
               (SELECT MIN(r.instant_ms) FROM repere r WHERE r.deliberation_id = d.id AND r.type = 'dossier')
                   AS repere_ms
        FROM deliberation d
        LEFT JOIN deliberation_division dd ON dd.deliberation_id = d.id
        LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
        LEFT JOIN thematique t ON t.id = dt.thematique_id
        LEFT JOIN classement c ON c.deliberation_id = d.id LEFT JOIN type_acte ta ON ta.id = c.type_acte_id
        WHERE d.seance_id = ? ORDER BY d.numero""", (seance_id,)))

    documents = rows(conn.execute("""
        SELECT id, type, titre, url_source, nb_pages FROM document
        WHERE seance_id = ? AND type IN ('ordre_du_jour', 'compte_rendu', 'pv') ORDER BY type""", (seance_id,)))
    for d in documents:             # PDF supprimés une fois lus : lien vers la source
        d["url"] = lien_document(d["url_source"], s["url_agora"])
        d["url_source"] = source_url(d["url_source"])

    resume = row(conn.execute("SELECT texte, source, modele, cree_le FROM resume WHERE seance_id = ?", (seance_id,)))
    if resume:
        resume["paragraphes"] = resume.pop("texte").split("\n\n")

    presences = dict(conn.execute("SELECT statut, COUNT(*) FROM presence WHERE seance_id = ? GROUP BY statut",
                                  (seance_id,)).fetchall())
    return {**s, "videos": videos, "chapitres_exacts": exact, "chapitres": chapitres, "moments": moments,
            "moments_provisoires": any(m["source"] == "transcription" for m in moments),
            "moments_cles": moments_cles,
            "moments_cles_provisoires": any(m["source"] == "transcription" for m in moments_cles),
            "deliberations": deliberations, "documents": documents, "presences": presences, "resume": resume}


@router.get("/{seance_id}/transcription")
def transcription(seance_id: int, video_id: int | None = None,
                  source: str = Query("auto", pattern="^(auto|pv|video)$"),
                  conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Texte de la séance aligné sur la vidéo : prises de parole du PV (niveau 3, avec
    l'orateur) ou, à défaut, texte horodaté de la vidéo (sous-titres ou transcription)."""
    _seance(conn, seance_id)
    has_pv = conn.execute("""SELECT 1 FROM intervention_video iv JOIN intervention i ON i.id = iv.intervention_id
                             JOIN section s ON s.id = i.section_id WHERE s.seance_id = ? LIMIT 1""",
                          (seance_id,)).fetchone()
    # Séance sans vidéo (Ville de Nantes, Ville de Lille) mais avec PV : le verbatim seul, sans instants.
    sans_video = not conn.execute("SELECT 1 FROM video WHERE seance_id = ?", (seance_id,)).fetchone()
    pv_seul = sans_video and conn.execute("SELECT 1 FROM section WHERE seance_id = ?", (seance_id,)).fetchone()
    if source == "pv" or (source == "auto" and (has_pv or pv_seul)):
        lignes = rows(conn.execute(f"""
            SELECT iv.video_id, iv.debut_ms, iv.fin_ms, i.type, i.orateur, i.texte, i.page_pv, i.elu_id,
                   e.prenom || ' ' || e.nom AS elu, g.nom AS groupe, s.titre AS section
            FROM intervention i JOIN section s ON s.id = i.section_id
            {"LEFT " if pv_seul else ""}JOIN intervention_video iv ON iv.intervention_id = i.id
            LEFT JOIN elu e ON e.id = i.elu_id
            LEFT JOIN presence p ON p.elu_id = i.elu_id AND p.seance_id = s.seance_id
            LEFT JOIN groupe g ON g.id = p.groupe_id
            WHERE s.seance_id = ? AND (? IS NULL OR iv.video_id = ?) ORDER BY iv.video_id, iv.debut_ms, i.ordre""",  # noqa: S608
                                (seance_id, video_id, video_id)))
        return {"source": "pv", "lignes": lignes}
    lignes = rows(conn.execute("""
        SELECT st.video_id, st.debut_ms, st.fin_ms, st.texte FROM sous_titre st JOIN video v ON v.id = st.video_id
        WHERE v.seance_id = ? AND (? IS NULL OR st.video_id = ?) ORDER BY st.video_id, st.debut_ms""",
                            (seance_id, video_id, video_id)))
    origine = row(conn.execute("SELECT transcription FROM video WHERE seance_id = ? LIMIT 1", (seance_id,)))
    return {"source": (origine or {}).get("transcription") or "aucune", "lignes": lignes}
