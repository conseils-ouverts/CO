"""Vidéos des séances diffusées par Vodalys (Ville de Lille, Ville de Nantes).

Chaque client Vodalys a une page d'archives (https://data.vodalys.com/<client>/archives/) qui
liste ses séances : lien https://data.vodalys.com/<client>/<uid> et titre daté (« Conseil
municipal 18 Décembre 2026 »). Pour une séance :
    content/data.nvs         titre, chapitres (« 3 - Vote du budget primitif 2027 - BERTU »), et
                             fichiers, dont le flux HLS de la vidéo à la demande (title="vod")
    content/finalplayer.nvs  instant de chaque chapitre (<synchro id=… timecode=ms>)

La vidéo n'est pas copiée : le site la lit depuis le flux HLS de Vodalys (hls.js). Pour la
transcription (Whisper), seule la piste audio est téléchargée, puis effacée : ≈ 60 Mo par heure
quand l'hébergeur sert l'audio seul (Wowza : ?wowzaaudioonly ; rendu audio séparé), sinon le flux
complet (≈ 1,6 Go par heure) dont on ne garde que l'audio.
"""

import html
import logging
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from ..outils import reseau, whisper

log = logging.getLogger(__name__)

BASE = "https://data.vodalys.com"
PREFIXE = "vodalys-"
LIEN = re.compile(r'href="https://data\.vodalys\.com/([a-z0-9_-]+)/(\d+_[0-9a-f]+)/?"[^>]*\btitle="([^"]*)"')
MOIS = {m: i for i, m in enumerate(("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
                                    "septembre", "octobre", "novembre", "decembre"), 1)}
DATE_LONGUE = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")\s+(\d{4})\b")
DATE_COURTE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
CHAPITRE = re.compile(r'<chapter\s+id="(\d+)"\s+label="([^"]*)"')
SYNCHRO = re.compile(r'<synchro\s+id="(\d+)"\s+timecode="(\d+)"')
FICHIER_VOD = re.compile(r'<file\b[^>]*\btitle="vod"[^>]*\burl="\s*([^"]+?)\s*"')
TITRE = re.compile(r'\bmediatitle="([^"]*)"')
EXTINF = re.compile(r"#EXTINF:([\d.]+)")
# Hébergeurs des flux, autorisés par la politique de sécurité du site (connect-src de
# deploy/apache-conseils-ouverts.conf) : un nouvel hébergeur doit y être ajouté, sinon la vidéo
# ne se lit pas sur le site.
HOTES = ("stream.vodalys.com", "wza.novialys.com", "nstock.yuca.tv", "vod.streamakaci.tv")


@dataclass(frozen=True)
class Seance:
    client: str
    uid: str
    titre: str
    date: date

    @property
    def video_id(self) -> str:
        return video_id(self.client, self.uid)


def video_id(client: str, uid: str) -> str:
    """Identifiant de la vidéo en base (colonne youtube_id, unique) : « vodalys-lille-2336043_6afed6ba5c1af »."""
    return f"{PREFIXE}{client}-{uid}"


def est_vodalys(vid: str) -> bool:
    return vid.startswith(PREFIXE)


def page(vid: str) -> str:
    """Page de la séance sur le lecteur de Vodalys."""
    client, uid = vid.removeprefix(PREFIXE).split("-", 1)
    return f"{BASE}/{client}/{uid}/"


def _sans_accents(texte: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(ch) != "Mn")


def date_titre(titre: str) -> date | None:
    """Date d'un titre d'archive : « Conseil municipal 18 Décembre 2026 », « … du 20/06/2025 »."""
    t = _sans_accents(html.unescape(titre))
    if m := DATE_LONGUE.search(t):
        return date(int(m.group(3)), MOIS[m.group(2)], int(m.group(1)))
    if m := DATE_COURTE.search(t):
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def lire_archives(client: str, texte: str) -> list[Seance]:
    out, vus = [], set()
    for m in LIEN.finditer(texte):
        if m.group(1) != client or m.group(2) in vus:
            continue
        vus.add(m.group(2))
        titre = html.unescape(m.group(3)).strip()
        if (jour := date_titre(titre)) is None:
            log.warning("Vodalys %s : séance sans date reconnue (%s)", client, titre)
            continue
        out.append(Seance(client, m.group(2), titre, jour))
    return out


@cache
def archives(client: str) -> tuple[Seance, ...]:
    r = reseau.session().get(f"{BASE}/{client}/archives/", timeout=reseau.TIMEOUT)
    r.raise_for_status()
    return tuple(lire_archives(client, r.text))


