"""Étape 2 — Import : la séance, ses délibérations, ses documents et ses vidéos en base.

Selon ce qui est publié (et le niveau demandé) :
    1  ordre du jour → projets de délibération (publication = 'ordre_du_jour') : numéro, titre,
       rubrique de la programmation, commission, délégation, direction ;
    2  page de la séance et PDF des délibérations → délibérations publiées (publication =
       'agora') : titre définitif, date de publication, texte ; en-tête du PDF : commission,
       communes, rapporteur, service ; liste d'appel (présences, source 'deliberation').

Rien n'est effacé : un champ déjà renseigné (par un niveau précédent ou par le PV) est gardé,
sauf le titre et la date de publication, qui suivent Agora. L'étape peut être relancée seule.
Un PDF déjà lu puis supprimé (étape 11) n'est relu qu'avec --force (outils/documents.py).
"""

import json

from ..flux import Contexte, EtapeIgnoree
from ..outils import db, documents
from ..outils.elus import completer_groupes, elu_id
from ..outils.pdf import open_pdf, page_text
from ..outils.reseau import sha256_of
from ..sources import agora, deliberation, ordre_du_jour, youtube
from ..sources.pv.noms import parse_entry

TITRE = "Import (séance, délibérations, documents)"


def _fill(conn, delib_id: int, values: dict) -> None:
    """Renseigne les champs encore vides (COALESCE : l'existant l'emporte)."""
    values = {k: v for k, v in values.items() if v}
    if values:
        sets = ", ".join(f"{k} = COALESCE({k}, ?)" for k in values)
        conn.execute(f"UPDATE deliberation SET {sets} WHERE id = ?", (*values.values(), delib_id))


