"""Étapes 1 et 2 pour les collectivités autres que la Métropole de Lyon : sources lues par
l'adaptateur de la collectivité (traitement/sources/adaptateurs/), puis import commun.

Étape 1 — sources (donnees/seances/<collectivité>/<instance>/<date>/) :
    manifeste.json        séance, délibérations (ce qu'en dit la source), documents, vidéos
    ordre_du_jour.pdf, compte_rendu.pdf, pv.pdf   quand la collectivité les publie
    deliberations/        <numéro>.pdf (sans les annexes, pour ménager le stockage) ; <numéro>.doc quand la
                          collectivité publie en Word (Ville de Lyon, 2020-2022), texte lu par catdoc
    video/                <id>.info.json et sous-titres (la vidéo elle-même n'est pas téléchargée :
                          elle est lue sur YouTube ; seule la Métropole de Lyon en garde une copie)

Étape 2 — import : séance, délibérations (titre, commission, rapporteur, résultat, vote publié),
documents (texte extrait), vidéos. Comme pour la Métropole, rien n'est effacé d'un passage à
l'autre ; le titre, le résultat et le statut suivent la source. Les PDF ne restent que le temps
du traitement (étape 11, outils/documents.py).

Le niveau de publication n'a pas cours ici : tout ce que la collectivité a publié est pris.
"""

import json
import logging
import re
import shutil
import subprocess
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from ..flux import Contexte, EtapeIgnoree
from ..outils import db, documents as pdfs, reseau
from ..outils.elus import elu_id
from ..outils.pdf import alleger, open_pdf, page_text
from ..outils.reseau import sha256_of
from ..outils.textes import espaces
from ..sources import adaptateurs, vodalys, youtube

log = logging.getLogger(__name__)
FICHIERS = {"ordre_du_jour": "ordre_du_jour.pdf", "pv": "pv.pdf", "compte_rendu": "compte_rendu.pdf"}
WORD = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"      # Word 97-2003 (.doc), lu par catdoc
YOUTUBE_ID = re.compile(r"(?:v=|youtu\.be/|embed/)([\w-]{11})")


def nom_fichier(numero: str) -> str:
    return re.sub(r"[^\w.-]", "_", numero) + ".pdf"


def texte_word(path: Path) -> str | None:
    """Texte d'une délibération en Word 97-2003 (catdoc : sudo apt install catdoc)."""
    try:
        r = subprocess.run(["catdoc", "-d", "utf-8", "-w", str(path)], capture_output=True, timeout=120, check=True)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("Texte illisible (%s) : %s", e, path.name)
        return None
    lignes = (espaces(l) for l in r.stdout.decode("utf-8", "replace").splitlines())
    return "\n".join(l for l in lignes if l) or None


def trouver_seance(ctx: Contexte, s) -> adaptateurs.SeanceSource:
    c = ctx.collectivite
    module = adaptateurs.module(c.adaptateur)
    toutes = module.seances(c, s)
    ref = next((r for r in toutes if r.date == ctx.date), None)
    if ref is None:
        raise EtapeIgnoree(f"séance du {ctx.date} absente des sources de {c.nom}")
    # Suites de séance (youtube.jours_suite) ; en texte, car ref est recopié dans le manifeste (JSON).
    ref.extra["dates_seances"] = [r.date.isoformat() for r in toutes]
    return ref


def _attente(path: Path) -> bool:
    """Document d'une page qui annonce que le vrai document n'est pas encore en ligne."""
    import pymupdf
    with pymupdf.open(path) as doc:
        return doc.page_count <= 1 and "pas encore disponible" in doc[0].get_text().lower()


