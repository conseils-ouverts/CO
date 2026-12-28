"""Test de fumée (lancé par la CI avant tout déploiement) : sur une base vide créée par le
schéma, le site, l'API et le MCP démarrent et répondent ; les fichiers hors des séances
restent inaccessibles."""

import importlib
import os
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    donnees = tmp_path_factory.mktemp("donnees")
    os.environ["CONSEILS_OUVERTS_DONNEES"] = str(donnees)
    from traitement.outils import db
    from traitement.outils.config import BASE
    db.connect(donnees / BASE).close()
    (donnees / "secret.pdf").write_bytes(b"%PDF")
    for nom in [m for m in sys.modules if m == "api" or m.startswith("api.")]:
        del sys.modules[nom]
    app = importlib.import_module("api.app").app
    with TestClient(app, base_url="http://127.0.0.1:8042") as c:
        yield c


@pytest.mark.parametrize("chemin", ["/", "/mentions-legales.html", "/documentation/", "/api/referentiels",
                                    "/api/recherche?q=velo", "/api/deliberations", "/api/v1/seances",
                                    "/docs", "/api/v1/docs", "/api/v1/openapi.json",
                                    "/vendor/swagger-ui-5.33.2/swagger-ui-bundle.js"])
def test_pages(client, chemin):
    assert client.get(chemin).status_code == 200


@pytest.mark.parametrize("chemin", ["/fichiers/secret.pdf", "/fichiers/seances/../secret.pdf",
                                    "/fichiers/conseils-ouverts.sqlite"])
def test_fichiers_hors_seances(client, chemin):
    assert client.get(chemin).status_code == 404


def test_mcp(client):
    r = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ci", "version": "0"}}})
    assert r.status_code == 200


def test_pdf_supprime_redirige_vers_la_source(client):
    import sqlite3
    from api.base import DB_PATH
    with sqlite3.connect(DB_PATH) as conn:
        sid = conn.execute("INSERT INTO seance (collectivite_id, instance, date, titre) "
                           "VALUES (1, 'conseil', '2026-12-14', 'Conseil')").lastrowid
        conn.execute("INSERT INTO document (seance_id, type, titre, url_source, fichier) VALUES "
                     "(?, 'pv', 'PV', 'https://exemple.fr/pv.jsp?name=Procès-verbal', "
                     "'seances/conseil/2026-12-14/pv.pdf')", (sid,))
    r = client.get("/fichiers/seances/conseil/2026-12-14/pv.pdf", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "https://exemple.fr/pv.jsp?name=Proc%C3%A8s-verbal"
    assert client.get("/fichiers/seances/conseil/2026-12-14/autre.pdf").status_code == 404
