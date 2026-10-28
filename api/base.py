"""Accès à la base, en lecture seule, et petites fonctions de mise en forme."""

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from traitement.outils.config import BASE, ROOT

DATA_DIR = Path(os.environ.get("CONSEILS_OUVERTS_DONNEES", ROOT / "donnees")).resolve()
DB_PATH = DATA_DIR / BASE


def connexion() -> Iterator[sqlite3.Connection]:
    """Dépendance FastAPI : une connexion en lecture seule par requête."""
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def rows(cursor) -> list[dict]:
    return [dict(r) for r in cursor]


def row(cursor) -> dict | None:
    r = cursor.fetchone()
    return dict(r) if r else None


def fichier_url(chemin: str | None) -> str | None:
    """Chemin relatif au dossier de données → URL servie par l'API."""
    return f"/fichiers/{chemin}" if chemin else None