def sources(ctx: Contexte) -> str:
    c = ctx.collectivite
    dest = ctx.dossier
    dest.mkdir(parents=True, exist_ok=True)
    force = ctx.options.get("force", False)
    s = reseau.session()
    manifest_path = dest / "manifeste.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}

    ref = trouver_seance(ctx, s)
    module = adaptateurs.module(c.adaptateur)
    delibs = module.deliberations(c, s, ref)        # complète parfois ref.documents
    documents = {d["fichier"]: d for d in manifest.get("documents", [])}

    def fetch(kind: str, url: str, path: Path, titre: str, numero: str | None = None) -> bool:
        for p in (path, path.with_suffix(".doc")):
            connu = documents.get(p.relative_to(dest).as_posix())
            if connu and connu.get("supprime_le") and not p.exists() and not force:
                connu.update(url=url, titre=titre)      # déjà lu puis supprimé (étape 11)
                return True
        if path.with_suffix(".doc").exists() and not force:
            path = path.with_suffix(".doc")             # Word, déjà téléchargé et pas encore lu
        try:
            if reseau.download(s, url, path, force) and path.read_bytes()[:4] == b"%PDF" and (gain := alleger(path)):
                log.info("%s allégé sans perte : %.0f Mo → %.0f Mo", path.name, gain[0] / 2**20, gain[1] / 2**20)
        except Exception as e:
            log.warning("Téléchargement impossible (%s) : %s", e, url)
            return False
        entete = path.read_bytes()[:8]
        if entete[:4] != b"%PDF" and kind == "deliberation" and entete == WORD and shutil.which("catdoc"):
            if path.suffix != ".doc":                   # Ville de Lyon, 2020-2022 : délibérations en Word
                path = path.replace(path.with_suffix(".doc"))
        elif entete[:4] != b"%PDF":
            log.warning("Pas un PDF, ignoré : %s", url)
            path.unlink()
            return False
        if kind == "pv" and _attente(path):     # Nantes : page « pas encore disponible » à la place du PV
            log.info("PV pas encore publié (page d'attente) : %s", url)
            path.unlink()
            documents.pop(path.relative_to(dest).as_posix(), None)
            return False
        documents[path.relative_to(dest).as_posix()] = {
            "type": kind, "numero": numero, "titre": titre, "url": url,
            "fichier": path.relative_to(dest).as_posix(),
            "recupere_le": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
        }
        return True

    bilan = []
    for doc in ref.documents:
        if doc.type in FICHIERS and fetch(doc.type, doc.url, dest / FICHIERS[doc.type], doc.titre):
            bilan.append({"ordre_du_jour": "ordre du jour", "pv": "PV", "compte_rendu": "CR"}[doc.type])
    n_pdf = sum(1 for d in delibs if d.url and fetch("deliberation", d.url, dest / "deliberations" / nom_fichier(d.numero),
                                                     d.titre, d.numero))
    bilan.append(f"{len(delibs)} délibérations ({n_pdf} PDF)")

    videos = _videos(ctx, ref, dest / "video", manifest)
    bilan.append(f"{len(videos)} vidéo(s)")
    manifest.update({
        "collectivite": c.slug, "instance": ctx.instance, "date": ctx.date.isoformat(), "titre": ref.titre,
        "url": ref.url, "seance": ref.manifeste(), "deliberations": [asdict(d) for d in delibs],
        "documents": list(documents.values()), "videos": videos,
        "telecharge_le": datetime.now().isoformat(timespec="seconds"),
    })
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return ", ".join(bilan)


def _videos(ctx: Contexte, ref, folder: Path, manifest: dict) -> list[dict]:
    c, cookies = ctx.collectivite, ctx.settings.cookies
    ids = ctx.options.get("video_ids")
    if ids:
        refs = [youtube.VideoRef(v, "") for v in ids]
    elif manifest.get("videos"):
        refs = [youtube.VideoRef(v["id"], v.get("titre") or "") for v in manifest["videos"]]
    elif ref.extra.get("youtube_ids"):          # vidéos trouvées par l'adaptateur (Nantes)
        refs = [youtube.VideoRef(v, "") for v in ref.extra["youtube_ids"]]
    elif ref.video_url and (m := YOUTUBE_ID.search(ref.video_url)):
        refs = [youtube.VideoRef(m.group(1), "")]
    elif c.vodalys:
        refs = [youtube.VideoRef(v.video_id, v.titre) for v in vodalys.seances_du(c.vodalys, ctx.date)]
    elif c.youtube:
        y = c.youtube
        refs = youtube.find_videos_chaine(ctx.date, y["chaine"], y["motif"],
                                          [y["onglet"]] if y.get("onglet") else None, cookies,
                                          youtube.jours_suite(ctx.date, [date.fromisoformat(d) for d in ref.extra.get("dates_seances") or []]))
    else:
        refs = []
    out = []
    for v in refs:
        if vodalys.est_vodalys(v.id):
            if info := _info_vodalys(v.id, folder):
                out.append({"id": v.id, "titre": info["titre"] or v.title, "source": "vodalys"})
            continue
        try:
            youtube.download(v.id, folder, cookies, with_video=False)    # métadonnées et sous-titres
        except Exception as e:
            if not (folder / f"{v.id}.info.json").exists():
                log.warning("Vidéo %s inaccessible (%s) : ignorée.", v.id, e)
                continue
        out.append({"id": v.id, "titre": v.title, "source": "youtube"})
    return out


