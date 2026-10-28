"""Vidéos des séances sur la chaîne YouTube de la Métropole : recherche et téléchargement."""

import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime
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
