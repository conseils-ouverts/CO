"""Requêtes de l'API publique (v1) et du serveur MCP : une seule implémentation, deux accès.

Conventions des résultats :
- une collectivité est désignée par son slug (`collectivite`, voir collectivites()) ; sans lui,
  la Métropole de Lyon. Un élu, un groupe ou un scrutin désigné par son identifiant porte déjà la sienne ;
- une séance est désignée par sa date (AAAA-MM-JJ) et son instance (« conseil » par défaut) ;
- les listes sont paginées : {"total", "limite", "decalage", "resultats"} ;
- chaque objet porte ses sources (« sources ») : page Agora, PDF officiel et page du PV,
  instant de la vidéo YouTube, page de la plateforme. Le PV fait foi ; la transcription de la
  vidéo est automatique (sans nom d'orateur, erreurs possibles).
"""

import json
import os
import sqlite3
from urllib.parse import quote

from traitement.sources import vodalys

from . import moteur
from .base import lien_document, source_url

SITE = os.environ.get("CONSEILS_OUVERTS_SITE", "https://conseils-ouverts.org").rstrip("/")
LIMITE_MAX = 200
INSTANCES = ("conseil", "commission_permanente")
POSITIONS = ("pour", "contre", "abstention", "ne_prend_pas_part", "non_votant")
DEFAUT = "metropole-lyon"


class Introuvable(LookupError):
    pass


def _rows(cur) -> list[dict]:
    return [dict(r) for r in cur]


def _row(cur) -> dict | None:
    r = cur.fetchone()
    return dict(r) if r else None


def fts(q: str | None, conn: sqlite3.Connection | None = None) -> str | None:
    """Saisie libre → requête FTS5 (voir moteur.py : tous les mots, avec leurs variantes)."""
    r = moteur.requete(q, conn)
    return r.match if r else None


def youtube(youtube_id: str | None, ms: int | None = None) -> str | None:
    """Lien vers la vidéo (à l'instant dit sur YouTube ; page de la séance pour Vodalys)."""
    if not youtube_id:
        return None
    if vodalys.est_vodalys(youtube_id):
        return vodalys.page(youtube_id)
    return f"https://www.youtube.com/watch?v={youtube_id}" + (f"&t={ms // 1000}s" if ms else "")


def page(total: int, limite: int, decalage: int, resultats: list[dict]) -> dict:
    return {"total": total, "limite": limite, "decalage": decalage, "resultats": resultats}


def _bornes(limite: int, decalage: int) -> tuple[int, int]:
    return max(1, min(limite, LIMITE_MAX)), max(0, decalage)


def _cid(conn: sqlite3.Connection, collectivite: str | None) -> int:
    r = conn.execute("SELECT id FROM collectivite WHERE slug = ?", (collectivite or DEFAUT,)).fetchone()
    if r is None:
        raise Introuvable(f"collectivité inconnue : {collectivite} (voir la liste des collectivités)")
    return r[0]


def _slug(conn: sqlite3.Connection, cid: int) -> str:
    return conn.execute("SELECT slug FROM collectivite WHERE id = ?", (cid,)).fetchone()[0]


def lien(slug: str, chemin: str) -> str:
    """Page de la plateforme : https://conseils-ouverts.org/#/<collectivité>/<chemin>."""
    return f"{SITE}/#/{slug}/{chemin}"


def collectivites(conn) -> list[dict]:
    return _rows(conn.execute("""
        SELECT c.slug, c.nom, c.nature, c.ville, c.assemblee, c.depuis,
               (SELECT count(*) FROM seance s WHERE s.collectivite_id = c.id) AS nb_seances,
               (SELECT count(*) FROM deliberation d WHERE d.collectivite_id = c.id) AS nb_deliberations,
               (SELECT max(s.date) FROM seance s WHERE s.collectivite_id = c.id) AS derniere_seance
        FROM collectivite c ORDER BY c.id"""))


def _seance_id(conn: sqlite3.Connection, date: str, instance: str = "conseil", cid: int = 1) -> dict:
    s = _row(conn.execute("SELECT id, url_agora FROM seance WHERE date = ? AND instance = ? AND collectivite_id = ?",
                          (date, instance, cid)))
    if s is None:
        raise Introuvable(f"aucune séance « {instance} » le {date}")
    return s


def _pv(conn: sqlite3.Connection, seance_id: int) -> dict | None:
    return _row(conn.execute("SELECT d.url_source, s.url_agora FROM document d JOIN seance s ON s.id = d.seance_id "
                             "WHERE d.seance_id = ? AND d.type = 'pv'", (seance_id,)))


