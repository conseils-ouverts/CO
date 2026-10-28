"""Diagnostic d'un enregistrement (lecture seule) : que s'est-il passé pendant tel live ?

    python -m veille_live.diagnostic 2026-09-28 [-c config.toml]

Résume, d'après le journal et les fichiers produits : tentatives, formats choisis par yt-dlp,
progression des fragments (un fragment ≈ 5 s de vidéo), erreurs, fragments sautés, taille et
durée réelle des fichiers. Un enregistrement complet de 7 h compte ≈ 5 000 fragments par piste.
"""

import argparse
import re
import subprocess
from collections import Counter
from pathlib import Path

from .config import load_config

FRAG = re.compile(r"^(\d+): \[download\].*\(frag (\d+)(?:/(\d+))?\)")
PATTERNS = {
    "fragments sautés": re.compile(r"Skipping fragment", re.I),
    "erreurs réseau (reprises)": re.compile(r"Got error", re.I),
    "HTTP 403 (refus de YouTube)": re.compile(r"HTTP Error 403|403: Forbidden", re.I),
    "demandes de connexion (anti-robot)": re.compile(r"Sign in to confirm|not a bot", re.I),
    "limitation de débit": re.compile(r"HTTP Error 429|rate.?limit|try again later", re.I),
    "« Did not get any data blocks »": re.compile(r"Did not get any data blocks"),
}


def duration(path: Path) -> float | None:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(path)], capture_output=True, text=True, timeout=60).stdout.strip()
        return float(out) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m veille_live.diagnostic", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("date", help="date du live (AAAA-MM-JJ, heure du journal)")
    parser.add_argument("-c", "--config", type=Path, default=Path("config.toml"))
    args = parser.parse_args()
    cfg = load_config(args.config)
    log_path = cfg.log_dir / "veille.log"
    lines = [l for l in log_path.read_text(errors="replace").splitlines() if l.startswith(args.date)]
    print(f"Journal : {log_path} ({len(lines)} lignes le {args.date})\n")

    # Tentatives d'enregistrement : la première ligne de chaque live, puis le nombre de
    # relances (une vidéo rendue privée pouvait en provoquer des dizaines).
    attempts: dict[str, list[str]] = {}
    for l in lines:
        if m := re.search(r"Enregistrement de « (.+?) » \((\S+)\)", l):
            attempts.setdefault(m.group(2), []).append(l[:19])
        elif "Downloading 1 format" in l or "Starting download" in l:
            print("  " + l[:170])
    print("Tentatives d'enregistrement :")
    for url, times in attempts.items():
        extra = f", puis {len(times) - 1} relance(s) jusqu'à {times[-1][11:]}" if len(times) > 1 else ""
        print(f"  {url} : première à {times[0][11:]}{extra}")
    last_frag: dict[str, tuple[str, int]] = {}
    for l in lines:
        body = l.split("yt-dlp | ", 1)[-1]
        if m := FRAG.match(body):
            last_frag[m.group(1)] = (l[:19], int(m.group(2)))
    print("\nProgression (dernier fragment noté par piste) :")
    for piste, (when, n) in sorted(last_frag.items()):
        print(f"  piste {piste} : fragment {n} à {when} (≈ {n * 5 / 3600:.1f} h de vidéo)")
    if not last_frag:
        print("  aucune ligne de progression")
    print("\nIncidents :")
    counts = Counter(name for l in lines for name, rx in PATTERNS.items() if rx.search(l))
    for name in PATTERNS:
        print(f"  {name:<40} {counts.get(name, 0)}")

    print(f"\nFichiers du jour dans {cfg.output_dir} :")
    for p in sorted(cfg.output_dir.glob(f"{args.date}_*")):
        if p.suffix in (".mp4", ".part", ".webm") or ".part" in p.name:
            d = duration(p) if p.suffix == ".mp4" else None
            print(f"  {p.stat().st_size / 1e6:>9.1f} Mo  {f'{d / 3600:.2f} h' if d else '       '}  {p.name}")


if __name__ == "__main__":
    main()
