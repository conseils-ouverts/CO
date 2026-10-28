"""Référence interactive (Swagger UI) servie par le site : celle de FastAPI charge ses scripts
depuis un CDN et lance un script en ligne, deux choses que la politique de sécurité du site
(CSP, deploy/apache-conseils-ouverts.conf) refuse."""

from html import escape

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

SWAGGER = "/vendor/swagger-ui-5.33.2"


def ajouter(app: FastAPI, chemin_openapi: str) -> None:
    """Route /docs de `app` ; `chemin_openapi` : adresse absolue de son schéma OpenAPI."""

    @app.get("/docs", include_in_schema=False)
    def docs() -> HTMLResponse:
        return HTMLResponse(f"""<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(app.title)} · référence</title>
  <link rel="stylesheet" href="{SWAGGER}/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui" data-openapi="{escape(chemin_openapi)}"></div>
  <script src="{SWAGGER}/swagger-ui-bundle.js"></script>
  <script src="/documentation/swagger.js"></script>
</body>
</html>""")