def _pv_source(pv: dict | None, page_pv: int | None) -> str | None:
    """Lien vers le PDF officiel du PV (Agora), à la page citée quand on la connaît."""
    if not pv:
        return None
    url = lien_document(pv["url_source"], pv["url_agora"])
    if url != source_url(pv["url_source"]):
        return url          # page de la séance (portail Arcade) : pas d'ancre de page
    return url + (f"#page={page_pv}" if page_pv else "")


# --- Séances -----------------------------------------------------------------------------------

def seances(conn, annee: int | None = None, instance: str | None = None,
            limite: int = 50, decalage: int = 0, collectivite: str | None = None) -> dict:
    limite, decalage = _bornes(limite, decalage)
    where, params = ["s.collectivite_id = ?"], [_cid(conn, collectivite)]
    if annee:
        where.append("substr(s.date, 1, 4) = ?")
        params.append(str(annee))
    if instance:
        where.append("s.instance = ?")
        params.append(instance)
    w = " AND ".join(where)
    total = conn.execute(f"SELECT count(*) FROM seance s WHERE {w}", params).fetchone()[0]
    res = _rows(conn.execute(f"""
        SELECT s.date, s.instance, s.titre, n.niveau, s.debut, s.fin, s.url_agora,
               (SELECT count(*) FROM deliberation d WHERE d.seance_id = s.id) AS nb_deliberations,
               (SELECT count(*) FROM scrutin x WHERE x.seance_id = s.id) AS nb_scrutins,
               (SELECT count(*) FROM intervention i JOIN section se ON se.id = i.section_id
                WHERE se.seance_id = s.id AND i.type = 'parole') AS nb_prises_de_parole,
               (SELECT group_concat(v.youtube_id) FROM video v WHERE v.seance_id = s.id) AS videos
        FROM seance s JOIN seance_niveau n ON n.seance_id = s.id WHERE {w}
        ORDER BY s.date DESC LIMIT ? OFFSET ?""", [*params, limite, decalage]))
    for s in res:
        s["videos"] = [youtube(v) for v in (s["videos"] or "").split(",") if v]
    return page(total, limite, decalage, res)


NIVEAUX = {1: "ordre du jour et vidéo", 2: "délibérations et compte-rendu", 3: "procès-verbal"}


def seance(conn, date: str, instance: str = "conseil", collectivite: str | None = None) -> dict:
    cid = _cid(conn, collectivite)
    sid = _seance_id(conn, date, instance, cid)["id"]
    s = _row(conn.execute("SELECT s.id, s.date, s.instance, s.titre, s.debut, s.fin, s.url_agora, s.informations, "
                          "n.niveau FROM seance s JOIN seance_niveau n ON n.seance_id = s.id WHERE s.id = ?", (sid,)))
    s["niveau_libelle"] = NIVEAUX[s["niveau"]]
    s["videos"] = _rows(conn.execute("SELECT youtube_id, titre, partie, debut, duree_s, transcription FROM video "
                                     "WHERE seance_id = ? ORDER BY partie", (sid,)))
    for v in s["videos"]:
        v["url"] = youtube(v["youtube_id"])
    s["documents"] = _rows(conn.execute("SELECT type, titre, url_source, nb_pages FROM document WHERE seance_id = ? "
                                        "AND type IN ('ordre_du_jour', 'compte_rendu', 'pv') ORDER BY type", (sid,)))
    for doc in s["documents"]:
        doc["url"] = lien_document(doc["url_source"], s["url_agora"])
        doc["url_source"] = source_url(doc["url_source"])
    s["presences"] = dict(conn.execute("SELECT statut, count(*) FROM presence WHERE seance_id = ? GROUP BY statut",
                                       (sid,)).fetchall())
    s["sections"] = _rows(conn.execute("SELECT ordre, titre, partie, page_pv FROM section WHERE seance_id = ? "
                                       "ORDER BY ordre", (sid,)))
    s["nb_deliberations"] = conn.execute("SELECT count(*) FROM deliberation WHERE seance_id = ?", (sid,)).fetchone()[0]
    s["nb_scrutins"] = conn.execute("SELECT count(*) FROM scrutin WHERE seance_id = ?", (sid,)).fetchone()[0]
    s["moments_cles"] = moments(conn, "cles", date=date, instance=instance, limite=LIMITE_MAX,
                                collectivite=collectivite)["resultats"]
    s["collectivite"] = _slug(conn, cid)
    officielle = s.pop("url_agora")   # « agora » : ancien nom, gardé pour la compatibilité de l'API v1
    s["sources"] = {"officielle": officielle, "agora": officielle,
                    "plateforme": lien(s["collectivite"], f"seance/{s.pop('id')}")}
    return s


# --- Délibérations -----------------------------------------------------------------------------

