"""Transcription locale d'une vidéo avec faster-whisper, pour les séances sans sous-titres
YouTube (vidéo retirée ou rendue privée par la Métropole juste après le live).

Dépendance facultative : pip install -r requirements-transcription.txt (≈ 450 Mo, plus le
modèle, téléchargé au premier usage : ≈ 480 Mo pour « small »).

Mesures (int8, modèle « small ») pour une séance de 7 h 30 : VPS (4 vCPU) ≈ 1 h 20 ; poste
i7-8550U (4 cœurs physiques) ≈ 2 h. « base » est environ 2,5 fois plus rapide, un peu moins précis.
Sur 10 min de séance, small retrouve 46 % des mots du PV comme points d'ancrage (sous-titres
YouTube : 49 %) et donne les mêmes horodatages à 0,1 s près.

Résultat mis en cache dans video/<id>.whisper-<modèle>.json :
    {"modele": "small", "segments": [{"debut": s, "fin": s, "texte": "…", "mots": [[debut, fin, "mot"], …]}]}
"""

import importlib.util
import json
import logging
import os
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)

MODELE = "small"
INSTALL_HINT = "pip install -r requirements-transcription.txt"


def physical_cores() -> int:
    """Cœurs physiques (sans l'hyperthreading) : pour ce calcul, les fils supplémentaires
    ralentissent (mesuré sur un i7-8550U : 4 fils 30 % plus rapides que 8)."""
    try:
        pairs = set()
        physical = core = None
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "physical id":
                physical = value.strip()
            elif key.strip() == "core id":
                core = value.strip()
                pairs.add((physical, core))
        if pairs:
            return len(pairs)
    except OSError:
        pass
    return os.cpu_count() or 2


def available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def cache_path(video_dir: Path, youtube_id: str, modele: str = MODELE) -> Path:
    return video_dir / f"{youtube_id}.whisper-{modele}.json"


TRANCHE_S = 1800          # 30 min d'audio par tranche (≈ 115 Mo en mémoire)
SAMPLE_RATE = 16000


def _duration(video: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                        str(video)], capture_output=True, text=True, check=True, timeout=120)
    return float(r.stdout.strip())


def _audio(video: Path, debut: float, duree: float):
    """Tranche de la piste audio, mono 16 kHz, en tableau numpy (sans fichier intermédiaire)."""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{debut:.3f}", "-t", f"{duree:.3f}", "-i", str(video),
                        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"],
                       capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype=np.float32)


def transcribe(video: Path, out: Path, modele: str = MODELE) -> Path:
    """Transcrit la piste audio de `video` (français) et écrit le cache `out`.

    Long (≈ 1 h 20 pour 7 h 30 de séance sur le VPS) : l'audio est traité par tranches de
    30 min, pour limiter la mémoire, et la progression est enregistrée après chaque tranche
    dans `<out>.partiel` ; relancée après une interruption, la transcription reprend là où
    elle s'était arrêtée."""
    from faster_whisper import WhisperModel

    partial = out.with_name(out.name + ".partiel")
    segments_out: list[dict] = []
    position = 0.0
    if partial.exists():
        state = json.loads(partial.read_text())
        segments_out, position = state["segments"], state["position"]
        log.info("Reprise de la transcription à %.0f min", position / 60)

    total = _duration(video)
    threads = physical_cores()
    model = WhisperModel(modele, device="cpu", compute_type="int8", cpu_threads=threads)
    log.info("Transcription de %s (%.0f min d'audio, modèle %s, %d cœurs, tranches de %d min)…",
             video.name, total / 60, modele, threads, TRANCHE_S // 60)
    t0 = time.monotonic()
    while position < total - 1:
        duree = min(TRANCHE_S, total - position)
        audio = _audio(video, position, duree)
        segments, _ = model.transcribe(audio, language="fr", word_timestamps=True, vad_filter=True, beam_size=1)
        segments = list(segments)
        # Le dernier segment peut être coupé par la fin de la tranche : on le refait au début
        # de la tranche suivante (sauf en fin de vidéo).
        last_chunk = position + duree >= total - 1
        if not last_chunk and len(segments) > 1 and segments[-1].end > duree - 5:
            segments = segments[:-1]
        for s in segments:
            segments_out.append({
                "debut": round(position + s.start, 2), "fin": round(position + s.end, 2), "texte": s.text.strip(),
                "mots": [[round(position + w.start, 2), round(position + w.end, 2), w.word.strip()]
                         for w in (s.words or [])],
            })
        position = total if last_chunk else (position + segments[-1].end if segments else position + duree)
        partial.write_text(json.dumps({"position": position, "segments": segments_out}, ensure_ascii=False))
        log.info("  %.0f / %.0f min transcrites (%.0f min écoulées)", min(position, total) / 60, total / 60,
                 (time.monotonic() - t0) / 60)
    tmp = out.with_suffix(".part")
    tmp.write_text(json.dumps({"modele": modele, "langue": "fr", "segments": segments_out}, ensure_ascii=False))
    tmp.replace(out)
    partial.unlink(missing_ok=True)
    log.info("Transcription terminée en %.0f min : %s", (time.monotonic() - t0) / 60, out.name)
    return out


def read(path: Path) -> list[dict]:
    return json.loads(path.read_text())["segments"]
