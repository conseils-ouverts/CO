"""Notifications via ntfy (optionnelles)."""

import logging
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)


def notify(ntfy_url: str | None, title: str, message: str, priority: str = "default") -> None:
    if not ntfy_url:
        return
    # Titre passé en paramètre d'URL : les en-têtes HTTP gèrent mal les accents.
    query = urllib.parse.urlencode({"title": title, "priority": priority})
    req = urllib.request.Request(f"{ntfy_url}?{query}", data=message.encode(), method="POST")
    try:
        urllib.request.urlopen(req, timeout=10).close()
    except OSError as e:
        log.warning("Notification ntfy impossible : %s", e)