def deliberations(conn, q: str | None = None, date: str | None = None, depuis: str | None = None,
                  jusqua: str | None = None, thematique: str | None = None, type_acte: str | None = None,
                  commission: str | None = None, statut: str | None = None, division: str | None = None,
                  limite: int = 50, decalage: int = 0, collectivite: str | None = None) -> dict:
    limite, decalage = _bornes(limite, decalage)
    cid = _cid(conn, collectivite)
    slug = _slug(conn, cid)
    where, params, join = ["d.collectivite_id = ?"], [cid], ""
    if fq := fts(q, conn):
        join = "JOIN recherche_deliberation f ON f.rowid = d.id"
        where.append("recherche_deliberation MATCH ?")
        params.append(fq)
    for cond, value in (("s.date = ?", date), ("s.date >= ?", depuis), ("s.date <= ?", jusqua),
                        ("d.statut = ?", statut), ("dd.libelle = ?", division), ("ta.slug = ?", type_acte)):
        if value:
            where.append(cond)
            params.append(value)
    if commission:
        where.append("d.commission LIKE ?")
        params.append(f"%{commission}%")
    if thematique:
        where.append("EXISTS (SELECT 1 FROM deliberation_thematique x JOIN thematique tx ON tx.id = x.thematique_id "
                     "WHERE x.deliberation_id = d.id AND tx.slug = ?)")
        params.append(thematique)
    base = f"""FROM deliberation d {join} JOIN seance s ON s.id = d.seance_id
        LEFT JOIN deliberation_division dd ON dd.deliberation_id = d.id
        LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
        LEFT JOIN thematique t ON t.id = dt.thematique_id
        LEFT JOIN classement c ON c.deliberation_id = d.id LEFT JOIN type_acte ta ON ta.id = c.type_acte_id
        WHERE {' AND '.join(where)}"""
    total = conn.execute(f"SELECT count(*) {base}", params).fetchone()[0]
    extrait = "snippet(recherche_deliberation, 3, '«', '»', ' … ', 16)" if join else "NULL"
    ordre, ordre_params = "s.date DESC, d.numero", []
    if join:   # paliers et poids des colonnes : voir moteur.py
        paliers, ordre_params = moteur.paliers("recherche_deliberation", moteur.requete(q, conn), titre="titre")
        ordre = ", ".join([*paliers, "bm25(recherche_deliberation, 5, 10, 2, 1)", ordre])
    res = _rows(conn.execute(f"""
        SELECT d.numero, d.titre, s.date AS seance, d.commission, d.statut, d.resultat, d.rapporteur,
               t.slug AS thematique, ta.slug AS type_acte, c.source AS classement, dd.libelle AS division,
               (SELECT montant FROM impact i WHERE i.deliberation_id = d.id) AS montant_engage,
               {extrait} AS extrait
        {base} ORDER BY {ordre} LIMIT ? OFFSET ?""", [*params, *ordre_params, limite, decalage]))
    for d in res:
        d["sources"] = {"plateforme": lien(slug, f"deliberation/{quote(d['numero'], safe='')}")}
    return page(total, limite, decalage, res)


def _groupes_scrutin(conn, scrutin_id: int) -> list[dict]:
    """Décompte par groupe : tableau du PV, sinon recalculé depuis les votes nominatifs."""
    g = _rows(conn.execute("""SELECT g.nom AS groupe, sg.position, sg.pour, sg.contre, sg.abstention,
                                     sg.ne_prend_pas_part FROM scrutin_groupe sg JOIN groupe g ON g.id = sg.groupe_id
                              WHERE sg.scrutin_id = ? ORDER BY sg.pour + sg.contre + sg.abstention DESC""", (scrutin_id,)))
    return g or _rows(conn.execute("""
        SELECT coalesce(g.nom, 'inconnu') AS groupe, NULL AS position,
               sum(v.position = 'pour') AS pour, sum(v.position = 'contre') AS contre,
               sum(v.position = 'abstention') AS abstention, sum(v.position = 'ne_prend_pas_part') AS ne_prend_pas_part
        FROM vote v LEFT JOIN groupe g ON g.id = v.groupe_id WHERE v.scrutin_id = ? GROUP BY g.nom
        ORDER BY count(*) DESC""", (scrutin_id,)))


def _video_scrutin(conn, scrutin_id: int) -> str | None:
    r = _row(conn.execute("SELECT v.youtube_id, sv.instant_ms FROM scrutin_video sv JOIN video v ON v.id = sv.video_id "
                          "WHERE sv.scrutin_id = ?", (scrutin_id,)))
    return youtube(r["youtube_id"], r["instant_ms"]) if r else None


