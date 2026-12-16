"""Application FastAPI : API en lecture seule, fichiers des séances (vidéos, PDF) et front.

    python -m api                       http://127.0.0.1:8042  (front)  /docs  (API du front)
                                        /api/v1/docs  (API publique)    /mcp  (serveur MCP)
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import collectivites, deliberations, elus, mcp_serveur, recherche, referentiels, seances, swagger, v1
from .base import DATA_DIR
from .limite import LimiteDebit

FRONT = Path(__file__).resolve().parent.parent / "front"
# Seuls les fichiers des séances sont servis (pas la base ni les enregistrements bruts).
EXTENSIONS = {".mp4": "video/mp4", ".pdf": "application/pdf"}

mcp_app = mcp_serveur.application()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp_serveur.serveur.session_manager.run():
        yield


app = FastAPI(title="Conseils ouverts — API du site", version="0.1", lifespan=lifespan, docs_url=None, redoc_url=None,
              description="Séances des conseils de Lyon, Lille, Nantes et Toulouse (villes et métropoles) : "
                          "délibérations, débats, votes, vidéos. Paramètre `collectivite` : slug, voir /api/collectivites.")
for module in (collectivites, seances, deliberations, elus, referentiels, recherche):
    app.include_router(module.router)
swagger.ajouter(app, "/openapi.json")
app.mount("/api/v1", v1.app)
app.mount("/mcp", mcp_app)


@app.get("/fichiers/{chemin:path}", include_in_schema=False)
def fichier(chemin: str) -> FileResponse:
    """Vidéos et PDF des séances. FileResponse gère les requêtes partielles (Range) : le
    lecteur vidéo peut se déplacer dans une vidéo de plusieurs heures."""
    path = (DATA_DIR / chemin).resolve()
    if (not path.is_relative_to(DATA_DIR / "seances") or path.suffix not in EXTENSIONS
            or not path.is_file()):
        raise HTTPException(404, "fichier introuvable")
    return FileResponse(path, media_type=EXTENSIONS[path.suffix])


if FRONT.is_dir():
    app.mount("/", StaticFiles(directory=FRONT, html=True), name="front")


def _mcp_sans_barre(asgi):
    """/mcp → /mcp/ : l'adresse documentée, sans redirection (que certains clients MCP ne suivent pas)."""
    async def wrapper(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/mcp":
            scope = {**scope, "path": "/mcp/", "raw_path": b"/mcp/"}
        return await asgi(scope, receive, send)
    return wrapper


# API publique et MCP : 60 requêtes par minute et par adresse IP ; API du site (recherche
# comprise) : 300, large pour une navigation normale mais pas pour un robot qui insiste.
app = LimiteDebit(app, prefixes=("/api/v1", "/mcp"), par_minute=60)
app = _mcp_sans_barre(LimiteDebit(app, prefixes=("/api/",), par_minute=300))
