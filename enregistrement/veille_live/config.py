"""Chargement du fichier de configuration TOML."""

import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Config:
    channel_url: str
    output_dir: Path
    max_height: int
    live_from_start: bool
    cookies: Path | None
    extractor_args: str | None
    min_free_gb: float
    tz: ZoneInfo
    poll_idle: int
    poll_session: int
    before_session: timedelta
    after_session: timedelta
    sessions: tuple[datetime, ...]
    ntfy_url: str | None
    log_dir: Path

    def in_session_window(self, now: datetime) -> bool:
        return any(
            start - self.before_session <= now <= start + self.after_session
            for start in self.sessions
        )

    def next_session(self, now: datetime) -> datetime | None:
        upcoming = [s for s in self.sessions if s + self.after_session >= now]
        return min(upcoming, default=None)


def load_config(path: Path) -> Config:
    path = path.resolve()
    base = path.parent
    with path.open("rb") as f:
        raw = tomllib.load(f)

    rec = raw["enregistrement"]
    watch = raw["surveillance"]
    tz = ZoneInfo(watch.get("fuseau", "Europe/Paris"))

    def resolve(p: str) -> Path:
        return (base / p).resolve()

    sessions = tuple(
        sorted(datetime.fromisoformat(s).replace(tzinfo=tz) for s in watch.get("seances", []))
    )

    return Config(
        channel_url=raw["chaine"]["url"].rstrip("/"),
        output_dir=resolve(rec.get("dossier", "../donnees/enregistrements")),
        max_height=int(rec.get("hauteur_max", 720)),
        live_from_start=bool(rec.get("depuis_le_debut", True)),
        cookies=resolve(rec["cookies"]) if rec.get("cookies") else None,
        extractor_args=rec.get("extractor_args") or None,
        min_free_gb=float(rec.get("espace_disque_min_go", 15)),
        tz=tz,
        poll_idle=int(watch.get("intervalle_normal", 600)),
        poll_session=int(watch.get("intervalle_seance", 60)),
        before_session=timedelta(minutes=watch.get("minutes_avant_seance", 60)),
        after_session=timedelta(hours=watch.get("heures_apres_seance", 14)),
        sessions=sessions,
        ntfy_url=raw.get("notifications", {}).get("ntfy_url") or None,
        log_dir=resolve(raw.get("journal", {}).get("dossier", "logs")),
    )