def deliberation(conn, numero: str, debat_max: int = 60, collectivite: str | None = None) -> dict:
    cid = _cid(conn, collectivite)
    d = _row(conn.execute("""
        SELECT d.id, d.seance_id, d.numero, d.titre, s.date AS seance, s.instance, d.publication, d.rubrique,
               d.communes, d.date_publication, d.commission, d.delegation, d.direction, d.rapporteur,
               d.debattue, d.resultat, d.statut, d.section_id, dd.division, dd.libelle AS division_libelle,
               ta.slug AS type_acte, c.source AS classement_source
        FROM deliberation d JOIN seance s ON s.id = d.seance_id
        LEFT JOIN deliberation_division dd ON dd.deliberation_id = d.id
        LEFT JOIN classement c ON c.deliberation_id = d.id LEFT JOIN type_acte ta ON ta.id = c.type_acte_id
        WHERE d.numero = ? AND d.collectivite_id = ?""", (numero, cid)))
    if d is None:
        raise Introuvable(f"délibération {numero} inconnue")
    d["collectivite"] = _slug(conn, cid)
    did, sid, section = d.pop("id"), d.pop("seance_id"), d.pop("section_id")
    pv = _pv(conn, sid)
    d["thematiques"] = _rows(conn.execute("""SELECT t.slug, t.libelle, dt.principale FROM deliberation_thematique dt
        JOIN thematique t ON t.id = dt.thematique_id WHERE dt.deliberation_id = ? ORDER BY dt.principale DESC""", (did,)))
    d["impact"] = _row(conn.execute("SELECT montant, montant_extrait, nb_articles, symbolique, axes FROM impact "
                                    "WHERE deliberation_id = ?", (did,)))
    if d["impact"]:
        d["impact"]["axes"] = json.loads(d["impact"]["axes"])
    d["articles_presse"] = _rows(conn.execute("SELECT titre, media, url, publie_le FROM article WHERE deliberation_id = ? "
                                              "ORDER BY publie_le", (did,)))
    d["documents"] = _rows(conn.execute("SELECT type, titre, url_source, nb_pages, (SELECT url_agora FROM seance "
                                        "WHERE id = seance_id) AS page FROM document "
                                        "WHERE deliberation_id = ? ORDER BY type DESC", (did,)))
    for doc in d["documents"]:
        doc["url"] = lien_document(doc["url_source"], doc.pop("page"))
        doc["url_source"] = source_url(doc["url_source"])
    texte = _row(conn.execute("SELECT texte FROM document WHERE deliberation_id = ? AND type = 'deliberation'", (did,)))
    d["texte_extrait"] = (texte or {}).get("texte", "")[:4000] or None
    d["scrutins"] = []
    for s in _rows(conn.execute("""SELECT x.id, x.objet, x.horodatage, x.resultat, x.votants, x.pour, x.contre,
                                          x.abstention, x.ne_prend_pas_part, x.page_pv, sd.libelle AS division
                                   FROM scrutin x LEFT JOIN scrutin_division sd ON sd.scrutin_id = x.id
                                   WHERE x.deliberation_id = ? ORDER BY x.ordre""", (did,))):
        s["groupes"] = _groupes_scrutin(conn, s["id"])
        s["nb_votes_nominatifs"] = conn.execute("SELECT count(*) FROM vote WHERE scrutin_id = ?", (s["id"],)).fetchone()[0]
        s["sources"] = {"pv": _pv_source(pv, s["page_pv"]), "video": _video_scrutin(conn, s["id"])}
        d["scrutins"].append(s)
    debat = _rows(conn.execute("""
        SELECT i.orateur, e.id AS elu_id, i.texte, i.page_pv, v.youtube_id, iv.debut_ms
        FROM intervention i LEFT JOIN elu e ON e.id = i.elu_id
        LEFT JOIN intervention_video iv ON iv.intervention_id = i.id LEFT JOIN video v ON v.id = iv.video_id
        WHERE i.section_id = ? AND i.type = 'parole' ORDER BY i.ordre""", (section,))) if section else []
    d["debat"] = {"nb_prises_de_parole": len(debat), "prises_de_parole": [
        {"orateur": i["orateur"], "elu_id": i["elu_id"], "texte": i["texte"],
         "sources": {"pv": _pv_source(pv, i["page_pv"]), "video": youtube(i["youtube_id"], i["debut_ms"])}}
        for i in debat[:debat_max]]}
    d["sources"] = {"plateforme": lien(d["collectivite"], f"deliberation/{quote(numero, safe='')}"),
                    "officielle": next((x["url_source"] for x in d["documents"] if x["type"] == "deliberation"), None)}
    d["sources"]["agora"] = d["sources"]["officielle"]   # ancien nom, gardé pour la compatibilité
    return d


