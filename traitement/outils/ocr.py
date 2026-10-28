"""Reconnaissance de texte (tesseract) pour les lignes que le PDF ne contient qu'en dessin.

Dans l'annexe nominative des votes, le générateur du PDF a converti en tracés vectoriels
toutes les lignes contenant « Œ » (« Grand Cœur Lyonnais ») : elles sont visibles mais
absentes de la couche texte. On les relit par OCR.

Les résultats sont mis en cache dans un fichier JSON : un réimport est instantané.
"""

import json
import logging
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger(__name__)

INSTALL_HINT = "sudo apt install tesseract-ocr tesseract-ocr-fra"


class Ocr:
    def __init__(self, command: str | None, cache_path: Path):
        self.command = command or os.environ.get("TESSERACT") or shutil.which("tesseract")
        self.cache_path = cache_path
        self.cache: dict[str, str] = {}
        if cache_path.exists():
            self.cache = json.loads(cache_path.read_text())

    @property
    def available(self) -> bool:
        return bool(self.command)

    def _run(self, png: bytes) -> str:
        # --psm 7 : l'image contient une seule ligne de texte.
        # Un seul fil par processus : les appels sont déjà parallélisés, et tesseract multi-fil
        # en parallèle est dix fois plus lent.
        r = subprocess.run(
            [self.command, "stdin", "stdout", "-l", "fra", "--psm", "7"],
            input=png, capture_output=True, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
        return r.stdout.decode().strip()

    def read_lines(self, images: dict[str, bytes]) -> dict[str, str]:
        """{clé: image PNG} → {clé: texte}, en parallèle, avec cache."""
        todo = {k: v for k, v in images.items() if k not in self.cache}
        if todo:
            if not self.available:
                raise RuntimeError(f"tesseract introuvable ({INSTALL_HINT})")
            log.info("OCR de %d lignes…", len(todo))
            with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
                for key, text in zip(todo, pool.map(self._run, todo.values())):
                    self.cache[key] = text
            self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0))
        return {k: self.cache[k] for k in images}