def seances_du(client: str, jour: date) -> list[Seance]:
    return [s for s in archives(client) if s.date == jour]


def lire_descripteur(data: str, player: str) -> dict:
    """Titre, flux HLS et chapitres (début en s, titre) d'après data.nvs et finalplayer.nvs."""
    instants = {i: int(t) / 1000 for i, t in SYNCHRO.findall(player)}
    chapitres = [{"debut_s": instants[i], "titre": html.unescape(label).strip()}
                 for i, label in CHAPITRE.findall(data) if i in instants]
    vod = FICHIER_VOD.search(data)
    if vod and urlparse(vod.group(1)).hostname not in HOTES:
        log.warning("Flux Vodalys sur un hébergeur inconnu (%s) : l'ajouter à HOTES et à la CSP du site", vod.group(1))
    titre = TITRE.search(data)
    return {"titre": html.unescape(titre.group(1)).strip() if titre else None,
            "flux": vod.group(1) if vod else None,
            "chapitres": sorted(chapitres, key=lambda c: c["debut_s"])}


def descripteur(s: requests.Session, client: str, uid: str) -> dict:
    base = f"{BASE}/{client}/{uid}/content/"
    data = s.get(base + "data.nvs", timeout=reseau.TIMEOUT)
    data.raise_for_status()
    player = s.get(base + "finalplayer.nvs", timeout=reseau.TIMEOUT)
    return lire_descripteur(data.text, player.text if player.ok else "")


def _variantes(maitre: str, url: str) -> tuple[str | None, list[str]]:
    """(rendu audio séparé, variantes vidéo de la plus légère à la plus lourde) d'une liste HLS maîtresse."""
    audio, variantes = None, []
    lignes = maitre.splitlines()
    for i, ligne in enumerate(lignes):
        if ligne.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in ligne and (m := re.search(r'URI="([^"]+)"', ligne)):
            audio = audio or urljoin(url, m.group(1))
        elif ligne.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lignes):
            debit = re.search(r"BANDWIDTH=(\d+)", ligne)
            variantes.append((int(debit.group(1)) if debit else 0, urljoin(url, lignes[i + 1].strip())))
    return audio, [u for _, u in sorted(variantes)]


def flux_audio(s: requests.Session, url: str) -> tuple[str, bool]:
    """(liste HLS à lire pour l'audio, audio seul ?) : rendu audio séparé, audio seul de Wowza, ou à
    défaut la variante la plus légère."""
    maitre = s.get(url, timeout=reseau.TIMEOUT)
    maitre.raise_for_status()
    audio, variantes = _variantes(maitre.text, url)
    if audio:
        return audio, True
    seul = f"{url}{'&' if '?' in url else '?'}wowzaaudioonly"
    r = s.get(seul, timeout=reseau.TIMEOUT)
    if r.ok:
        _, v = _variantes(r.text, seul)
        if v and "_ao" in v[0]:
            return v[0], True
    return (variantes[0] if variantes else url), False


def duree(s: requests.Session, url: str) -> float | None:
    """Durée (s) de la vidéo, somme des segments de la variante la plus légère."""
    try:
        maitre = s.get(url, timeout=reseau.TIMEOUT)
        maitre.raise_for_status()
        _, variantes = _variantes(maitre.text, url)
        liste = s.get(variantes[0], timeout=reseau.TIMEOUT).text if variantes else maitre.text
        total = sum(float(x) for x in EXTINF.findall(liste))
        return round(total) if total else None
    except (requests.RequestException, IndexError) as e:
        log.warning("Durée du flux Vodalys illisible (%s)", e)
        return None


def telecharger_audio(s: requests.Session, url: str, dest: Path) -> Path:
    source, seul = flux_audio(s, url)
    log.info("Téléchargement de la piste audio (%s)…", "audio seul" if seul else "flux complet, audio gardé")
    tmp = dest.with_name(dest.name + ".part.m4a")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", source, "-map", "0:a:0", "-vn", "-c:a", "copy", str(tmp)],
                   check=True, timeout=6 * 3600)
    tmp.replace(dest)
    return dest


def transcrire(video_dir: Path, vid: str, url: str) -> Path:
    """Transcription Whisper de la vidéo (cache <vid>.whisper-small.json) ; l'audio est effacé ensuite."""
    cache_ = whisper.cache_path(video_dir, vid)
    audio = video_dir / f"{vid}.audio.m4a"
    if not audio.exists():
        telecharger_audio(reseau.session(), url, audio)
    whisper.transcribe(audio, cache_)
    audio.unlink(missing_ok=True)
    return cache_