def scrutin(conn, scrutin_id: int) -> dict:
    s = _row(conn.execute("""SELECT x.id, x.objet, x.horodatage, x.resultat, x.mode, x.majorite, x.votants,
                                    x.voix_exprimees, x.pour, x.contre, x.abstention, x.ne_prend_pas_part, x.non_votant,
                                    x.page_pv, x.seance_id, se.date AS seance, d.numero AS deliberation
                             FROM scrutin x JOIN seance se ON se.id = x.seance_id
                             LEFT JOIN deliberation d ON d.id = x.deliberation_id WHERE x.id = ?""", (scrutin_id,)))
    if s is None:
        raise Introuvable(f"scrutin {scrutin_id} inconnu")
    s["groupes"] = _groupes_scrutin(conn, scrutin_id)
    s["votes"] = _rows(conn.execute("""
        SELECT e.id AS elu_id, e.prenom, e.nom, g.nom AS groupe, v.position, v.voix,
               m.prenom || ' ' || m.nom AS par_procuration_de
        FROM vote v JOIN elu e ON e.id = v.elu_id LEFT JOIN groupe g ON g.id = v.groupe_id
        LEFT JOIN elu m ON m.id = v.mandataire_id WHERE v.scrutin_id = ? ORDER BY g.nom, e.nom""", (scrutin_id,)))
    s["sources"] = {"pv": _pv_source(_pv(conn, s.pop("seance_id")), s["page_pv"]), "video": _video_scrutin(conn, scrutin_id)}
    return s


# --- Débats et transcription -------------------------------------------------------------------

def interventions(conn, q: str | None = None, date: str | None = None, elu_id: int | None = None,
                  depuis: str | None = None, jusqua: str | None = None, limite: int = 20, decalage: int = 0,
                  collectivite: str | None = None) -> dict:
    """Prises de parole des PV (verbatim officiel, avec l'orateur)."""
    limite, decalage = _bornes(limite, decalage)
    where, params, join = ["i.type = 'parole'"], [], ""
    if elu_id is None or collectivite:    # un élu appartient à une seule collectivité
        where.append("se.collectivite_id = ?")
        params.append(_cid(conn, collectivite))
    if fq := fts(q, conn):
        join = "JOIN recherche_intervention f ON f.rowid = i.id"
        where.append("recherche_intervention MATCH ?")
        params.append(fq)
    for cond, value in (("se.date = ?", date), ("i.elu_id = ?", elu_id), ("se.date >= ?", depuis),
                        ("se.date <= ?", jusqua)):
        if value is not None:
            where.append(cond)
            params.append(value)
    base = f"""FROM intervention i {join} JOIN section sec ON sec.id = i.section_id JOIN seance se ON se.id = sec.seance_id
               WHERE {' AND '.join(where)}"""
    total = conn.execute(f"SELECT count(*) {base}", params).fetchone()[0]
    extrait = "snippet(recherche_intervention, 0, '«', '»', ' … ', 30)" if join else "substr(i.texte, 1, 400)"
    ordre = "bm25(recherche_intervention)" if join else "se.date DESC, i.ordre"
    res = _rows(conn.execute(f"""
        SELECT se.date AS seance, sec.titre AS point, i.orateur, i.elu_id, {extrait} AS extrait,
               length(i.texte) AS longueur, i.page_pv, se.id AS sid,
               (SELECT v.youtube_id FROM intervention_video iv JOIN video v ON v.id = iv.video_id
                WHERE iv.intervention_id = i.id) AS youtube_id,
               (SELECT iv.debut_ms FROM intervention_video iv WHERE iv.intervention_id = i.id) AS debut_ms
        {base} ORDER BY {ordre} LIMIT ? OFFSET ?""", [*params, limite, decalage]))
    pvs: dict[int, dict | None] = {}
    for r in res:
        sid = r.pop("sid")
        pv = pvs.setdefault(sid, _pv(conn, sid))
        r["sources"] = {"pv": _pv_source(pv, r.pop("page_pv")), "video": youtube(r.pop("youtube_id"), r.pop("debut_ms"))}
    return page(total, limite, decalage, res)


