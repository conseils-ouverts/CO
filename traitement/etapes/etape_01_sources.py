"""Étape 1 — Sources : téléchargement des documents d'Agora et de la vidéo de la séance.

Selon le niveau demandé :
    1  ordre du jour (PDF) et vidéo
    2  + page de la séance, délibérations et annexes, compte-rendu
    3  + procès-verbal

Entrées : Agora (réseau), YouTube (réseau), enregistrements de la veille (donnees/enregistrements/).
Sorties (donnees/seances/<instance>/<date>/) :

    manifeste.json            URL source → fichier local, complété d'un niveau à l'autre
    ordre_du_jour.pdf         ordre du jour (tant qu'Agora le publie : avant et juste après la séance)
    agora.html                page de la séance sur Agora (niveau 2)
    deliberations/            2025-3257.pdf, 2025-3332_annexe.pdf… (niveau 2)
    compte_rendu.pdf          (niveau 2), pv.pdf (niveau 3)
    video/                    <id>.mp4, <id>.info.json, <id>.fr-orig.json3 (sous-titres YouTube)

Les PDF ne restent que le temps du traitement : l'étape 11 les supprime une fois lus.

Les vidéos retenues à la première exécution (recherche sur la chaîne, ou option --video) sont
gardées aux suivantes ; --video en impose d'autres. Si l'index d'Agora omet la séance, les
adresses relevées lors d'une exécution précédente sont reprises.

La vidéo enregistrée en direct par la veille est prioritaire : elle est déplacée de
donnees/enregistrements/ vers le dossier de la séance, sans nouveau téléchargement. Si
YouTube a retiré ou rendu privée la vidéo, les enregistrements du jour la remplacent. Les
fichiers déjà présents ne sont pas retéléchargés (option --force), ni les PDF déjà lus puis
supprimés par l'étape 11 (outils/documents.py). Les gros PDF (les PV surtout) sont allégés sans
perte dès leur téléchargement (outils/pdf.py, alleger).
"""

import json
import logging
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from ..flux import Contexte
from ..outils import reseau
from ..outils.pdf import alleger
from ..sources import agora, youtube

TITRE = "Sources (documents de la collectivité, vidéo)"
log = logging.getLogger(__name__)

RECORDING_ID = re.compile(r"\[([\w-]{11})\]\.mp4$")