def executer(ctx: Contexte) -> str:
    if not ctx.collectivite.historique:
        from . import generique
        return generique.importer(ctx)
    src = ctx.dossier
    manifest_path = src / "manifeste.json"
    if not manifest_path.exists():
        raise EtapeIgnoree("sources absentes (étape 1 « sources » à lancer)")
    manifest = json.loads(manifest_path.read_text())
    conn, settings = ctx.conn, ctx.settings
    jour = ctx.date.isoformat()
    page = None
    if ctx.niveau >= 2 and (src / "agora.html").exists():
        page = agora.parse_seance_page((src / "agora.html").read_text(), manifest["url"])
    bilan = []

    with conn:
        seance_id = db.upsert(conn, "seance", {"collectivite_id": ctx.collectivite.id, "instance": ctx.instance,
                                               "date": ctx.date.isoformat()}, {
            "titre": (page and page.titre) or manifest["titre"], "url_agora": manifest["url"],
        })
        delib_ids = dict(conn.execute("SELECT numero, id FROM deliberation WHERE seance_id = ?", (seance_id,)))

        # Niveau 1 : projets de l'ordre du jour.
        if odj := documents.obtenir(ctx, "ordre_du_jour.pdf"):
            rapports = ordre_du_jour.parse(odj)
            for r in rapports:
                if r.numero not in delib_ids:
                    delib_ids[r.numero] = db.insert(conn, "deliberation", {
                        "seance_id": seance_id, "collectivite_id": ctx.collectivite.id,
                        "numero": r.numero, "titre": r.titre,
                        "publication": "ordre_du_jour"})
                _fill(conn, delib_ids[r.numero], {"rubrique": r.rubrique, "commission": r.commission,
                                                  "delegation": r.delegation, "direction": r.direction})
            bilan.append(f"{len(rapports)} rapports à l'ordre du jour")

        # Niveau 2 : délibérations publiées.
        if page and page.deliberations:
            conn.execute("UPDATE seance SET informations = ? WHERE id = ?", (page.informations, seance_id))
            retires = agora.numeros_retires(page.informations)
            for d in page.deliberations:
                delib_ids[d.numero] = db.upsert(conn, "deliberation", {"collectivite_id": ctx.collectivite.id,
                                                                       "numero": d.numero}, {
                    "seance_id": seance_id, "titre": d.titre, "publication": "agora",
                    "date_publication": d.date_publication.isoformat() if d.date_publication else None,
                })
                if d.numero in retires:
                    conn.execute("UPDATE deliberation SET statut = 'retiree' WHERE id = ?", (delib_ids[d.numero],))
            bilan.append(f"{len(page.deliberations)} délibérations publiées")

        n_docs = 0
        appel = None
        for d in manifest["documents"]:
            if d["type"] in ("deliberation", "annexe", "compte_rendu") and ctx.niveau < 2:
                continue
            if d["type"] == "pv" and ctx.niveau < 3:
                continue
            path = documents.obtenir(ctx, d["fichier"]) or src / d["fichier"]
            values = {"seance_id": seance_id, "deliberation_id": delib_ids.get(d["numero"]),
                      "type": d["type"], "titre": d["titre"], "url_source": d["url"],
                      "recupere_le": d["recupere_le"]}
            if path.exists():      # sinon (PDF supprimé après traitement) : texte et empreinte gardés
                pdf = open_pdf(path)
                texte = None if d["type"] == "pv" else page_text(pdf)   # PV : découpé à l'étape 3
                values.update(sha256=sha256_of(path), taille=path.stat().st_size, nb_pages=pdf.page_count,
                              texte=texte)
                if d["type"] == "deliberation" and d["numero"] in delib_ids:
                    head = deliberation.parse(page_text(pdf, 0, 2))
                    _fill(conn, delib_ids[d["numero"]], {
                        "commission": head.commission, "communes": head.communes,
                        "delegation": head.delegation, "direction": head.direction,
                        "rapporteur": head.rapporteur})
                    if head.rapporteur_nom:
                        rid = elu_id(conn, head.rapporteur_nom, head.rapporteur_prenom,
                                     civilite=head.rapporteur_civilite, jour=jour)
                        _fill(conn, delib_ids[d["numero"]], {"rapporteur_elu_id": rid})
                    appel = appel or head.appel
            db.upsert(conn, "document", {"fichier": settings.relative(path)}, values)
            n_docs += 1
        bilan.append(f"{n_docs} documents")

        # Liste d'appel (identique dans toutes les délibérations) : présences sans groupe ni
        # prénom, complétées ensuite par le PV.
        if appel:
            for a in appel:
                if not (parsed := parse_entry(a.entree)):
                    continue
                civ, init, nom = parsed
                eid = elu_id(conn, nom, initiale=init, civilite=civ, jour=jour)
                mid = None
                if a.mandataire and (pm := parse_entry(a.mandataire)):
                    mid = elu_id(conn, pm[2], initiale=pm[1], civilite=pm[0], jour=jour)
                conn.execute("""INSERT INTO presence (seance_id, elu_id, statut, mandataire_id, source)
                                VALUES (?, ?, ?, ?, 'deliberation')
                                ON CONFLICT (seance_id, elu_id) DO NOTHING""", (seance_id, eid, a.statut, mid))
            bilan.append(f"{len(appel)} élus à l'appel")
            completer_groupes(conn, ctx.date)

        video_dir = src / "video"
        for partie, v in enumerate(manifest.get("videos", []), 1):
            info_path = video_dir / f"{v['id']}.info.json"
            info = json.loads(info_path.read_text()) if info_path.exists() else {}
            start = youtube.broadcast_start(info) if info else None
            mp4 = video_dir / f"{v['id']}.mp4"
            duree = info.get("duration") or (youtube.duration(mp4) if mp4.exists() else None)
            db.upsert(conn, "video", {"youtube_id": v["id"]}, {
                "seance_id": seance_id, "titre": info.get("title") or v["titre"], "partie": partie,
                "debut": start.replace(tzinfo=None).isoformat() if start else None,
                "duree_s": duree, "origine": v.get("source"),
                "fichier": settings.relative(mp4) if mp4.exists() else None,
            })
        bilan.append(f"{len(manifest.get('videos', []))} vidéo(s)")
    return ", ".join(bilan)