def transcription(conn, date: str, instance: str = "conseil", debut_s: int = 0, duree_s: int = 600,
                  q: str | None = None, limite: int = 50, collectivite: str | None = None) -> dict:
    """Texte horodaté de la vidéo (transcription automatique) : un passage, ou les passages
    qui contiennent `q`."""
    sid = _seance_id(conn, date, instance, _cid(conn, collectivite))["id"]
    limite = max(1, min(limite, LIMITE_MAX))
    if fq := fts(q, conn):
        res = _rows(conn.execute("""
            SELECT v.youtube_id, v.partie, st.debut_ms, st.fin_ms, st.texte FROM recherche_sous_titre f
            JOIN sous_titre st ON st.id = f.rowid JOIN video v ON v.id = st.video_id
            WHERE recherche_sous_titre MATCH ? AND v.seance_id = ? ORDER BY v.partie, st.debut_ms LIMIT ?""",
                                 (fq, sid, limite)))
    else:
        res = _rows(conn.execute("""
            SELECT v.youtube_id, v.partie, st.debut_ms, st.fin_ms, st.texte FROM sous_titre st
            JOIN video v ON v.id = st.video_id WHERE v.seance_id = ? AND st.debut_ms >= ? AND st.debut_ms < ?
            ORDER BY v.partie, st.debut_ms""", (sid, debut_s * 1000, (debut_s + duree_s) * 1000)))
    for r in res:
        r["video"] = youtube(r.pop("youtube_id"), r["debut_ms"])
    origine = _row(conn.execute("SELECT group_concat(DISTINCT transcription) AS t FROM video WHERE seance_id = ?", (sid,)))
    return {"seance": date, "origine": origine["t"], "avertissement": "transcription automatique, sans nom "
            "d'orateur et avec des erreurs possibles : citer le PV pour les propos d'un élu", "lignes": res}


# --- Élus et groupes ---------------------------------------------------------------------------

def _groupe_a_date(conn, elu_id: int, date: str | None = None) -> dict | None:
    return _row(conn.execute("""
        SELECT gp.id, gp.nom, gp.majorite, m.periode FROM appartenance a
        JOIN groupe_politique gp ON gp.id = a.groupe_politique_id JOIN mandat m ON m.id = gp.mandat_id
        WHERE a.elu_id = ? AND (? IS NULL OR (coalesce(a.de, m.installation) <= ? AND (a.a IS NULL OR a.a > ?)))
        ORDER BY coalesce(a.de, m.installation) DESC LIMIT 1""", (elu_id, date, date, date)))


