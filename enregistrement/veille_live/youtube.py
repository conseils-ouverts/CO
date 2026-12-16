"""Détection des lives et enregistrement via yt-dlp."""

import logging
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yt_dlp

from .config import Config

log = logging.getLogger(__name__)

# Erreurs yt-dlp qui signifient simplement « rien à enregistrer pour l'instant ».
NOT_LIVE_MARKERS = ("not currently live", "will begin", "premieres in", "is not live")

# Erreurs sur la vidéo d'un live en cours d'enregistrement qui signifient qu'il est terminé :
# la chaîne la rend souvent privée ou indisponible dès la fin de la diffusion.
# YouTube formule la vidéo privée différemment selon que la requête porte une session
# (« This video is private », avec cookies) ou non (« Private video »).
GONE_MARKERS = (
    "private video", "video is private", "video unavailable", "has been removed",
    "live event has ended",
)

# Tentatives d'enregistrement avortées d'affilée, sans pouvoir vérifier l'état du live,
# avant de rendre la main à la surveillance (qui relancera l'enregistrement si besoin).
MAX_UNVERIFIED_RETRIES = 10

# Lignes répétées à chaque segment par ffmpeg/yt-dlp, reléguées au niveau debug.
NOISY_OUTPUT = re.compile(r"^\[[\w#/.-]+ @ 0x|^frame=|^size=|^\[download\] +[\d.]+%")


@dataclass(frozen=True)
class Live:
    id: str
    title: str
    url: str


class DetectionError(Exception):
    """Échec de la vérification (réseau, blocage YouTube…), distinct de « pas de live »."""


class _YdlLogger:
    """Redirige les messages de yt-dlp vers notre journal ; les erreurs sont gérées par exception."""

    def debug(self, msg: str) -> None:
        log.debug("yt-dlp | %s", msg)

    info = warning = error = debug


def _ydl_opts(cfg: Config) -> dict:
    opts = {"quiet": True, "skip_download": True, "logger": _YdlLogger()}
    if cfg.cookies:
        opts["cookiefile"] = str(cfg.cookies)
    if cfg.extractor_args:
        # Même syntaxe que l'option --extractor-args de la ligne de commande.
        parsed = yt_dlp.parse_options(["--extractor-args", cfg.extractor_args])
        opts["extractor_args"] = parsed.ydl_opts["extractor_args"]
    return opts


def _live_status(url: str, cfg: Config) -> dict | None:
    """Renvoie les infos de la vidéo si elle est en direct, None sinon."""
    try:
        with yt_dlp.YoutubeDL(_ydl_opts(cfg)) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        if any(m in str(e).lower() for m in NOT_LIVE_MARKERS):
            return None
        raise DetectionError(str(e)) from e
    if info.get("live_status") != "is_live":
        return None
    return info


def get_live(url: str, cfg: Config) -> Live | None:
    info = _live_status(url, cfg)
    if info is None:
        return None
    return Live(id=info["id"], title=info.get("title") or info["id"], url=info["webpage_url"])


def find_live(cfg: Config) -> Live | None:
    return get_live(f"{cfg.channel_url}/live", cfg)


def is_still_live(live: Live, cfg: Config) -> bool | None:
    """True ou False, None si l'état du live n'a pas pu être vérifié."""
    try:
        return _live_status(live.url, cfg) is not None
    except DetectionError as e:
        msg = str(e).lower()
        # « try again later » : limitation de débit de YouTube, pas une fin de live.
        if any(m in msg for m in GONE_MARKERS) and "try again later" not in msg:
            log.info("La vidéo n'est plus accessible (%s) : live terminé.", e)
            return False
        log.warning("Impossible de vérifier l'état du live (%s).", e)
        return None


def free_space_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e9


def build_command(live: Live, cfg: Config, started: datetime) -> list[str]:
    # Horodatage de début dans le nom : une reprise ne peut jamais écraser un fichier existant.
    template = f"{started:%Y-%m-%d_%Hh%M%S}_%(title).100B [%(id)s].%(ext)s"
    cmd = [
        sys.executable, "-m", "yt_dlp", live.url,
        "-f", "bv*+ba/b",
        "-S", f"res:{cfg.max_height},+codec:avc:m4a",
        "--merge-output-format", "mp4",
        "--retries", "infinite",
        "--fragment-retries", "infinite",
        "--write-info-json",
        "--newline", "--progress-delta", "300",
        "-P", str(cfg.output_dir),
        "-o", template,
    ]
    if cfg.live_from_start:
        cmd.append("--live-from-start")
    if cfg.cookies:
        cmd += ["--cookies", str(cfg.cookies)]
    if cfg.extractor_args:
        cmd += ["--extractor-args", cfg.extractor_args]
    return cmd


def _pipe_to_log(stream) -> None:
    for line in stream:
        if line := line.rstrip():
            level = logging.DEBUG if NOISY_OUTPUT.match(line) else logging.INFO
            log.log(level, "yt-dlp | %s", line)


def run_ytdlp(cmd: list[str], stop: threading.Event) -> int:
    """Lance yt-dlp et attend sa fin ; sur arrêt demandé, le termine proprement."""
    log.debug("Commande : %s", " ".join(cmd))
    # Nouvelle session : un Ctrl+C dans le terminal n'atteint pas yt-dlp directement,
    # c'est nous qui lui transmettons l'arrêt pour qu'il finalise le fichier.
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True
    )
    reader = threading.Thread(target=_pipe_to_log, args=(proc.stdout,), daemon=True)
    reader.start()
    while proc.poll() is None:
        if stop.wait(1):
            # SIGINT (comme Ctrl+C) laisse à yt-dlp le temps d'assembler ce qui a été téléchargé.
            log.info("Arrêt demandé : finalisation de l'enregistrement en cours…")
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                proc.kill()
            break
    reader.join(timeout=5)
    return proc.wait()


def record(live: Live, cfg: Config, stop: threading.Event) -> None:
    """Enregistre un live jusqu'à sa fin, en relançant yt-dlp s'il s'interrompt avant."""
    attempt = 0
    unverified = 0
    while not stop.is_set():
        attempt += 1
        started = datetime.now(cfg.tz)
        t0 = time.monotonic()
        log.info("Enregistrement de « %s » (%s), tentative %d", live.title, live.url, attempt)
        rc = run_ytdlp(build_command(live, cfg, started), stop)
        duration = time.monotonic() - t0
        log.info("yt-dlp terminé (code %d) après %.0f min", rc, duration / 60)

        if stop.is_set():
            return
        still_live = is_still_live(live, cfg)
        if still_live is False:
            return
        # État invérifiable : dans le doute, on considère le live toujours actif (mieux vaut
        # un enregistrement de trop qu'une séance perdue). Mais si yt-dlp échoue aussitôt
        # à chaque fois, on arrête de boucler et la surveillance prend le relais.
        unverified = unverified + 1 if still_live is None and duration <= 300 else 0
        if unverified >= MAX_UNVERIFIED_RETRIES:
            log.warning("État du live invérifiable après %d tentatives, retour à la surveillance.", unverified)
            return
        # Le live continue alors que yt-dlp s'est arrêté : on relance, avec une pause
        # croissante si les échecs s'enchaînent rapidement.
        delay = 10 if duration > 300 else min(30 * attempt, 300)
        log.warning("Le live est toujours en cours, relance dans %d s.", delay)
        stop.wait(delay)


def recorded_files(live: Live, cfg: Config) -> list[Path]:
    return sorted(p for p in cfg.output_dir.glob(f"*[[]{live.id}[]].mp4"))
