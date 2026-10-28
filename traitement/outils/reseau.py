"""Accès HTTP : session avec reprises, téléchargement de fichiers avec cache local."""

import hashlib
import logging
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)

USER_AGENT = "conseils-ouverts/0.1 (initiative citoyenne ; archivage des séances publiques)"
TIMEOUT = (15, 120)  # connexion, lecture


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    retry = Retry(total=5, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(s: requests.Session, url: str, dest: Path, force: bool = False) -> bool:
    """Télécharge `url` dans `dest`. Renvoie False si le fichier était déjà présent."""
    if dest.exists() and dest.stat().st_size > 0 and not force:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    with s.get(url, stream=True, timeout=TIMEOUT) as r:
        r.raise_for_status()
        size = int(r.headers.get("Content-Length") or 0)
        if size > 50e6:
            log.info("Téléchargement de %s (%.0f Mo), Agora est lent : patience…", dest.name, size / 1e6)
        with tmp.open("wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    tmp.replace(dest)
    return True