def elus(conn, q: str | None = None, mandat: str | None = None, groupe_id: int | None = None,
         limite: int = 50, decalage: int = 0, collectivite: str | None = None) -> dict:
    limite, decalage = _bornes(limite, decalage)
    where, params = ["e.collectivite_id = ?"], [_cid(conn, collectivite)]
    if q:
        where.append("(e.nom || ' ' || e.prenom LIKE ? OR e.prenom || ' ' || e.nom LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    if mandat or groupe_id:
        where.append("""EXISTS (SELECT 1 FROM appartenance a JOIN groupe_politique gp ON gp.id = a.groupe_politique_id
                        JOIN mandat m ON m.id = gp.mandat_id WHERE a.elu_id = e.id AND (? IS NULL OR m.periode = ?)
                        AND (? IS NULL OR gp.id = ?))""")
        params += [mandat, mandat, groupe_id, groupe_id]
    w = " AND ".join(where)
    total = conn.execute(f"SELECT count(*) FROM elu e WHERE {w}", params).fetchone()[0]
    res = _rows(conn.execute(f"""
        SELECT e.id, e.civilite, e.prenom, e.nom,
               (SELECT count(*) FROM presence p WHERE p.elu_id = e.id) AS nb_seances,
               (SELECT count(*) FROM intervention i WHERE i.elu_id = e.id AND i.type = 'parole') AS nb_prises_de_parole
        FROM elu e WHERE {w} ORDER BY e.nom, e.prenom LIMIT ? OFFSET ?""", [*params, limite, decalage]))
    for e in res:
        e["groupe_actuel"] = _groupe_a_date(conn, e["id"])
    return page(total, limite, decalage, res)


def elu(conn, elu_id: int) -> dict:
    e = _row(conn.execute("SELECT e.id, e.civilite, e.prenom, e.nom, c.slug AS collectivite FROM elu e "
                          "JOIN collectivite c ON c.id = e.collectivite_id WHERE e.id = ?", (elu_id,)))
    if e is None:
        raise Introuvable(f"élu {elu_id} inconnu")
    e["groupes"] = _rows(conn.execute("""
        SELECT gp.id AS groupe_id, gp.nom AS groupe, gp.majorite, m.periode AS mandat, a.de, a.a, a.precision,
               a.circonscription, a.note, a.sources
        FROM appartenance a JOIN groupe_politique gp ON gp.id = a.groupe_politique_id JOIN mandat m ON m.id = gp.mandat_id
        WHERE a.elu_id = ? ORDER BY coalesce(a.de, m.installation)""", (elu_id,)))
    for g in e["groupes"]:
        g["sources"] = json.loads(g["sources"] or "[]")
    e["presences"] = dict(conn.execute("SELECT statut, count(*) FROM presence WHERE elu_id = ? GROUP BY statut",
                                       (elu_id,)).fetchall())
    e["nb_prises_de_parole"] = conn.execute("SELECT count(*) FROM intervention WHERE elu_id = ? AND type = 'parole'",
                                            (elu_id,)).fetchone()[0]
    e["votes"] = dict(conn.execute("SELECT position, count(*) FROM vote WHERE elu_id = ? GROUP BY position",
                                   (elu_id,)).fetchall())
    e["rapporteur_de"] = conn.execute("SELECT count(*) FROM deliberation WHERE rapporteur_elu_id = ?",
                                      (elu_id,)).fetchone()[0]
    e["sources"] = {"plateforme": lien(e["collectivite"], f"elu/{elu_id}")}
    return e


def votes_elu(conn, elu_id: int, position: str | None = None, depuis: str | None = None,
              jusqua: str | None = None, q: str | None = None, limite: int = 50, decalage: int = 0) -> dict:
    """Votes nominatifs d'un élu (PV à partir de 2024 ; avant, seuls les décomptes par groupe existent)."""
    limite, decalage = _bornes(limite, decalage)
    where, params = ["v.elu_id = ?"], [elu_id]
    for cond, value in (("v.position = ?", position), ("se.date >= ?", depuis), ("se.date <= ?", jusqua)):
        if value:
            where.append(cond)
            params.append(value)
    if q:
        where.append("x.objet LIKE ?")
        params.append(f"%{q}%")
    base = f"""FROM vote v JOIN scrutin x ON x.id = v.scrutin_id JOIN seance se ON se.id = x.seance_id
               LEFT JOIN deliberation d ON d.id = x.deliberation_id LEFT JOIN groupe g ON g.id = v.groupe_id
               WHERE {' AND '.join(where)}"""
    total = conn.execute(f"SELECT count(*) {base}", params).fetchone()[0]
    res = _rows(conn.execute(f"""SELECT se.date AS seance, x.id AS scrutin_id, x.objet, d.numero AS deliberation,
                                        v.position, g.nom AS groupe, x.resultat
                                 {base} ORDER BY se.date DESC, x.ordre LIMIT ? OFFSET ?""", [*params, limite, decalage]))
    return page(total, limite, decalage, res)


def groupes(conn, mandat: str | None = None, collectivite: str | None = None) -> list[dict]:
    res = _rows(conn.execute("""
        SELECT gp.id, gp.nom, m.periode AS mandat, gp.majorite, gp.orientation, gp.famille_politique, gp.statut,
               gp.president, (SELECT count(*) FROM appartenance a WHERE a.groupe_politique_id = gp.id) AS nb_membres,
               (SELECT count(*) FROM appartenance a WHERE a.groupe_politique_id = gp.id AND a.a IS NULL) AS nb_membres_fin
        FROM groupe_politique gp JOIN mandat m ON m.id = gp.mandat_id
        WHERE m.collectivite_id = ? AND (? IS NULL OR m.periode = ?) ORDER BY m.installation DESC, nb_membres DESC""",
                             (_cid(conn, collectivite), mandat, mandat)))
    return res


def groupe(conn, groupe_id: int) -> dict:
    g = _row(conn.execute("""SELECT gp.*, m.periode AS mandat FROM groupe_politique gp JOIN mandat m ON m.id = gp.mandat_id
                             WHERE gp.id = ?""", (groupe_id,)))
    if g is None:
        raise Introuvable(f"groupe {groupe_id} inconnu")
    g.pop("mandat_id")
    g["noms_dans_les_pv"] = [r[0] for r in conn.execute(
        "SELECT g.nom FROM groupe_correspondance c JOIN groupe g ON g.id = c.groupe_id WHERE c.groupe_politique_id = ?",
        (groupe_id,))]
    g["membres"] = _rows(conn.execute("""SELECT e.id AS elu_id, e.prenom, e.nom, a.de, a.a, a.precision, a.circonscription
                                         FROM appartenance a JOIN elu e ON e.id = a.elu_id
                                         WHERE a.groupe_politique_id = ? ORDER BY e.nom""", (groupe_id,)))
    return g


def mandats(conn, collectivite: str | None = None) -> list[dict]:
    return _rows(conn.execute("SELECT periode, installation, fin, president, parti_president, majorite FROM mandat "
                              "WHERE collectivite_id = ? ORDER BY installation", (_cid(conn, collectivite),)))


# --- Référentiels, moments, recherche ----------------------------------------------------------

def thematiques(conn) -> dict:
    return {"thematiques": _rows(conn.execute("SELECT slug, libelle, description FROM thematique ORDER BY ordre")),
            "types_acte": _rows(conn.execute("SELECT slug, libelle FROM type_acte ORDER BY ordre")),
            "avertissement": "classement relu à la main pour quelques séances (champ « classement » : manuel), "
                             "fait par un modèle de langue pour les autres (modele-de-langue, thème juste "
                             "environ 9 fois sur 10)"}


def moments(conn, type_: str = "cles", date: str | None = None, instance: str = "conseil",
            depuis: str | None = None, jusqua: str | None = None, limite: int = 50, decalage: int = 0,
            collectivite: str | None = None) -> dict:
    """Moments clés (décisions à impact : budget, presse, enjeu démocratique) ou moments
    « crousti » (échanges vifs, réactions de la salle, mises en cause)."""
    limite, decalage = _bornes(limite, decalage)
    where, params = ["se.instance = ?", "se.collectivite_id = ?"], [instance, _cid(conn, collectivite)]
    for cond, value in (("se.date = ?", date), ("se.date >= ?", depuis), ("se.date <= ?", jusqua)):
        if value:
            where.append(cond)
            params.append(value)
    w = " AND ".join(where)
    if type_ == "cles":
        base = f"""FROM moment_cle m JOIN seance se ON se.id = m.seance_id JOIN deliberation d ON d.id = m.deliberation_id
                   LEFT JOIN impact i ON i.deliberation_id = d.id LEFT JOIN video v ON v.id = m.video_id WHERE {w}"""
        cols = "se.date AS seance, m.titre, d.numero AS deliberation, m.axes, i.montant, i.nb_articles, m.source"
    else:
        base = f"""FROM moment m JOIN seance se ON se.id = m.seance_id LEFT JOIN video v ON v.id = m.video_id WHERE {w}"""
        cols = "se.date AS seance, m.titre, m.type, m.score, m.page_pv, m.source"
    total = conn.execute(f"SELECT count(*) {base}", params).fetchone()[0]
    res = _rows(conn.execute(f"SELECT {cols}, v.youtube_id, m.debut_ms {base} ORDER BY se.date DESC, m.debut_ms "
                             f"LIMIT ? OFFSET ?", [*params, limite, decalage]))
    for r in res:
        if "axes" in r:
            r["axes"] = json.loads(r["axes"])
        r["video"] = youtube(r.pop("youtube_id"), r.pop("debut_ms"))
    return page(total, limite, decalage, res)


def recherche(conn, q: str, limite: int = 10, collectivite: str | None = None) -> dict:
    """Recherche plein texte dans les trois sources : délibérations, débats du PV, vidéos."""
    limite = max(1, min(limite, 50))
    if not fts(q):
        return {"q": q, "deliberations": [], "debats": [], "videos": []}
    return {"q": q,
            "deliberations": deliberations(conn, q=q, limite=limite, collectivite=collectivite)["resultats"],
            "debats": interventions(conn, q=q, limite=limite, collectivite=collectivite)["resultats"],
            "videos": _rows(conn.execute("""
                SELECT se.date AS seance, v.youtube_id, st.debut_ms, snippet(recherche_sous_titre, 0, '«', '»', ' … ', 20) AS extrait
                FROM recherche_sous_titre f JOIN sous_titre st ON st.id = f.rowid JOIN video v ON v.id = st.video_id
                JOIN seance se ON se.id = v.seance_id WHERE recherche_sous_titre MATCH ? AND se.collectivite_id = ?
                ORDER BY bm25(recherche_sous_titre) LIMIT ?""", (fts(q, conn), _cid(conn, collectivite), limite)))}


def statistiques(conn, collectivite: str | None = None) -> dict:
    cid = _cid(conn, collectivite)
    one = lambda sql: conn.execute(sql, (cid,)).fetchone()[0]  # noqa: E731
    return {
        "collectivite": conn.execute("SELECT nom FROM collectivite WHERE id = ?", (cid,)).fetchone()[0],
        "seances": one("SELECT count(*) FROM seance WHERE collectivite_id = ?"),
        "periode": list(conn.execute("SELECT min(date), max(date) FROM seance WHERE collectivite_id = ?",
                                     (cid,)).fetchone()),
        "deliberations": one("SELECT count(*) FROM deliberation WHERE collectivite_id = ?"),
        "prises_de_parole": one("SELECT count(*) FROM intervention i JOIN section x ON x.id = i.section_id "
                                "JOIN seance s ON s.id = x.seance_id WHERE i.type = 'parole' AND s.collectivite_id = ?"),
        "scrutins": one("SELECT count(*) FROM scrutin x JOIN seance s ON s.id = x.seance_id WHERE s.collectivite_id = ?"),
        "votes_nominatifs": one("SELECT count(*) FROM vote v JOIN scrutin x ON x.id = v.scrutin_id "
                                "JOIN seance s ON s.id = x.seance_id WHERE s.collectivite_id = ?"),
        "elus": one("SELECT count(*) FROM elu WHERE collectivite_id = ?"),
        "heures_de_video": round(one("SELECT coalesce(sum(v.duree_s), 0) FROM video v JOIN seance s ON s.id = v.seance_id "
                                     "WHERE s.collectivite_id = ?") / 3600),
        "mandats": mandats(conn, collectivite),
    }
