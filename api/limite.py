"""Limite de débit par adresse IP pour l'API publique et le MCP (fenêtre glissante, en mémoire).

Un seul processus uvicorn : un compteur en mémoire suffit. L'adresse est celle du client vue
par Apache (en-tête X-Forwarded-For, pris en compte par uvicorn avec --derriere-proxy).
"""

import time
from collections import defaultdict, deque

from starlette.responses import JSONResponse

FENETRE_S = 60


class LimiteDebit:
    def __init__(self, app, prefixes: tuple[str, ...], par_minute: int = 60) -> None:
        self.app, self.prefixes, self.par_minute = app, prefixes, par_minute
        self.appels: dict[str, deque] = defaultdict(deque)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.prefixes):
            return await self.app(scope, receive, send)
        ip = (scope.get("client") or ("?", 0))[0]
        now = time.monotonic()
        q = self.appels[ip]
        while q and now - q[0] > FENETRE_S:
            q.popleft()
        if len(q) >= self.par_minute:
            attente = int(FENETRE_S - (now - q[0])) + 1
            reponse = JSONResponse({"detail": f"trop de requêtes : {self.par_minute} par minute au plus, "
                                              f"réessayer dans {attente} s"}, status_code=429,
                                   headers={"Retry-After": str(attente)})
            return await reponse(scope, receive, send)
        q.append(now)
        if len(self.appels) > 10_000:       # ménage des adresses inactives
            for k in [k for k, v in self.appels.items() if not v or now - v[-1] > FENETRE_S]:
                del self.appels[k]
        return await self.app(scope, receive, send)
