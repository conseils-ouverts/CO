"""Chemins et réglages du flux de traitement."""

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

INSTANCES = ("conseil", "commission_permanente")
# Base SQLite, dans le dossier de données.
BASE = "conseils-ouverts.sqlite"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    cookies: Path | None = None
    tesseract: str | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / BASE

    @property
    def recordings_dir(self) -> Path:
        """Vidéos enregistrées en direct par la veille (enregistrement/), en attente de rangement."""
        return self.data_dir / "enregistrements"

    def seance_dir(self, instance: str, day: date, collectivite: str = "metropole-lyon") -> Path:
        """Dossier des sources d'une séance. La Métropole de Lyon garde l'emplacement d'origine
        (seances/<instance>/<date>), les autres collectivités ont le leur (seances/<slug>/…)."""
        base = self.data_dir / "seances"
        if collectivite != "metropole-lyon":
            base = base / collectivite
        return base / instance / day.isoformat()

    def relative(self, path: Path) -> str:
        """Chemin tel qu'enregistré en base : relatif au dossier de données."""
        # Sans résoudre les liens d'abord : une copie de travail peut lier seances/ ailleurs.
        try:
            return Path(os.path.abspath(path)).relative_to(os.path.abspath(self.data_dir)).as_posix()
        except ValueError:
            return path.resolve().relative_to(self.data_dir.resolve()).as_posix()
