"""Accès à la base, en lecture seule, et petites fonctions de mise en forme."""

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, HTTPException, Query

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


DEFAUT = "metropole-lyon"   # les anciens liens et l'API sans paramètre désignent la Métropole de Lyon


def id_collectivite(conn: sqlite3.Connection, slug: str | None) -> int:
    r = conn.execute("SELECT id FROM collectivite WHERE slug = ?", (slug or DEFAUT,)).fetchone()
    if r is None:
        raise HTTPException(404, f"collectivité inconnue : {slug}")
    return r[0]


def collectivite(collectivite: str = Query(DEFAUT, description="Collectivité (slug, voir /api/collectivites)"),
                 conn: sqlite3.Connection = Depends(connexion)) -> int:
    """Dépendance FastAPI : identifiant de la collectivité demandée."""
    return id_collectivite(conn, collectivite)


def slug_collectivite(conn: sqlite3.Connection, cid: int) -> str:
    return conn.execute("SELECT slug FROM collectivite WHERE id = ?", (cid,)).fetchone()[0]


def rows(cursor) -> list[dict]:
    return [dict(r) for r in cursor]


def row(cursor) -> dict | None:
    r = cursor.fetchone()
    return dict(r) if r else None


def fichier_url(chemin: str | None) -> str | None:
    """Chemin relatif au dossier de données → URL servie par l'API."""
    return f"/fichiers/{chemin}" if chemin else None


def source_url(url: str | None) -> str | None:
    """Adresse d'un document sur le site de la collectivité, encodée comme le ferait un navigateur
    (espaces, « n° », « Procès-verbal » dans celles de la Ville de Lyon)."""
    return quote(url, safe=":/?#[]@!$&'()*+,;=%~") if url else None


# Portail Arcade (Ville de Nantes, Nantes Métropole) : ses PDF ne s'ouvrent pas d'un clic (le
# portail répond 500 quand le navigateur demande une page, Accept: text/html) ; seul son script les
# affiche. Lien donné à la place : la page de la séance sur le portail (seance.url_agora).
ARCADE_CONTENU = "/arcade/api/entities/content/"


def lien_document(url: str | None, page_seance: str | None = None) -> str | None:
    """Lien à ouvrir d'un clic vers un document de la collectivité : le PDF lui-même, sinon la
    page de la séance qui le liste."""
    if url and ARCADE_CONTENU in url and page_seance and "#/portal/" in page_seance:
        return page_seance
    return source_url(url)