def executer(ctx: Contexte) -> str:
    if not ctx.collectivite.historique:
        from . import generique
        return generique.sources(ctx)
    dest = ctx.dossier
    dest.mkdir(parents=True, exist_ok=True)
    force = ctx.options.get("force", False)
    s = reseau.session()
    manifest_path = dest / "manifeste.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    documents = {d["fichier"]: d for d in manifest.get("documents", [])}   # complétés, jamais retirés

    refs = agora.fetch_index(s)
    ref = next((r for r in refs if r.instance == ctx.instance and r.date == ctx.date), None)
    if ref is None:
        # L'index d'Agora omet parfois des séances : adresses données en option (archives) ou
        # relevées lors d'une exécution précédente (manifeste).
        log.warning("Séance absente de l'index d'Agora.")
        connues = {d["type"]: d["url"] for d in documents.values()}
        ref = agora.SeanceRef(ctx.instance, ctx.date, url=ctx.options.get("url_agora") or manifest.get("url"),
                              url_pv=ctx.options.get("url_pv") or connues.get("pv"),
                              url_cr=connues.get("compte_rendu"), url_odj=connues.get("ordre_du_jour"))
    page_url = ref.url or agora.seance_url(ctx.instance, ctx.date)

    def fetch(kind: str, url: str, path: Path, titre: str, numero: str | None = None) -> None:
        connu = documents.get(path.relative_to(dest).as_posix())
        if connu and connu.get("supprime_le") and not path.exists() and not force:
            connu.update(url=url, titre=titre)      # déjà lu puis supprimé (étape 11)
            return
        if reseau.download(s, url, path, force) and (gain := alleger(path)):
            log.info("%s allégé sans perte : %.0f Mo → %.0f Mo", path.name, gain[0] / 2**20, gain[1] / 2**20)
        documents[path.relative_to(dest).as_posix()] = {
            "type": kind, "numero": numero, "titre": titre, "url": url,
            "fichier": path.relative_to(dest).as_posix(),
            "recupere_le": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
        }

    bilan = []
    if ref.url_odj:
        fetch("ordre_du_jour", ref.url_odj, dest / "ordre_du_jour.pdf", f"Ordre du jour — {ref.titre}")
    if "ordre_du_jour.pdf" in documents:
        bilan.append("ordre du jour")

    n_delibs = 0
    if ctx.niveau >= 2:
        html = agora.fetch_seance_page(s, ref) if ref.url else None
        page = agora.parse_seance_page(html, page_url) if html else None
        if page is not None and not page.deliberations:
            # Agora sert parfois une page complète en apparence mais vide : un second essai.
            time.sleep(10)
            html = agora.fetch_seance_page(s, ref)
            page = agora.parse_seance_page(html, page_url)
        if page and page.deliberations and (dest / "agora.html").exists():
            # Agora sert aussi des pages incomplètes en apparence entières : la plus complète est gardée.
            gardee = agora.parse_seance_page((dest / "agora.html").read_text(), page_url)
            if len(gardee.deliberations) > len(page.deliberations):
                log.warning("Page de la séance moins complète que celle déjà enregistrée (%d délibérations "
                            "au lieu de %d) : celle-ci est gardée.", len(page.deliberations), len(gardee.deliberations))
                html, page = (dest / "agora.html").read_text(), gardee
        if page and page.deliberations:
            (dest / "agora.html").write_text(html)
            for d in page.deliberations:
                if d.url:
                    fetch("deliberation", d.url, dest / "deliberations" / f"{d.numero}.pdf", d.titre, d.numero)
                for k, url in enumerate(d.annexes, 1):
                    suffix = "_annexe" if k == 1 else f"_annexe{k}"
                    fetch("annexe", url, dest / "deliberations" / f"{d.numero}{suffix}.pdf",
                          f"Annexe de la délibération n° {d.numero}", d.numero)
            n_delibs = len(page.deliberations)
            bilan.append(f"{n_delibs} délibérations")
        else:
            log.info("Délibérations pas encore publiées sur Agora.")
        if ref.url_cr:
            fetch("compte_rendu", ref.url_cr, dest / "compte_rendu.pdf", f"Compte-rendu — {ref.titre}")
            bilan.append("CR")
    if ctx.niveau >= 3:
        if ref.url_pv:
            fetch("pv", ref.url_pv, dest / "pv.pdf", f"Procès-verbal — {ref.titre}")
            bilan.append("PV")
        else:
            log.info("PV pas encore publié.")

    videos = _videos(ctx, dest / "video", manifest) if ctx.instance == "conseil" else []  # CP non publiques
    bilan.append(f"{len(videos)} vidéo(s)")

    manifest.update({
        "instance": ctx.instance, "date": ctx.date.isoformat(), "titre": ref.titre, "url": page_url,
        "documents": list(documents.values()), "videos": videos,
        "telecharge_le": datetime.now().isoformat(timespec="seconds"),
    })
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return ", ".join(bilan)


def _recordings(ctx: Contexte) -> dict[str, Path]:
    """Enregistrements de la veille pour cette date : identifiant YouTube → plus gros fichier
    (une reprise d'enregistrement produit un fichier de plus)."""
    found: dict[str, Path] = {}
    folder = ctx.settings.recordings_dir
    if not folder.is_dir():
        return found
    for path in folder.glob(f"{ctx.date.isoformat()}_*.mp4"):
        # Fichier sans identifiant YouTube dans son nom (déposé à la main) : clé provisoire,
        # rattachée plus bas à la vidéo YouTube du jour si elle est unique.
        key = m.group(1) if (m := RECORDING_ID.search(path.name)) else f"sans-id:{path.name}"
        if key not in found or path.stat().st_size > found[key].stat().st_size:
            found[key] = path
    return found


