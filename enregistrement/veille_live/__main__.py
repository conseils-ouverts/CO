"""Point d'entrée : python -m veille_live [--config config.toml] [--check | --record URL]."""

import argparse
import logging
import os
import signal
import sys
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Config, load_config
from .notify import notify
from .youtube import (
    DetectionError, Live, find_live, free_space_gb, get_live, record, recorded_files,
)

log = logging.getLogger("veille_live")

# Nombre d'échecs de détection consécutifs avant d'alerter (blocage YouTube, réseau…).
ALERT_AFTER_FAILURES = 3


def setup_logging(log_dir: Path, verbose: bool) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    file_handler = RotatingFileHandler(log_dir / "veille.log", maxBytes=5_000_000, backupCount=10)
    console = logging.StreamHandler()
    for h in (file_handler, console):
        h.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(file_handler)
    root.addHandler(console)


def record_and_report(live: Live, cfg: Config, stop: threading.Event) -> None:
    free = free_space_gb(cfg.output_dir)
    if free < cfg.min_free_gb:
        log.warning("Espace disque faible : %.1f Go libres", free)
        notify(cfg.ntfy_url, "Espace disque faible", f"{free:.1f} Go libres", "high")
    notify(cfg.ntfy_url, "Live détecté, enregistrement lancé", f"{live.title}\n{live.url}", "high")

    record(live, cfg, stop)

    files = recorded_files(live, cfg)
    summary = "\n".join(f"{p.name} ({p.stat().st_size / 1e9:.2f} Go)" for p in files)
    if files:
        log.info("Enregistrement terminé :\n%s", summary)
        notify(cfg.ntfy_url, "Enregistrement terminé", summary)
    else:
        log.error("Aucun fichier vidéo produit pour %s", live.url)
        notify(cfg.ntfy_url, "Échec de l'enregistrement", live.url, "urgent")


def watch(cfg: Config, stop: threading.Event) -> None:
    log.info("Surveillance de %s — vidéos dans %s", cfg.channel_url, cfg.output_dir)
    if nxt := cfg.next_session(datetime.now(cfg.tz)):
        log.info("Prochaine séance : %s", nxt.strftime("%d/%m/%Y %H:%M"))
    failures = 0
    in_window = False
    while not stop.is_set():
        now = datetime.now(cfg.tz)
        if cfg.in_session_window(now) != in_window:
            in_window = not in_window
            log.info("%s de la fenêtre de séance.", "Entrée dans" if in_window else "Sortie")
            if not in_window and (nxt := cfg.next_session(now)):
                log.info("Prochaine séance : %s", nxt.strftime("%d/%m/%Y %H:%M"))

        try:
            live = find_live(cfg)
            failures = 0
        except DetectionError as e:
            live = None
            failures += 1
            log.warning("Échec de la vérification (%d) : %s", failures, e)
            if failures == ALERT_AFTER_FAILURES:
                notify(cfg.ntfy_url, "Surveillance en échec", str(e)[:500], "high")

        if live:
            record_and_report(live, cfg, stop)
            continue  # revérifie aussitôt : un nouveau live a pu démarrer

        interval = cfg.poll_session if in_window else cfg.poll_idle
        log.info("Pas de live, prochaine vérification dans %d s", interval)
        stop.wait(interval)


def main() -> int:
    parser = argparse.ArgumentParser(prog="veille_live", description=__doc__)
    parser.add_argument("-c", "--config", type=Path, default=Path("config.toml"))
    parser.add_argument("-v", "--verbose", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="vérifie une fois la chaîne et quitte")
    group.add_argument("--record", metavar="URL", help="enregistre immédiatement ce live (test)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    setup_logging(cfg.log_dir, args.verbose)
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    # yt-dlp a besoin du runtime JS (deno) installé dans le même environnement.
    os.environ["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    if args.check:
        live = find_live(cfg)
        print(f"EN DIRECT : {live.title} — {live.url}" if live else "Aucun live en cours.")
        if nxt := cfg.next_session(datetime.now(cfg.tz)):
            print(f"Prochaine séance configurée : {nxt:%d/%m/%Y %H:%M}")
        return 0
    if args.record:
        live = get_live(args.record, cfg)
        if live is None:
            print("Cette vidéo n'est pas en direct.")
            return 1
        record_and_report(live, cfg, stop)
        return 0

    watch(cfg, stop)
    log.info("Surveillance arrêtée.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