def _info_vodalys(vid: str, folder: Path) -> dict | None:
    """Descripteur d'une vidéo Vodalys (titre, flux HLS, durée, chapitres), gardé dans video/<id>.info.json."""
    path = folder / f"{vid}.info.json"
    if path.exists():
        return json.loads(path.read_text())
    client, uid = vid.removeprefix(vodalys.PREFIXE).split("-", 1)
    s = reseau.session()
    try:
        info = vodalys.descripteur(s, client, uid)
    except Exception as e:
        log.warning("Vidéo %s inaccessible (%s) : ignorée.", vid, e)
        return None
    if not info["flux"]:
        log.warning("Vidéo %s : pas de flux à la demande chez Vodalys, ignorée.", vid)
        return None
    info |= {"source": "vodalys", "page": vodalys.page(vid), "duree_s": vodalys.duree(s, info["flux"])}
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
    return info


CIVILITES = {"madame": "Mme", "monsieur": "M.", "mme": "Mme", "m.": "M.", "mr": "M."}


def decouper_nom(texte: str) -> tuple[str | None, str, str] | None:
    """« Madame Johanna ROLLAND » → (Mme, Johanna, ROLLAND) ; « Gaëtan COGNARD » → (None, Gaëtan,
    COGNARD) ; « M. Bertrand MAES » → (M., Bertrand, MAES). Nom = mots en capitales."""
    mots = espaces(texte).split()
    civ = CIVILITES.get(mots[0].lower()) if mots else None
    if civ:
        mots = mots[1:]
    if not mots:
        return None
    nom = [m for m in mots if m.replace("-", "").replace("'", "").isupper() and len(m) > 1]
    prenom = [m for m in mots if m not in nom]
    if not nom:
        if len(mots) < 2:
            return None
        nom, prenom = mots[-1:], mots[:-1]
    nom_txt = " ".join(nom).title() if all(m.isupper() for m in nom) else " ".join(nom)
    return civ, " ".join(prenom), nom_txt