def _videos(ctx: Contexte, folder: Path, manifest: dict) -> list[dict]:
    cookies = ctx.settings.cookies
    recordings = _recordings(ctx)
    # Vidéos retenues lors d'une exécution précédente (par la recherche ou par --video) : gardées,
    # sans nouvelle recherche, sauf --video ; et origine de celles déjà rangées.
    retenues = manifest.get("videos", [])
    previous = {v["id"]: v.get("source") for v in retenues}
    ids = ctx.options.get("video_ids")
    try:
        if ids:
            refs = [youtube.VideoRef(v, "") for v in ids]
        elif retenues:
            refs = [youtube.VideoRef(v["id"], v.get("titre") or "") for v in retenues]
        else:
            refs = youtube.find_videos(ctx.date, cookies)
    except Exception as e:     # chaîne inaccessible : on se rabat sur les enregistrements
        log.warning("Recherche YouTube impossible (%s)", e)
        refs = []
    unnamed = [k for k in recordings if k.startswith("sans-id:")]
    if len(refs) == 1 and len(unnamed) == 1 and refs[0].id not in recordings:
        recordings[refs[0].id] = recordings.pop(unnamed[0])     # seul enregistrement du jour
    for k in [k for k in recordings if k.startswith("sans-id:")]:
        log.warning("Enregistrement sans identifiant YouTube non rattaché : %s", recordings.pop(k).name)
    if not refs:
        # Vidéo retirée de YouTube : enregistrements de la veille, à ranger ou déjà rangés.
        known = {v: None for v, source in previous.items() if source == "enregistrement"}
        refs = [youtube.VideoRef(v, p.stem if p else "") for v, p in {**known, **recordings}.items()]
        if refs:
            log.info("Vidéo absente de YouTube : enregistrement(s) de la veille utilisé(s).")
    if not refs:
        log.warning("Aucune vidéo trouvée pour cette séance.")

    videos = []
    for v in refs:
        folder.mkdir(parents=True, exist_ok=True)
        mp4 = folder / f"{v.id}.mp4"
        local = recordings.get(v.id)
        if local and not mp4.exists():
            _ranger(local, mp4)
        source = "enregistrement" if local or previous.get(v.id) == "enregistrement" else "youtube"
        with_video = not ctx.options.get("sans_video", False) and not mp4.exists()
        try:
            # Métadonnées et sous-titres toujours demandés à YouTube ; la vidéo seulement si besoin.
            youtube.download(v.id, folder, cookies, with_video=with_video)
        except Exception as e:
            if not mp4.exists() and not (folder / f"{v.id}.info.json").exists():
                raise
            log.warning("YouTube indisponible pour %s (%s) : fichiers déjà récupérés seuls.", v.id, e)
        videos.append({"id": v.id, "titre": v.title, "source": source})
    return videos


def _ranger(src: Path, mp4: Path) -> None:
    """Déplace l'enregistrement (et ses métadonnées) dans le dossier de la séance. Les autres
    fichiers du même live (tentatives interrompues puis reprises) restent sur place."""
    shutil.move(src, mp4)
    info = src.with_suffix(".info.json")
    if info.exists() and not mp4.with_suffix(".info.json").exists():
        shutil.move(info, mp4.with_suffix(".info.json"))
    log.info("Vidéo %s : enregistrement de la veille rangé (%s)", mp4.stem, src.name)
    leftovers = [p.name for p in src.parent.glob(f"*[[]{mp4.stem}[]]*")]
    if leftovers:
        log.warning("Autres fichiers du même live laissés dans %s (tentatives partielles, à vérifier "
                    "puis supprimer) : %s", src.parent, ", ".join(leftovers))
