"""Vidéos des séances sur la chaîne YouTube de la Métropole : recherche et téléchargement."""

import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yt_dlp

from ..outils.textes import cle, date_fr

log = logging.getLogger(__name__)

CHANNEL_STREAMS = "https://www.youtube.com/@GrandLyonTV/streams"
PARIS = ZoneInfo("Europe/Paris")
# Sous-titres automatiques en langue d'origine ; « fr » en secours.
SUB_LANGS = ["fr-orig", "fr"]


@dataclass(frozen=True)
class VideoRef:
    id: str
    title: str


class _YdlLogger:
    def debug(self, msg: str) -> None:
        log.debug("yt-dlp | %s", msg)

    info = debug

    def warning(self, msg: str) -> None:
        log.debug("yt-dlp | %s", msg)

    def error(self, msg: str) -> None:
        log.error("yt-dlp | %s", msg)


def _opts(cookies: Path | None, **extra) -> dict:
    # yt-dlp a besoin du runtime JS (deno) installé dans le même environnement.
    bindir = str(Path(sys.executable).parent)
    if bindir not in os.environ["PATH"].split(os.pathsep):
        os.environ["PATH"] = f"{bindir}{os.pathsep}{os.environ['PATH']}"
    opts = {"quiet": True, "no_warnings": True, "logger": _YdlLogger(), **extra}
    if cookies:
        opts["cookiefile"] = str(cookies)
    return opts


def find_videos(day: date, cookies: Path | None = None) -> list[VideoRef]:
    """Vidéos de conseil dont le titre mentionne la date (« 15 décembre », « 15 décembre 2025 »)."""
    with yt_dlp.YoutubeDL(_opts(cookies, extract_flat=True)) as ydl:
        playlist = ydl.extract_info(CHANNEL_STREAMS, download=False)
    wanted = cle(date_fr(day).rsplit(" ", 1)[0])  # « 15 decembre »
    found = []
    for entry in playlist.get("entries") or []:
        title = entry.get("title") or ""
        key = f" {cle(title)} "
        years = re.findall(r"\b(20\d\d)\b", title)
        if "conseil" in key and f" {wanted} " in key and (not years or str(day.year) in years):
            found.append(VideoRef(entry["id"], title))
    # Titre sans année : on vérifie la date réelle de diffusion.
    confirmed = []
    for v in found:
        info = video_info(v.id, cookies)
        start = broadcast_start(info)
        if start is None or start.date() == day:
            confirmed.append(v)
        else:
            log.info("Vidéo écartée (diffusée le %s) : %s", start.date(), v.title)
    return confirmed


_listes: dict[str, list[dict]] = {}
DUREE_MIN_S = 1800          # les résumés de quelques minutes ne sont pas des séances


def _liste(url: str, cookies: Path | None) -> list[dict]:
    if url not in _listes:
        try:
            # Toute la chaîne : les séances de 2020-2023 sont au-delà des 300 dernières vidéos (Toulouse).
            with yt_dlp.YoutubeDL(_opts(cookies, extract_flat=True)) as ydl:
                _listes[url] = list(ydl.extract_info(url, download=False).get("entries") or [])
        except Exception as e:
            log.warning("Chaîne YouTube illisible (%s) : %s", url, e)
            _listes[url] = []
    return _listes[url]


def _mentionne(title: str, day: date) -> bool:
    """Le titre donne-t-il la date ? « 19/11/2026 », « 9 octobre 2026 », « 09 octobre 2026 »,
    « jeudi 10 décembre 2026 »."""
    if f"{day:%d/%m/%Y}" in title:
        return True
    key = f" {cle(title)} "
    jour_mois = cle(date_fr(day).rsplit(" ", 1)[0])           # « 9 octobre »
    variantes = {jour_mois, f"{day.day:02d} {jour_mois.split(' ', 1)[1]}", jour_mois.replace("1er", "1")}
    years = re.findall(r"\b(20\d\d)\b", title)
    return any(f" {v} " in key for v in variantes) and (not years or str(day.year) in years)


ORDINAUX = {"premiere": 1, "deuxieme": 2, "seconde": 2, "troisieme": 3, "quatrieme": 4}


def _rang_partie(title: str) -> int:
    """« Partie 2/2 », « 2e partie », « DEUXIEME PARTIE » → 2 ; 9 sans indication."""
    k = cle(title)
    if m := re.search(r"partie ?(\d{1,2})\b", k) or re.search(r"(?<!\d)(\d{1,2})(?:e|er|ere|eme)? ?partie", k):
        return int(m.group(1))
    return next((n for mot, n in ORDINAUX.items() if re.search(rf"\b{mot} partie\b", k)), 9)


SUITE_JOURS = 10        # une séance interrompue peut reprendre quelques jours plus tard (Ville de Lyon, 02/10/2026)