def importer(ctx: Contexte) -> str:
    src = ctx.dossier
    manifest_path = src / "manifeste.json"
    if not manifest_path.exists():
        raise EtapeIgnoree("sources absentes (étape 1 « sources » à lancer)")
    m = json.loads(manifest_path.read_text())
    conn, settings, c = ctx.conn, ctx.settings, ctx.collectivite
    jour = ctx.date.isoformat()
    bilan = []
    with conn:
        seance_id = db.upsert(conn, "seance", {"collectivite_id": c.id, "instance": ctx.instance, "date": jour},
                              {"titre": m["titre"], "url_agora": m.get("url")})
        delib_ids = {}
        for d in m["deliberations"]:
            rid = None
            if d.get("rapporteur") and (parts := decouper_nom(d["rapporteur"])):
                civ, prenom, nom = parts
                rid = elu_id(conn, nom, prenom, civilite=civ, jour=jour)
            vote = d.get("vote") or None
            delib_ids[d["numero"]] = db.upsert(conn, "deliberation", {"collectivite_id": c.id, "numero": d["numero"]}, {
                "seance_id": seance_id, "titre": d["titre"] or d["numero"], "publication": "agora",
                "date_publication": d.get("date_publication"), "resultat": d.get("resultat"),
                "statut": d.get("statut"), "url_source": d.get("url"),
                "vote_detail": json.dumps(vote, ensure_ascii=False) if vote else None,
            })
            fill = {"commission": d.get("commission"), "rapporteur": d.get("rapporteur"), "rapporteur_elu_id": rid}
            fill = {k: v for k, v in fill.items() if v}
            if fill:
                conn.execute(f"UPDATE deliberation SET {', '.join(f'{k} = COALESCE({k}, ?)' for k in fill)} "
                             "WHERE id = ?", (*fill.values(), delib_ids[d["numero"]]))
        bilan.append(f"{len(delib_ids)} délibérations")
        n_scrutins = _scrutins(conn, seance_id, m["deliberations"], delib_ids)
        if n_scrutins:
            bilan.append(f"{n_scrutins} votes publiés")

        n_docs = 0
        for d in m["documents"]:
            path = pdfs.obtenir(ctx, d["fichier"]) or src / d["fichier"]
            values = {"seance_id": seance_id, "deliberation_id": delib_ids.get(d["numero"]), "type": d["type"],
                      "titre": d["titre"], "url_source": d["url"], "recupere_le": d["recupere_le"]}
            if path.exists() and path.suffix == ".doc":
                values.update(sha256=sha256_of(path), taille=path.stat().st_size, nb_pages=None,
                              texte=texte_word(path))
            elif path.exists():
                pdf = open_pdf(path)
                values.update(sha256=sha256_of(path), taille=path.stat().st_size, nb_pages=pdf.page_count,
                              texte=None if d["type"] == "pv" else page_text(pdf))
            elif not d.get("supprime_le"):
                continue        # sinon : PDF supprimé après traitement, texte et empreinte gardés
            db.upsert(conn, "document", {"fichier": settings.relative(path)}, values)
            n_docs += 1
        # Document retiré du manifeste depuis un passage précédent (page d'attente prise pour un PV…).
        gardes = {settings.relative(src / d["fichier"]) for d in m["documents"]}
        for doc_id, fichier in conn.execute("SELECT id, fichier FROM document WHERE seance_id = ?", (seance_id,)).fetchall():
            if fichier not in gardes:
                conn.execute("DELETE FROM document WHERE id = ?", (doc_id,))
        bilan.append(f"{n_docs} documents")

        video_dir = src / "video"
        for partie, v in enumerate(m.get("videos", []), 1):
            info_path = video_dir / f"{v['id']}.info.json"
            info = json.loads(info_path.read_text()) if info_path.exists() else {}
            if v.get("source") == "vodalys":
                db.upsert(conn, "video", {"youtube_id": v["id"]}, {
                    "seance_id": seance_id, "titre": info.get("titre") or v["titre"], "partie": partie,
                    "debut": None, "duree_s": info.get("duree_s"), "origine": "vodalys", "fichier": None,
                    "flux": info.get("flux"),
                })
                continue
            start = youtube.broadcast_start(info) if info else None
            db.upsert(conn, "video", {"youtube_id": v["id"]}, {
                "seance_id": seance_id, "titre": info.get("title") or v["titre"], "partie": partie,
                "debut": start.replace(tzinfo=None).isoformat() if start else None,
                "duree_s": info.get("duration"), "origine": "youtube", "fichier": None,
            })
        bilan.append(f"{len(m.get('videos', []))} vidéo(s)")
    return ", ".join(bilan)


def _scrutins(conn, seance_id: int, delibs: list[dict], delib_ids: dict) -> int:
    """Votes publiés par la collectivité (décompte global, sans détail par élu) : un scrutin par
    délibération, pour le score de division. Remplacés à chaque import ; le PV, s'il donne plus,
    les remplace à l'étape 3."""
    rows = []
    for d in delibs:
        v = d.get("vote") or {}
        if not any(isinstance(v.get(k), int) for k in ("pour", "contre", "abstention")):
            continue
        pour, contre, abst = (v.get(k) or 0 for k in ("pour", "contre", "abstention"))
        rows.append((seance_id, delib_ids[d["numero"]], d.get("ordre") or len(rows) + 1,
                     f"N° {d['numero']} - {d['titre']}"[:500], d.get("resultat"), "Public",
                     v.get("votants"), pour + contre, pour, contre, abst))
    if not rows:
        return 0
    conn.execute("DELETE FROM scrutin WHERE seance_id = ? AND mode = 'Public' AND page_pv IS NULL", (seance_id,))
    for i, r in enumerate(rows, 1):
        conn.execute("""INSERT OR REPLACE INTO scrutin (seance_id, deliberation_id, ordre, objet, resultat, mode,
                        votants, voix_exprimees, pour, contre, abstention) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (r[0], r[1], i, *r[3:]))
    return len(rows)
