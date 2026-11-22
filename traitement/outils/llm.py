"""Client minimal d'un modèle de langue servi par une API compatible OpenAI.

Variables d'environnement : LLM_URL (adresse de l'API, ex. https://…/v1) et LLM_CLE, obligatoires ;
LLM_MODELE (défaut : default). Si elles manquent, elles sont lues dans le fichier désigné par
CONSEILS_OUVERTS_LLM_ENV (défaut : ~/.config/conseils-ouverts/llm.env, lignes CLE=valeur), pour
que le flux de traitement les trouve sans qu'on ait à les charger à la main.

Le serveur est léger : une requête à la fois, et les appelants marquent une pause entre deux.
"""

import json
import logging
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

FICHIER_ENV = Path(os.environ.get("CONSEILS_OUVERTS_LLM_ENV", "~/.config/conseils-ouverts/llm.env")).expanduser()


def _lire_fichier_env() -> dict[str, str]:
    try:
        lignes = FICHIER_ENV.read_text().splitlines()
    except OSError:
        return {}
    out = {}
    for ligne in lignes:
        ligne = ligne.strip().removeprefix("export ")
        if ligne and not ligne.startswith("#") and "=" in ligne:
            k, v = ligne.split("=", 1)
            out[k.strip()] = v.strip().strip("'\"")
    return out


def configuration() -> tuple[str, str, str] | None:
    """(url, clé, modèle), ou None si le modèle n'est pas configuré."""
    fichier = _lire_fichier_env()
    val = lambda k, d="": os.environ.get(k) or fichier.get(k) or d  # noqa: E731
    url, cle = val("LLM_URL").rstrip("/"), val("LLM_CLE")
    return (url, cle, val("LLM_MODELE", "default")) if url and cle else None


def appeler(messages: list[dict], essais: int = 4, temperature: float = 0) -> dict:
    """Envoie la conversation, renvoie la réponse JSON du modèle (objet). Réessaie en cas d'échec."""
    conf = configuration()
    if conf is None:
        raise RuntimeError("modèle de langue non configuré (LLM_URL et LLM_CLE)")
    url, cle, modele = conf
    corps = json.dumps({"model": modele, "messages": messages, "temperature": temperature,
                        "response_format": {"type": "json_object"},
                        "chat_template_kwargs": {"enable_thinking": False}}).encode()
    for k in range(essais):
        req = urllib.request.Request(f"{url}/chat/completions", data=corps, headers={
            "Authorization": f"Bearer {cle}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(json.load(r)["choices"][0]["message"]["content"])
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError) as e:
            attente = 15 * 2 ** k
            log.warning("Requête en échec (%s), nouvel essai dans %d s", e, attente)
            time.sleep(attente)
    raise RuntimeError("serveur du modèle injoignable")