def jours_suite(day: date, dates_seances, aujourd_hui: date | None = None) -> list[date]:
    """Jours où la séance a pu se poursuivre : les SUITE_JOURS jours qui la suivent, avant la séance
    suivante et jusqu'à aujourd'hui. Le conseil de la Ville de Lyon du 24/09/2026, interrompu, a repris le
    02/10 : le portail ne connaît que la séance du 24/09, la chaîne YouTube a une vidéo par jour."""
    aujourd_hui = aujourd_hui or date.today()
    suivantes = [d for d in dates_seances if d > day]
    limite = min([day + timedelta(days=SUITE_JOURS + 1), *suivantes])
    return [d for k in range(1, SUITE_JOURS + 1) if (d := day + timedelta(days=k)) < limite and d <= aujourd_hui]


def find_videos_chaine(day: date, chaine: str, motif: str, onglets: list[str] | None = None,
                       cookies: Path | None = None, suites: list[date] = ()) -> list[VideoRef]:
    """Vidéos d'une séance sur la chaîne d'une collectivité : titre conforme au motif (expression
    rationnelle, casse et accents ignorés) et mentionnant la date, d'au moins 30 minutes ; puis celles
    des jours où la séance s'est poursuivie (`suites`, voir jours_suite).
    Si une vidéo intégrale existe à côté des parties d'un direct, l'intégrale est préférée."""
    motif_re = re.compile(motif, re.I)          # motif sans accents, appliqué au titre normalisé
    jours = [day, *suites]
    found: dict[str, tuple[int, dict]] = {}
    for onglet in onglets or ["videos", "streams"]:
        for e in _liste(f"https://www.youtube.com/{chaine}/{onglet}", cookies):
            title = e.get("title") or ""
            if not motif_re.search(cle(title)) or (e.get("duration") or 0) < DUREE_MIN_S:
                continue
            if (rang := next((k for k, j in enumerate(jours) if _mentionne(title, j)), None)) is not None:
                found.setdefault(e["id"], (rang, e))
    out = []
    for rang in range(len(jours)):
        videos = [e for r, e in found.values() if r == rang]
        integrales = [v for v in videos if not re.search(r"partie|en direct|\blive\b", cle(v.get("title") or ""))]
        if integrales:
            videos = integrales
        videos.sort(key=lambda v: (_rang_partie(v.get("title") or ""), v.get("title")))
        out += [VideoRef(v["id"], v.get("title") or "") for v in videos]
    return out


def video_info(video_id: str, cookies: Path | None = None) -> dict:
    with yt_dlp.YoutubeDL(_opts(cookies)) as ydl:
        return ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)


def broadcast_start(info: dict) -> datetime | None:
    """Début réel de la diffusion, heure de Paris."""
    ts = info.get("release_timestamp") or info.get("timestamp")
    return datetime.fromtimestamp(ts, PARIS) if ts else None


def download(video_id: str, dest: Path, cookies: Path | None, with_video: bool = True,
             max_height: int = 720) -> None:
    """Télécharge la vidéo (MP4), ses métadonnées (.info.json) et ses sous-titres automatiques."""
    dest.mkdir(parents=True, exist_ok=True)
    last = {"pct": -10}

    def progress(d: dict) -> None:
        if d["status"] != "downloading" or not d.get("total_bytes"):
            return
        pct = int(100 * d["downloaded_bytes"] / d["total_bytes"])
        if pct >= last["pct"] + 10:
            last["pct"] = pct
            log.info("Vidéo %s : %d %% de %.1f Go", video_id, pct, d["total_bytes"] / 1e9)

    opts = _opts(
        cookies,
        # Comme la veille des lives : 720p au plus, H.264/AAC de préférence (lu partout).
        format="bv*+ba/b",
        format_sort=[f"res:{max_height}", "+codec:avc:m4a"],
        merge_output_format="mp4",
        outtmpl=str(dest / "%(id)s.%(ext)s"),
        writeinfojson=True,
        writeautomaticsub=True,
        subtitleslangs=SUB_LANGS,
        subtitlesformat="json3",
        skip_download=not with_video,
        progress_hooks=[progress],
        retries=10,
        fragment_retries=10,
    )
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([f"https://www.youtube.com/watch?v={video_id}"])


def subtitles_file(dest: Path, video_id: str) -> Path | None:
    for lang in SUB_LANGS:
        if (p := dest / f"{video_id}.{lang}.json3").exists():
            return p
    return None


def read_subtitles(path: Path) -> list[tuple[int, int, str]]:
    """Sous-titres json3 → [(début ms, fin ms, texte)]."""
    events = json.loads(path.read_text())["events"]
    out = []
    for e in events:
        text = "".join(seg.get("utf8", "") for seg in e.get("segs", [])).strip()
        if text:
            start = int(e["tStartMs"])
            out.append((start, start + int(e.get("dDurationMs", 0)), text))
    return out


def duration(path: Path) -> int | None:
    """Durée d'un fichier vidéo en secondes (ffprobe), pour les enregistrements de la veille
    dont les métadonnées de live ne donnent pas la durée."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(path)], capture_output=True, text=True, check=True, timeout=60)
        return round(float(r.stdout.strip()))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
